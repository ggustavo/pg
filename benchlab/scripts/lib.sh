# Shared functions of the scripts in benchlab/scripts/ (not run by itself).
#
# Targets:
#   base | 5432                 untouched baseline (PG19_BASE), port 5432
#   <name>_YYYY_MM_DD_HH_MM     frozen version in versions/, port 5433
#   5433                        running version; else the last started one; else the newest
#
# There is ONE data directory (data/), shared by the baseline and every version. It is disposable:
# before every round it is removed and recreated from the workload's frozen package.

LIB_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
BL_DIR="$(dirname "$LIB_DIR")"
ROOT_DIR="$(dirname "$BL_DIR")"          # the pg/ project folder

# CPU split: PostgreSQL on 2 cores of its own; BenchBase on the other 2, together with the agents
PG_CPUS="0,1"
BENCH_CPUS="2,3"

# BENCH_* variables only exist to test the scripts without touching the official data
VERSIONS_DIR="$ROOT_DIR/versions"
CONFIG_DIR="$BL_DIR/config"
PGDATA_DIR="${BENCH_DATA_DIR:-$ROOT_DIR/data}"
SNAPSHOT_DIR="${BENCH_SNAPSHOT_DIR:-$ROOT_DIR/snapshots}"
BENCHBASE_DIR="$ROOT_DIR/benchbase-postgres"
SAMPLE_DIR="${BENCH_SAMPLE_DIR:-$BENCHBASE_DIR/config/postgres}"
BASE_BIN_DIR="$ROOT_DIR/PG19_BASE/tmp_install/bin"
ACTIVE_FILE="$VERSIONS_DIR/ACTIVE"
RUNNING_FILE="$PGDATA_DIR/.running_target"
# What was restored and started, for benchmark.sh and save.sh. Lives inside data/, so a restore clears it.
SESSION_DIR="$PGDATA_DIR/.bench"
LOCK_FILE="/tmp/pg_benchbase_openbot.lock"
ALL_WORKLOADS=(ycsb tpcc tpch)

# ---------------------------------------------------------------- lock

# For scripts that build, create data packages or measure. Child scripts inherit the lock.
acquire_lock() {
    [ -n "${BENCH_LOCK_HELD:-}" ] && return 0
    exec 9>"$LOCK_FILE"
    if ! flock -n 9; then
        echo "Error: Another build or benchmark is already running (lock held on $LOCK_FILE). Aborting."
        exit 1
    fi
    export BENCH_LOCK_HELD=1
}

# For manual commands (start/stop): never touch the server during a measurement
require_free_lock() {
    [ -n "${BENCH_LOCK_HELD:-}" ] && return 0
    if ! flock -n "$LOCK_FILE" true; then
        echo "Error: A build or benchmark is running (lock held on $LOCK_FILE). Server not touched."
        exit 1
    fi
}

# ---------------------------------------------------------------- versions and server

# Complete versions (with version.json), newest first
list_versions() {
    local d name
    for d in "$VERSIONS_DIR"/*/; do
        [ -f "$d/version.json" ] || continue
        name="$(basename "$d")"
        echo "${name: -16} $name"
    done | sort -r | awk '{print $2}'
}

is_version() {
    [[ "$1" =~ ^[a-z][a-z0-9_-]*_[0-9]{4}(_[0-9]{2}){4}$ ]] && [ -f "$VERSIONS_DIR/$1/version.json" ]
}

server_running() {
    local pid
    [ -f "$PGDATA_DIR/postmaster.pid" ] || return 1
    pid="$(head -n 1 "$PGDATA_DIR/postmaster.pid")"
    kill -0 "$pid" 2>/dev/null
}

# "base", a version name, "unknown", or empty (server stopped)
running_target() {
    server_running || return 0
    if [ -f "$RUNNING_FILE" ]; then cat "$RUNNING_FILE"; else echo unknown; fi
}

# Version running on 5433 (empty if stopped or if the baseline is the one running)
running_version() {
    local t
    t="$(running_target)"
    if [ -n "$t" ] && is_version "$t"; then echo "$t"; fi
}

default_version() {
    local v
    v="$(running_version)"
    if [ -z "$v" ] && [ -f "$ACTIVE_FILE" ]; then v="$(cat "$ACTIVE_FILE")"; fi
    if ! is_version "$v"; then v="$(list_versions | head -n 1)"; fi
    echo "$v"
}

# Stop whatever uses the data directory (the baseline's pg_ctl works for every version)
stop_server() {
    server_running || return 0
    echo "Stopping Postgres ($(running_target))..."
    "$BASE_BIN_DIR/pg_ctl" -D "$PGDATA_DIR" stop -m fast
    rm -f "$RUNNING_FILE"
}

# Sets PORT, LABEL, BIN_DIR, DATA_DIR and VERSION_DIR (empty for the baseline)
resolve_target() {
    local target=$1
    DATA_DIR="$PGDATA_DIR"
    case "$target" in
        base|5432)
            PORT=5432
            LABEL=base
            VERSION_DIR=""
            BIN_DIR="$BASE_BIN_DIR"
            ;;
        *)
            # A name without the date means the newest version built with that name
            if [ "$target" != "5433" ] && ! is_version "$target"; then
                local newest
                newest="$(list_versions | grep -E "^${target//./}_[0-9]{4}(_[0-9]{2}){4}$" | head -n 1)" || true
                if [ -n "$newest" ]; then target="$newest"; fi
            fi
            if [ "$target" = "5433" ]; then
                target="$(default_version)"
                if [ -z "$target" ]; then
                    echo "Error: No compiled version found. Run scripts/compile.sh <name> first."
                    return 1
                fi
            fi
            if ! is_version "$target"; then
                echo "Error: Unknown target '$1'. Use 'base' or one of these versions:"
                list_versions | sed 's/^/  - /'
                return 1
            fi
            PORT=5433
            LABEL="$target"
            VERSION_DIR="$VERSIONS_DIR/$target"
            BIN_DIR="$VERSION_DIR/bin"
            ;;
    esac
}

# ---------------------------------------------------------------- workloads and data packages

check_workload() {
    case "$1" in
        ycsb|tpcc|tpch|tpch_q1q6) ;;
        *) echo "Error: Invalid workload '$1'. Choose from: ycsb, tpcc, tpch, tpch_q1q6"; exit 1 ;;
    esac
}

# Data package and database of each workload. tpch_q1q6 uses the TPC-H package and database:
# only the XML changes (terminals, time and the Q1/Q6 mix).
data_workload() {
    case "$1" in
        tpch_q1q6) echo tpch ;;
        *) echo "$1" ;;
    esac
}

scale_factor() {
    local sf
    sf="$(sed -nE 's|.*<scalefactor>[[:space:]]*([0-9.]+)[[:space:]]*</scalefactor>.*|\1|p' "$SAMPLE_DIR/sample_$1_config.xml" | head -n 1)"
    if [ -z "$sf" ]; then
        echo "Error: <scalefactor> not found in $SAMPLE_DIR/sample_$1_config.xml" >&2
        return 1
    fi
    echo "$sf"
}

# data_<package>_scale_factor_<x> (tpch_q1q6 uses the tpch package)
snapshot_name() {
    local sf d
    d="$(data_workload "$1")"
    sf="$(scale_factor "$d")" || return 1
    echo "data_${d}_scale_factor_$sf"
}

require_snapshot() {
    local name
    name="$(snapshot_name "$1")" || exit 1
    if [ ! -f "$SNAPSHOT_DIR/$name.tar.zst" ] || [ ! -f "$SNAPSHOT_DIR/$name.sha256" ]; then
        echo "Error: Frozen data package '$name' not found in $SNAPSHOT_DIR."
        echo "Create it once with scripts/create_snapshot.sh $1"
        exit 1
    fi
}

# Remove the whole data directory (data, WAL and log). Only removes a PostgreSQL cluster.
remove_data() {
    stop_server
    [ -e "$PGDATA_DIR" ] || return 0
    if [ ! -f "$PGDATA_DIR/PG_VERSION" ] && [ ! -f "$PGDATA_DIR/.snapshot" ] && [ -n "$(ls -A "$PGDATA_DIR")" ]; then
        echo "Error: $PGDATA_DIR is not empty and is not a Postgres data directory. Not removing it."
        exit 1
    fi
    rm -rf -- "$PGDATA_DIR"
}

# ---------------------------------------------------------------- BenchBase (used to create data packages)

# Writes run_<workload>_config.xml pointing at the target's port
generate_config() {
    local workload=$1 port=$2
    local src="$SAMPLE_DIR/sample_${workload}_config.xml"
    local dest="$BENCHBASE_DIR/config/postgres/run_${workload}_config.xml"
    if [ ! -f "$src" ]; then
        echo "Error: Config source $src not found."
        exit 1
    fi
    sed -E \
        -e "s|<url>jdbc:postgresql://[^/]+/([^?]+)(.*)</url>|<url>jdbc:postgresql://localhost:${port}/$(data_workload "$workload")\2</url>|g" \
        -e "s|<username>[^<]+</username>|<username>postgres</username>|g" \
        -e "s|<password>[^<]+</password>|<password>postgres</password>|g" \
        "$src" > "$dest"
}

# run_benchbase <workload> <BenchBase arguments...>
run_benchbase() {
    local workload=$1
    shift
    (cd "$BENCHBASE_DIR" && LANG=en_US.UTF-8 taskset -c "$BENCH_CPUS" java -Duser.language=en -Duser.country=US \
        -jar benchbase.jar -b "$(data_workload "$workload")" -c "config/postgres/run_${workload}_config.xml" "$@")
}

# ---------------------------------------------------------------- workload catalog and running server

# workload_field <name> <field>   (catalog/workloads.json)
workload_field() {
    python3 -I - "$BL_DIR/catalog/workloads.json" "$1" "$2" <<'PYEOF'
import json, sys
path, name, field = sys.argv[1:]
w = {k: v for k, v in json.load(open(path)).items() if not k.startswith("_")}
if name not in w:
    sys.exit(f"Error: unknown workload '{name}'. Known: {', '.join(sorted(w))}")
v = w[name].get(field, {} if field == "overrides" else "")
print(json.dumps(v) if isinstance(v, dict) else v)
PYEOF
}

# Sets TARGET, PORT, BIN_DIR, VERSION_DIR and PSQL for the server that is running now
running_server() {
    TARGET="$(running_target)"
    if [ -z "$TARGET" ] || [ "$TARGET" = unknown ]; then
        echo "Error: no server running. Use scripts/start.sh <target> first." >&2
        exit 1
    fi
    resolve_target "$TARGET"
    PSQL=("$BIN_DIR/psql" -h localhost -p "$PORT" -U postgres -X -v ON_ERROR_STOP=1)
    export PGPASSWORD=postgres
}

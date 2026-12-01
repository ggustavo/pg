#!/usr/bin/env bash

# Exit immediately if a command exits with a non-zero status
set -e

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
WORKLOAD=$1
TARGET=$2
MODE_ARG="${3:-}"
BENCHBASE_DIR="$SCRIPT_DIR/benchbase-postgres"

# Validate mandatory parameters
if [ -z "$WORKLOAD" ] || [ -z "$TARGET" ]; then
    echo "Usage: $0 <workload> <target> [--smoke]"
    echo "  workload: tpcc, tpch, or ycsb"
    echo "  target: base (porta 5432), nome de uma versão ou 5433 (versão atual)"
    exit 1
fi

RUN_MODE="official"
if [ "$MODE_ARG" = "--smoke" ]; then
    RUN_MODE="smoke"
elif [ -n "$MODE_ARG" ]; then
    echo "Error: Invalid option '$MODE_ARG'. Use '--smoke' or omit for official mode."
    exit 1
fi

source "$SCRIPT_DIR/lib_targets.sh"
resolve_target "$TARGET"

if [ "$RUN_MODE" = "smoke" ] && [ "$PORT" != "5433" ]; then
    echo "Error: --smoke mode is only allowed for versions (port 5433)."
    exit 1
fi

# Convert workload to lowercase
WORKLOAD=$(echo "$WORKLOAD" | tr '[:upper:]' '[:lower:]')

if [ "$WORKLOAD" != "tpcc" ] && [ "$WORKLOAD" != "tpch" ] && [ "$WORKLOAD" != "ycsb" ]; then
    echo "Error: Invalid workload '$WORKLOAD'. Choose from: tpcc, tpch, ycsb"
    exit 1
fi

if [ ! -d "$BENCHBASE_DIR" ]; then
    echo "Error: Benchbase installation not found at $BENCHBASE_DIR."
    echo "Please make sure Benchbase is compiled and extracted first."
    exit 1
fi

# Prevent concurrent benchmark runs on 5432/5433 (protects CPU/I/O isolation)
LOCK_FILE="/tmp/pg_benchbase_openbot.lock"
exec 9>"$LOCK_FILE"
if ! flock -n 9; then
    echo "Error: Another benchmark is already running (lock held on $LOCK_FILE). Aborting to avoid CPU/I/O contention."
    exit 1
fi

echo "=== Running Benchbase Test ==="
echo "Workload: $WORKLOAD"
echo "Target:   $LABEL (port $PORT)"
echo "Mode:     $RUN_MODE"
echo ""

PSQL_BIN="$BIN_DIR/psql"

# Port 5433 may be running another version: stop it before starting the requested one
if [ "$PORT" = "5433" ] && [ -n "$(running_version)" ] && [ "$(running_version)" != "$LABEL" ]; then
    "$SCRIPT_DIR/stop.sh" 5433
fi

# Write workloads: restore the database from its clean template before the test
if [ "$WORKLOAD" = "tpcc" ] || [ "$WORKLOAD" = "ycsb" ]; then
    "$SCRIPT_DIR/start.sh" "$LABEL"
    if PGPASSWORD=postgres "$PSQL_BIN" -h localhost -p "$PORT" -U postgres -d postgres -tAc "SELECT 1 FROM pg_database WHERE datname = '${WORKLOAD}_clean'" | grep -q 1; then
        echo "=== Restoring '$WORKLOAD' from clean template '${WORKLOAD}_clean' ==="
        PGPASSWORD=postgres "$PSQL_BIN" -h localhost -p "$PORT" -U postgres -d postgres -v ON_ERROR_STOP=1 \
            -c "DROP DATABASE IF EXISTS ${WORKLOAD} WITH (FORCE);" \
            -c "CREATE DATABASE ${WORKLOAD} WITH TEMPLATE ${WORKLOAD}_clean STRATEGY FILE_COPY;" \
            -c "CHECKPOINT;"
    else
        echo "Warning: clean template '${WORKLOAD}_clean' not found; running on current '$WORKLOAD' database."
    fi
    echo ""
fi

# Restart the instance to reset metrics
echo "=== Restarting PostgreSQL ($LABEL) on port $PORT to reset metrics ==="
"$SCRIPT_DIR/stop.sh" "$PORT"
"$SCRIPT_DIR/start.sh" "$LABEL"
echo ""

# Reset PostgreSQL stats so we don't accumulate metrics from data loading or previous runs
echo "=== Resetting PostgreSQL statistics for workload database '$WORKLOAD' on port $PORT ==="
# Reset current database stats
PGPASSWORD=postgres "$PSQL_BIN" -h localhost -p "$PORT" -U postgres -d "$WORKLOAD" -c "SELECT pg_stat_reset();" || echo "Warning: Could not reset database stats (database might not exist yet)"
# Reset shared statistics (bgwriter, io, checkpointer and wal)
PGPASSWORD=postgres "$PSQL_BIN" -h localhost -p "$PORT" -U postgres -d postgres -c "SELECT pg_stat_reset_shared('bgwriter'); SELECT pg_stat_reset_shared('io'); SELECT pg_stat_reset_shared('checkpointer'); SELECT pg_stat_reset_shared('wal');" || echo "Warning: Could not reset shared stats"
echo ""

generate_config() {
    local workload=$1
    local port=$2
    local db=$3
    local src_config="$BENCHBASE_DIR/config/postgres/sample_${workload}_config.xml"
    local dest_config="$BENCHBASE_DIR/config/postgres/run_${workload}_config.xml"

    if [ ! -f "$src_config" ]; then
        echo "Error: Config source $src_config not found."
        exit 1
    fi

    sed -E \
        -e "s|<url>jdbc:postgresql://[^/]+/([^?]+)(.*)</url>|<url>jdbc:postgresql://localhost:${port}/${db}\2</url>|g" \
        -e "s|<username>[^<]+</username>|<username>postgres</username>|g" \
        -e "s|<password>[^<]+</password>|<password>postgres</password>|g" \
        "$src_config" > "$dest_config"
}

cd "$BENCHBASE_DIR"

# Generate config for this run
generate_config "$WORKLOAD" "$PORT" "$WORKLOAD"

# Define results directory based on mode, workload, port, and timestamp
TIMESTAMP=$(date +"%Y-%m-%d_%H-%M-%S")
if [ "$RUN_MODE" = "smoke" ]; then
    RESULTS_DIR="results_smoke/${WORKLOAD}/${LABEL}/${TIMESTAMP}"
else
    RESULTS_DIR="results/${WORKLOAD}/${LABEL}/${TIMESTAMP}"
fi
mkdir -p "$RESULTS_DIR"

# Keep with the run which code and parameters produced it
if [ -n "$VERSION_DIR" ]; then
    cp "$VERSION_DIR/version.json" "$RESULTS_DIR/version.json"
else
    printf '{"name": "base", "commit": "%s"}\n' "$(git -C "$SCRIPT_DIR/PG19_BASE" rev-parse HEAD)" > "$RESULTS_DIR/version.json"
fi

# Also record the server value of every parameter frozen with the version
EXTRA_SETTINGS=""
if [ -n "$VERSION_DIR" ]; then
    EXTRA_SETTINGS="$(sed -nE "s/^[[:space:]]*([A-Za-z_][A-Za-z0-9_.]*)[[:space:]]*=.*/,'\1'/p" "$VERSION_DIR/version.conf" | tr -d '\n')"
fi

# Record CPU usage during the run (vmstat every 5 s) to rule out CPU saturation as a confounder
VMSTAT_LOG="$RESULTS_DIR/vmstat.log"
vmstat 5 > "$VMSTAT_LOG" 2>&1 &
VMSTAT_PID=$!
trap 'kill "$VMSTAT_PID" 2>/dev/null || true' EXIT

# Run Benchbase test
echo "Results will be saved in: benchbase-postgres/$RESULTS_DIR/"
# Keep with the run which CPUs the server and the load generator were allowed to use
{
    echo "postgres: $(taskset -pc "$(head -n 1 "$DATA_DIR/postmaster.pid")" | awk -F': ' '{print $2}')"
    echo "benchbase: $BENCH_CPUS"
} > "$RESULTS_DIR/cpu_affinity.txt"
LANG=en_US.UTF-8 taskset -c "$BENCH_CPUS" java -Duser.language=en -Duser.country=US -jar benchbase.jar -b "$WORKLOAD" -c "config/postgres/run_${WORKLOAD}_config.xml" --execute=true -d "$RESULTS_DIR"

kill "$VMSTAT_PID" 2>/dev/null || true
trap - EXIT

# Collect shared statistics (not collected natively by Benchbase) and
# inject them into the *.metrics.json produced by this run.
echo ""
echo "=== Collecting pg_stat_io/checkpointer/wal/bgwriter/database, server settings, statio per table/index ==="
STATS_FILE="$RESULTS_DIR/pg_shared_stats.json"
STATIO_FILE="$RESULTS_DIR/pg_statio_stats.json"
PGPASSWORD=postgres "$PSQL_BIN" -h localhost -p "$PORT" -U postgres -d postgres -X -At -v ON_ERROR_STOP=1 -c "
SELECT json_build_object(
  'pg_stat_io',           (SELECT COALESCE(json_agg(row_to_json(t)), '[]'::json) FROM pg_stat_io t),
  'pg_stat_checkpointer', (SELECT COALESCE(json_agg(row_to_json(t)), '[]'::json) FROM pg_stat_checkpointer t),
  'pg_stat_wal',          (SELECT COALESCE(json_agg(row_to_json(t)), '[]'::json) FROM pg_stat_wal t),
  'psql_pg_stat_bgwriter',     (SELECT COALESCE(json_agg(row_to_json(t)), '[]'::json) FROM pg_stat_bgwriter t),
  'psql_pg_stat_database',     (SELECT COALESCE(json_agg(row_to_json(t)), '[]'::json) FROM pg_stat_database t WHERE t.datname = '$WORKLOAD'),
  'psql_server_settings',      (SELECT COALESCE(json_object_agg(name, setting), '{}'::json) FROM pg_settings WHERE name IN ('buffer_replacement_policy','ebres_sample_size','ebres_alpha','ebres_history_factor','ebres_dirty_penalty','shared_buffers','work_mem','io_method','effective_io_concurrency','io_combine_limit','debug_io_direct','track_io_timing','track_wal_io_timing'$EXTRA_SETTINGS))
);" > "$STATS_FILE"

PGPASSWORD=postgres "$PSQL_BIN" -h localhost -p "$PORT" -U postgres -d "$WORKLOAD" -X -At -v ON_ERROR_STOP=1 -c "
SELECT json_build_object(
  'psql_pg_statio_user_tables',  (SELECT COALESCE(json_agg(row_to_json(t)), '[]'::json) FROM pg_statio_user_tables t),
  'psql_pg_statio_user_indexes', (SELECT COALESCE(json_agg(row_to_json(t)), '[]'::json) FROM pg_statio_user_indexes t)
);" > "$STATIO_FILE"

python3 -I - "$RESULTS_DIR" "$STATS_FILE" "$STATIO_FILE" <<'PYEOF'
import glob, json, os, sys
results_dir, stats_files = sys.argv[1], sys.argv[2:]
stats = {}
for sf in stats_files:
    with open(sf) as f:
        stats.update(json.load(f))
files = sorted(glob.glob(os.path.join(results_dir, "*.metrics.json")), key=os.path.getmtime)
if not files:
    print("Warning: no *.metrics.json found in", results_dir, "- stats kept in", stats_files)
    sys.exit(0)
target = files[-1]
with open(target) as f:
    data = json.load(f)
data.update(stats)
with open(target, "w") as f:
    json.dump(data, f, indent=2)
print("Injected pg_stat_io (%d rows), checkpointer, wal, bgwriter, database, statio tables/indexes, server_settings into %s"
      % (len(stats.get("pg_stat_io", [])), target))
print("Active settings:", json.dumps(stats.get("psql_server_settings", {}), sort_keys=True))
PYEOF

echo ""
echo "=== Test completed successfully! ==="

#!/usr/bin/env bash
# Usage: start.sh <target> [-c key=value ...]
# target: base (port 5432) or a compiled version (port 5433); a name without the date means its newest build.
# Parameters, last wins: config/benchmark_pg.conf, the version's frozen params, then -c.
set -euo pipefail
source "$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)/lib.sh"
[ $# -ge 1 ] || { echo "Usage: start.sh <target> [-c key=value ...]" >&2; exit 2; }
TARGET_ARG="$1"; shift
EXTRA=()
while [ $# -gt 0 ]; do
    [ "$1" = "-c" ] && [[ "${2:-}" =~ ^[A-Za-z_][A-Za-z0-9_.]*=[^[:space:]\'\"\\]+$ ]] \
        || { echo "Error: parameters are written as -c key=value (no spaces or quotes)" >&2; exit 2; }
    EXTRA+=("$2"); shift 2
done

resolve_target "$TARGET_ARG" || exit 1
[ -x "$BIN_DIR/pg_ctl" ] || { echo "Error: no binaries at $BIN_DIR (scripts/compile.sh)" >&2; exit 1; }
require_free_lock
RUNNING="$(running_target)"
[ -z "$RUNNING" ] || { echo "Error: '$RUNNING' is already running. Use scripts/stop.sh first." >&2; exit 1; }
[ -f "$PGDATA_DIR/PG_VERSION" ] || { echo "Error: no data. Use scripts/restore.sh <workload> first." >&2; exit 1; }

PG_OPTS="-p $PORT"
load_conf() {
    local line
    [ -f "$1" ] || return 0
    while IFS= read -r line || [ -n "$line" ]; do
        line="${line%%#*}"
        line="$(echo "$line" | sed -e 's/^[[:space:]]*//' -e 's/[[:space:]]*$//' -e 's/[[:space:]]*=[[:space:]]*/=/')"
        [ -z "$line" ] || PG_OPTS="$PG_OPTS -c $line"
    done < "$1"
}
load_conf "$CONFIG_DIR/benchmark_pg.conf"
[ -z "$VERSION_DIR" ] || load_conf "$VERSION_DIR/version.conf"
for p in "${EXTRA[@]+"${EXTRA[@]}"}"; do PG_OPTS="$PG_OPTS -c $p"; done

echo "starting $LABEL on port $PORT (CPUs $PG_CPUS): $PG_OPTS"
# 9>&-: the server must not inherit the lock held by the caller
taskset -c "$PG_CPUS" "$BIN_DIR/pg_ctl" -D "$DATA_DIR" -o "$PG_OPTS" -l "$DATA_DIR/server.log" -w start 9>&-
echo "$LABEL" > "$RUNNING_FILE"
[ -z "$VERSION_DIR" ] || echo "$LABEL" > "$ACTIVE_FILE"
sleep 3

# Record what is running: every setting as the server sees it, and the identity of the build
mkdir -p "$SESSION_DIR"
if [ -n "$VERSION_DIR" ]; then
    cp "$VERSION_DIR/version.json" "$SESSION_DIR/version.json"
    COMMIT="$(python3 -I -c 'import json,sys;print(json.load(open(sys.argv[1])).get("commit",""))' "$VERSION_DIR/version.json")"
else
    COMMIT="$(git -C "$ROOT_DIR/PG19_BASE" rev-parse HEAD)"
    printf '{"name": "base", "commit": "%s"}\n' "$COMMIT" > "$SESSION_DIR/version.json"
fi
PGPASSWORD=postgres "$BIN_DIR/psql" -h localhost -p "$PORT" -U postgres -X -d postgres -At -F$'\t' \
    -c "SELECT name, current_setting(name), source FROM pg_settings ORDER BY name" > "$SESSION_DIR/settings.tsv"
PG_AFF="$(taskset -pc "$(head -n 1 "$PGDATA_DIR/postmaster.pid")" | awk -F': ' '{print $2}')"

if ! python3 -I - "$SESSION_DIR" "$LABEL" "$COMMIT" "$PORT" "$PG_AFF" "$BENCH_CPUS" "$CONFIG_DIR/benchmark_pg.conf" \
        "${VERSION_DIR:+$VERSION_DIR/version.conf}" "${EXTRA[@]+"${EXTRA[@]}"}" <<'PYEOF'
import json, os, sys
sdir, target, commit, port, pg_aff, bb_cpus, common, version_conf, *extra = sys.argv[1:]

def conf(path):
    out = {}
    if path and os.path.isfile(path):
        for line in open(path, encoding="utf-8"):
            line = line.split("#", 1)[0].strip()
            if "=" in line:
                k, v = line.split("=", 1)
                out[k.strip()] = v.strip()
    return out

params = dict(p.split("=", 1) for p in extra)
source = {}
for line in open(os.path.join(sdir, "settings.tsv"), encoding="utf-8"):
    p = line.rstrip("\n").split("\t")
    if len(p) == 3:
        source[p[0]] = p[2]
bad = [k for k in params if source.get(k) != "command line"]
if bad:
    sys.exit(f"Error: parameters not applied: {bad} (unknown name or typo?)")
info = {"target": target, "commit": commit, "port": int(port), "params": params, "common_conf": conf(common),
        "version_params": conf(version_conf), "cpus": f"postgres {pg_aff}; benchbase {bb_cpus}"}
with open(os.path.join(sdir, "start.json"), "w", encoding="utf-8") as f:
    json.dump(info, f, indent=1, sort_keys=True)
PYEOF
then
    stop_server
    exit 1
fi
echo "$LABEL started"

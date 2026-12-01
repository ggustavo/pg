#!/usr/bin/env bash
# Gera, UMA única vez, o pacote congelado de dados de cada workload:
#   snapshots/data_<workload>_scale_factor_<x>.tar.zst  (+ .sha256, .json, .load.log)
# Os mesmos pacotes servem para a base e para todas as versões novas.

set -e

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
source "$SCRIPT_DIR/lib_targets.sh"

if [ -z "$1" ]; then
    echo "Usage: $0 <workload|all>"
    echo "  workload: ycsb, tpcc, tpch"
    exit 1
fi

if [ "$1" = "all" ]; then
    WORKLOADS=("${ALL_WORKLOADS[@]}")
else
    check_workload "$1"
    WORKLOADS=("$1")
fi

for tool in zstd tar sha256sum java; do
    command -v "$tool" >/dev/null || { echo "Error: '$tool' not found."; exit 1; }
done
if [ ! -x "$BASE_BIN_DIR/initdb" ] || [ ! -f "$BENCHBASE_DIR/benchbase.jar" ]; then
    echo "Error: Baseline binaries or BenchBase not found."
    exit 1
fi

acquire_lock
resolve_target base
export PGPASSWORD=postgres
PSQL=("$BIN_DIR/psql" -h localhost -p "$PORT" -U postgres -X -v ON_ERROR_STOP=1)

TMP_FILE=""
cleanup() {
    stop_server || true
    if [ -n "$TMP_FILE" ]; then rm -f -- "$TMP_FILE"; fi
}
trap cleanup EXIT

mkdir -p "$SNAPSHOT_DIR"

for workload in "${WORKLOADS[@]}"; do
    SF="$(scale_factor "$workload")"
    NAME="$(snapshot_name "$workload")"
    ARCHIVE="$SNAPSHOT_DIR/$NAME.tar.zst"
    if [ -e "$ARCHIVE" ]; then
        echo "Package '$NAME' already exists and is immutable. Skipping."
        continue
    fi
    LOAD_LOG="$SNAPSHOT_DIR/$NAME.load.log"
    rm -f -- "$LOAD_LOG" "$SNAPSHOT_DIR/$NAME.sha256" "$SNAPSHOT_DIR/$NAME.json"
    STARTED=$(date +%s)

    echo ""
    echo "=== [$NAME] 1/5 New empty cluster ==="
    remove_data
    TZ=Etc/UTC "$BIN_DIR/initdb" -U postgres -D "$DATA_DIR" --encoding=UTF8 --locale=C.UTF-8 > "$LOAD_LOG" 2>&1
    "$SCRIPT_DIR/start.sh" base >> "$LOAD_LOG" 2>&1
    "${PSQL[@]}" -d postgres -q -c "ALTER USER postgres PASSWORD 'postgres';" -c "CREATE DATABASE $workload;"

    echo "=== [$NAME] 2/5 Loading data with BenchBase (log: $LOAD_LOG) ==="
    generate_config "$workload" "$PORT"
    if ! run_benchbase "$workload" --create=true --load=true >> "$LOAD_LOG" 2>&1; then
        echo "Error: BenchBase load failed. Last lines:"
        tail -n 30 "$LOAD_LOG"
        exit 1
    fi

    echo "=== [$NAME] 3/5 VACUUM (FREEZE, ANALYZE) + CHECKPOINT ==="
    "$BIN_DIR/vacuumdb" -h localhost -p "$PORT" -U postgres --all --freeze --analyze >> "$LOAD_LOG" 2>&1
    "${PSQL[@]}" -d "$workload" -q -c "CHECKPOINT;"

    EMPTY="$("${PSQL[@]}" -d "$workload" -Atc "SELECT string_agg(c.relname, ', ') FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace WHERE n.nspname = 'public' AND c.relkind = 'r' AND c.reltuples <= 0;")"
    TABLES="$("${PSQL[@]}" -d "$workload" -Atc "SELECT json_object_agg(c.relname, c.reltuples::bigint ORDER BY c.relname) FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace WHERE n.nspname = 'public' AND c.relkind = 'r';")"
    if [ -z "$TABLES" ] || [ -n "$EMPTY" ]; then
        echo "Error: Load incomplete (no tables or empty tables: ${EMPTY:-none created})."
        exit 1
    fi
    DB_BYTES="$("${PSQL[@]}" -d postgres -Atc "SELECT pg_database_size('$workload');")"

    echo "=== [$NAME] 4/5 Clean shutdown and packaging ==="
    "$SCRIPT_DIR/stop.sh" base >> "$LOAD_LOG" 2>&1
    if ! "$BIN_DIR/pg_controldata" -D "$DATA_DIR" | grep -qE '^Database cluster state: +shut down$'; then
        echo "Error: Cluster was not shut down cleanly."
        exit 1
    fi
    { echo "--- server.log ---"; cat "$DATA_DIR/server.log"; } >> "$LOAD_LOG"
    rm -f -- "$DATA_DIR/server.log" "$DATA_DIR/postmaster.opts" "$RUNNING_FILE"
    TMP_FILE="$ARCHIVE.tmp"
    (set -o pipefail; tar -C "$DATA_DIR" -cf - . | zstd -q -f -T0 -3 -o "$TMP_FILE")
    zstd -q -t "$TMP_FILE"

    echo "=== [$NAME] 5/5 Checksum and read-only ==="
    mv -- "$TMP_FILE" "$ARCHIVE"
    TMP_FILE=""
    (cd "$SNAPSHOT_DIR" && sha256sum "$NAME.tar.zst" > "$NAME.sha256")
    XML_MD5="$(md5sum "$SAMPLE_DIR/sample_${workload}_config.xml" | cut -c1-32)"
    python3 -I - "$SNAPSHOT_DIR/$NAME.json" "$NAME" "$workload" "$SF" \
        "$(git -C "$SCRIPT_DIR/PG19_BASE" rev-parse HEAD)" "$DB_BYTES" "$(stat -c %s "$ARCHIVE")" \
        "$(cut -d' ' -f1 "$SNAPSHOT_DIR/$NAME.sha256")" "$XML_MD5" "$(( $(date +%s) - STARTED ))" "$TABLES" <<'PYEOF'
import datetime, json, sys
path, name, workload, sf, commit, db_bytes, size, sha, xml_md5, seconds, tables = sys.argv[1:]
info = {"name": name, "workload": workload, "scale_factor": sf, "postgres_commit": commit,
        "database_bytes": int(db_bytes), "archive_bytes": int(size), "sha256": sha,
        "sample_config_md5": xml_md5, "generation_seconds": int(seconds),
        "table_rows": json.loads(tables),
        "created_at": datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds")}
with open(path, "w", encoding="utf-8") as f:
    json.dump(info, f, indent=2)
PYEOF
    chmod 444 "$ARCHIVE" "$SNAPSHOT_DIR/$NAME.sha256" "$SNAPSHOT_DIR/$NAME.json" "$LOAD_LOG"
    remove_data
    echo "Package ready: $ARCHIVE ($(du -h "$ARCHIVE" | cut -f1), $(( $(date +%s) - STARTED )) s)"
done

echo ""
echo "=== Snapshot creation finished ==="
ls -lh "$SNAPSHOT_DIR"/*.tar.zst

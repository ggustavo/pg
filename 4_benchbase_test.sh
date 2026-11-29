#!/usr/bin/env bash

# Exit immediately if a command exits with a non-zero status
set -e

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
WORKLOAD=$1
PORT=$2
MODE_ARG="${3:-}"
BENCHBASE_DIR="$SCRIPT_DIR/benchbase-postgres"

# Validate mandatory parameters
if [ -z "$WORKLOAD" ] || [ -z "$PORT" ]; then
    echo "Usage: $0 <workload> <port> [--smoke]"
    echo "  workload: tpcc, tpch, or ycsb"
    echo "  port: database port (e.g. 5432, 5433)"
    exit 1
fi

RUN_MODE="official"
if [ "$MODE_ARG" = "--smoke" ]; then
    RUN_MODE="smoke"
elif [ -n "$MODE_ARG" ]; then
    echo "Error: Invalid option '$MODE_ARG'. Use '--smoke' or omit for official mode."
    exit 1
fi

if [ "$RUN_MODE" = "smoke" ] && [ "$PORT" != "5433" ]; then
    echo "Error: --smoke mode is only allowed on port 5433 (PG19_NEW)."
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
echo "Port:     $PORT"
echo "Mode:     $RUN_MODE"
echo ""

if [ "$PORT" = "5432" ]; then
    INST_DIR="PG19_BASE"
elif [ "$PORT" = "5433" ]; then
    INST_DIR="PG19_NEW"
else
    INST_DIR=""
fi
PSQL_BIN="$SCRIPT_DIR/$INST_DIR/tmp_install/bin/psql"

# Write workloads: restore the database from its clean template before the test
if { [ "$WORKLOAD" = "tpcc" ] || [ "$WORKLOAD" = "ycsb" ]; } && [ -n "$INST_DIR" ]; then
    "$SCRIPT_DIR/start.sh" "$PORT"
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

# Restart PostgreSQL instance based on port to reset metrics
echo "=== Restarting PostgreSQL on port $PORT to reset metrics ==="
if [ "$PORT" = "5432" ] || [ "$PORT" = "5433" ]; then
    "$SCRIPT_DIR/stop.sh" "$PORT"
    "$SCRIPT_DIR/start.sh" "$PORT"
else
    echo "Warning: Unknown port $PORT. Skipping PostgreSQL restart."
fi
echo ""

# Reset PostgreSQL stats so we don't accumulate metrics from data loading or previous runs
echo "=== Resetting PostgreSQL statistics for workload database '$WORKLOAD' on port $PORT ==="

if [ -n "$INST_DIR" ] && [ -d "$SCRIPT_DIR/$INST_DIR/tmp_install/bin" ]; then
    PSQL_BIN="$SCRIPT_DIR/$INST_DIR/tmp_install/bin/psql"
    # Reset current database stats
    PGPASSWORD=postgres "$PSQL_BIN" -h localhost -p "$PORT" -U postgres -d "$WORKLOAD" -c "SELECT pg_stat_reset();" || echo "Warning: Could not reset database stats (database might not exist yet)"
    # Reset shared statistics (bgwriter, io, checkpointer and wal)
    PGPASSWORD=postgres "$PSQL_BIN" -h localhost -p "$PORT" -U postgres -d postgres -c "SELECT pg_stat_reset_shared('bgwriter'); SELECT pg_stat_reset_shared('io'); SELECT pg_stat_reset_shared('checkpointer'); SELECT pg_stat_reset_shared('wal');" || echo "Warning: Could not reset shared stats"
else
    echo "Warning: Could not find psql binary to reset stats."
fi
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
    RESULTS_DIR="results_smoke/${WORKLOAD}/port_${PORT}/${TIMESTAMP}"
else
    RESULTS_DIR="results/${WORKLOAD}/port_${PORT}/${TIMESTAMP}"
fi
mkdir -p "$RESULTS_DIR"

# Run Benchbase test
echo "Results will be saved in: benchbase-postgres/$RESULTS_DIR/"
LANG=en_US.UTF-8 java -Duser.language=en -Duser.country=US -jar benchbase.jar -b "$WORKLOAD" -c "config/postgres/run_${WORKLOAD}_config.xml" --execute=true -d "$RESULTS_DIR"

# Collect shared I/O statistics (not collected natively by Benchbase) and
# inject them into the *.metrics.json produced by this run.
echo ""
echo "=== Collecting pg_stat_io, pg_stat_checkpointer and pg_stat_wal ==="
STATS_FILE="$RESULTS_DIR/pg_shared_stats.json"
PGPASSWORD=postgres "$PSQL_BIN" -h localhost -p "$PORT" -U postgres -d postgres -X -At -v ON_ERROR_STOP=1 -c "
SELECT json_build_object(
  'pg_stat_io',           (SELECT COALESCE(json_agg(row_to_json(t)), '[]'::json) FROM pg_stat_io t),
  'pg_stat_checkpointer', (SELECT COALESCE(json_agg(row_to_json(t)), '[]'::json) FROM pg_stat_checkpointer t),
  'pg_stat_wal',          (SELECT COALESCE(json_agg(row_to_json(t)), '[]'::json) FROM pg_stat_wal t)
);" > "$STATS_FILE"

python3 - "$RESULTS_DIR" "$STATS_FILE" <<'PYEOF'
import glob, json, os, sys
results_dir, stats_file = sys.argv[1], sys.argv[2]
with open(stats_file) as f:
    stats = json.load(f)
files = sorted(glob.glob(os.path.join(results_dir, "*.metrics.json")), key=os.path.getmtime)
if not files:
    print("Warning: no *.metrics.json found in", results_dir, "- stats kept in", stats_file)
    sys.exit(0)
target = files[-1]
with open(target) as f:
    data = json.load(f)
data.update(stats)
with open(target, "w") as f:
    json.dump(data, f, indent=2)
print("Injected pg_stat_io (%d rows), pg_stat_checkpointer, pg_stat_wal into %s"
      % (len(stats.get("pg_stat_io", [])), target))
PYEOF

echo ""
echo "=== Test completed successfully! ==="

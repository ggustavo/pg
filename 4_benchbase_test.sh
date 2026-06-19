#!/usr/bin/env bash

# Exit immediately if a command exits with a non-zero status
set -e

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
WORKLOAD=$1
PORT=$2
BENCHBASE_DIR="$SCRIPT_DIR/benchbase-postgres"

# Validate mandatory parameters
if [ -z "$WORKLOAD" ] || [ -z "$PORT" ]; then
    echo "Usage: $0 <workload> <port>"
    echo "  workload: tpcc, tpch, or ycsb"
    echo "  port: database port (e.g. 5432, 5433)"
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

echo "=== Running Benchbase Test ==="
echo "Workload: $WORKLOAD"
echo "Port:     $PORT"
echo ""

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
if [ "$PORT" = "5432" ]; then
    INST_DIR="PG18_BASE"
elif [ "$PORT" = "5433" ]; then
    INST_DIR="PG18_NEW"
else
    INST_DIR=""
fi

if [ -n "$INST_DIR" ] && [ -d "$SCRIPT_DIR/$INST_DIR/tmp_install/bin" ]; then
    PSQL_BIN="$SCRIPT_DIR/$INST_DIR/tmp_install/bin/psql"
    # Reset current database stats
    PGPASSWORD=postgres "$PSQL_BIN" -h localhost -p "$PORT" -U postgres -d "$WORKLOAD" -c "SELECT pg_stat_reset();" || echo "Warning: Could not reset database stats (database might not exist yet)"
    # Reset shared statistics (bgwriter and io)
    PGPASSWORD=postgres "$PSQL_BIN" -h localhost -p "$PORT" -U postgres -d postgres -c "SELECT pg_stat_reset_shared('bgwriter'); SELECT pg_stat_reset_shared('io');" || echo "Warning: Could not reset shared stats"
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

# Define results directory based on workload, port, and timestamp
TIMESTAMP=$(date +"%Y-%m-%d_%H-%M-%S")
RESULTS_DIR="results/${WORKLOAD}/port_${PORT}/${TIMESTAMP}"
mkdir -p "$RESULTS_DIR"

# Run Benchbase test
echo "Results will be saved in: benchbase-postgres/$RESULTS_DIR/"
LANG=en_US.UTF-8 java -Duser.language=en -Duser.country=US -jar benchbase.jar -b "$WORKLOAD" -c "config/postgres/run_${WORKLOAD}_config.xml" --execute=true -d "$RESULTS_DIR"

echo ""
echo "=== Test completed successfully! ==="

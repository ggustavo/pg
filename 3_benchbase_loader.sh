#!/usr/bin/env bash

# Exit immediately if a command exits with a non-zero status
set -e

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
source "$SCRIPT_DIR/lib_targets.sh"  # BENCH_CPUS
PSQL="$SCRIPT_DIR/PG19_BASE/tmp_install/bin/psql"
BENCHBASE_DIR="$SCRIPT_DIR/benchbase-postgres"

WORKLOAD=$1
PORT=$2

# Validate mandatory parameters
if [ -z "$WORKLOAD" ] || [ -z "$PORT" ]; then
    echo "Usage: $0 <workload> <port>"
    echo "  workload: tpcc, tpch, ycsb, or all"
    echo "  port: database port (e.g. 5432, 5433)"
    exit 1
fi

WORKLOAD=$(echo "$WORKLOAD" | tr '[:upper:]' '[:lower:]')

# Determine workloads to process
if [ "$WORKLOAD" = "all" ]; then
    WORKLOADS=("tpcc" "tpch" "ycsb")
else
    if [ "$WORKLOAD" != "tpcc" ] && [ "$WORKLOAD" != "tpch" ] && [ "$WORKLOAD" != "ycsb" ]; then
        echo "Error: Invalid workload '$WORKLOAD'. Choose from: tpcc, tpch, ycsb, or all"
        exit 1
    fi
    WORKLOADS=("$WORKLOAD")
fi

if [ ! -d "$BENCHBASE_DIR" ]; then
    echo "Error: Benchbase installation not found at $BENCHBASE_DIR."
    echo "Please make sure Benchbase is compiled and extracted first."
    exit 1
fi

# Prevent loading from competing with active builds or benchmarks for CPU/I/O
LOCK_FILE="/tmp/pg_benchbase_openbot.lock"
exec 9>"$LOCK_FILE"
if ! flock -n 9; then
    echo "Error: Another build or benchmark is already running (lock held on $LOCK_FILE). Aborting to avoid CPU/I/O contention."
    exit 1
fi

echo "=== Creating Databases on Port $PORT ==="
for db in "${WORKLOADS[@]}"; do
    echo "Checking database '$db'..."
    if ! PGPASSWORD=postgres "$PSQL" -h localhost -p "$PORT" -U postgres -d postgres -tc "SELECT 1 FROM pg_database WHERE datname = '$db'" | grep -q 1; then
        echo "Creating database '$db'..."
        PGPASSWORD=postgres "$PSQL" -h localhost -p "$PORT" -U postgres -d postgres -c "CREATE DATABASE $db;"
    else
        echo "Database '$db' already exists."
    fi
done

echo ""
echo "=== Loading Data into Databases ==="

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

for workload in "${WORKLOADS[@]}"; do
    echo ""
    echo "--- Loading workload $workload ---"
    generate_config "$workload" "$PORT" "$workload"
    
    # Run Benchbase loader
    LANG=en_US.UTF-8 taskset -c "$BENCH_CPUS" java -Duser.language=en -Duser.country=US -jar benchbase.jar -b "$workload" -c "config/postgres/run_${workload}_config.xml" --create=true --load=true

    # Post-load maintenance: refresh stats and flush dirty pages
    echo "Running VACUUM ANALYZE + CHECKPOINT on '$workload'..."
    PGPASSWORD=postgres "$PSQL" -h localhost -p "$PORT" -U postgres -d "$workload" -v ON_ERROR_STOP=1 -c "VACUUM ANALYZE;" -c "CHECKPOINT;"

    # Write workloads: keep a clean template copy to restore before each test
    if [ "$workload" = "tpcc" ] || [ "$workload" = "ycsb" ]; then
        echo "Creating clean template database '${workload}_clean' from '$workload'..."
        PGPASSWORD=postgres "$PSQL" -h localhost -p "$PORT" -U postgres -d postgres -v ON_ERROR_STOP=1 \
            -c "DROP DATABASE IF EXISTS ${workload}_clean;" \
            -c "CREATE DATABASE ${workload}_clean WITH TEMPLATE ${workload} STRATEGY FILE_COPY;" \
            -c "CHECKPOINT;"
    fi
    echo "Database size for '$workload': $(PGPASSWORD=postgres "$PSQL" -h localhost -p "$PORT" -U postgres -d postgres -Atc "SELECT pg_size_pretty(pg_database_size('$workload'));")"
done

echo ""
echo "=== Loading process completed successfully! ==="

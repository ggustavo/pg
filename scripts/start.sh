#!/usr/bin/env bash

# Exit immediately if a command exits with a non-zero status
set -e

if [ -z "$1" ]; then
    echo "Usage: $0 <target>"
    echo "  target: base (port 5432), a version name, or 5433 (current version)"
    exit 1
fi

source "$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)/lib_targets.sh"
resolve_target "$1"
POSTGRES_BIN_DIR="$BIN_DIR"
POSTGRES_DATA_DIR="$DATA_DIR"

echo "=== Starting Postgres ($LABEL) on port $PORT ==="

# 1. Verify Postgres installation
if [ ! -d "$POSTGRES_BIN_DIR" ]; then
    echo "Error: Postgres binaries not found at $POSTGRES_BIN_DIR."
    echo "Please run scripts/2_compile.sh base first."
    exit 1
fi

# Only one server at a time can use the data directory
require_free_lock
RUNNING="$(running_target)"
if [ -n "$RUNNING" ] && [ "$RUNNING" != "$LABEL" ]; then
    echo "Error: '$RUNNING' is already running. Stop it first."
    exit 1
fi

# 2. The data directory comes from a frozen package (or from scripts/3_create_snapshot.sh)
if [ ! -f "$POSTGRES_DATA_DIR/PG_VERSION" ]; then
    echo "Error: No data directory at $POSTGRES_DATA_DIR."
    echo "Restore a frozen package first: scripts/restore_data.sh <ycsb|tpcc|tpch> (benchlab does it in every round)"
    exit 1
fi

# 3. Start Postgres if it's not running
if ! "$POSTGRES_BIN_DIR/pg_ctl" status -D "$POSTGRES_DATA_DIR" >/dev/null 2>&1; then
    # Check if port is busy
    if nc -z localhost "$PORT" >/dev/null 2>&1 || lsof -i :"$PORT" >/dev/null 2>&1; then
        echo "Warning: Port $PORT seems to be in use. Postgres start might fail or conflict."
    fi

    # Build runtime options from config/benchmark_pg.conf (both ports) and the
    # parameters frozen with the version (5433 only). Extra options can be passed via
    # the EXTRA_PG_OPTS environment variable (e.g. "-c debug_io_direct=data").
    PG_OPTS="-p $PORT"
    load_conf() {
        local conf_file=$1
        [ -f "$conf_file" ] || return 0
        echo "Applying runtime parameters from ${conf_file#"$ROOT_DIR/"}:"
        while IFS= read -r line || [ -n "$line" ]; do
            line="${line%%#*}"
            line="$(echo "$line" | sed -e 's/^[[:space:]]*//' -e 's/[[:space:]]*$//')"
            [ -z "$line" ] && continue
            local key="${line%%=*}"
            local val="${line#*=}"
            key="$(echo "$key" | sed -e 's/[[:space:]]*$//')"
            val="$(echo "$val" | sed -e 's/^[[:space:]]*//')"
            echo "  - $key=$val"
            PG_OPTS="$PG_OPTS -c $key=$val"
        done < "$conf_file"
    }
    load_conf "$CONFIG_DIR/benchmark_pg.conf"
    if [ "$PORT" = "5433" ]; then
        load_conf "$VERSION_DIR/version.conf"
    fi
    if [ -n "$EXTRA_PG_OPTS" ]; then
        echo "Applying EXTRA_PG_OPTS: $EXTRA_PG_OPTS"
        PG_OPTS="$PG_OPTS $EXTRA_PG_OPTS"
    fi

    echo "Starting Postgres server (CPUs $PG_CPUS)..."
    # 9>&-: the server must not inherit the benchmark lock held by the caller
    taskset -c "$PG_CPUS" "$POSTGRES_BIN_DIR/pg_ctl" -D "$POSTGRES_DATA_DIR" -o "$PG_OPTS" -l "$POSTGRES_DATA_DIR/server.log" -w start 9>&-
    echo "$LABEL" > "$RUNNING_FILE"
    if [ "$PORT" = "5433" ]; then
        echo "$LABEL" > "$ACTIVE_FILE"
    fi
    # Wait for the server to accept connections
    sleep 3
    echo "Postgres started successfully!"
else
    echo "Postgres ($LABEL) is already running."
fi

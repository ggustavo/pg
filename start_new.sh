#!/usr/bin/env bash

# Exit immediately if a command exits with a non-zero status
set -e

# Get the directory where this script is located
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

POSTGRES_BIN_DIR="$SCRIPT_DIR/PG18_NEW/tmp_install/bin"
POSTGRES_DATA_DIR="$SCRIPT_DIR/PG18_NEW/tmp_install/data"

echo "=== Starting Postgres (PG18_NEW) ==="

# 1. Verify Postgres installation
if [ ! -d "$POSTGRES_BIN_DIR" ]; then
    echo "Error: Postgres binaries not found at $POSTGRES_BIN_DIR."
    echo "Please run 2_compile_new.sh first."
    exit 1
fi

# 2. Initialize database cluster if not already done
SET_PASSWORD=false
if [ ! -d "$POSTGRES_DATA_DIR" ]; then
    echo "Initializing database cluster in $POSTGRES_DATA_DIR..."
    "$POSTGRES_BIN_DIR/initdb" -U postgres -D "$POSTGRES_DATA_DIR"
    SET_PASSWORD=true
fi

# 3. Start Postgres if it's not running
if ! "$POSTGRES_BIN_DIR/pg_ctl" status -D "$POSTGRES_DATA_DIR" >/dev/null 2>&1; then
    # Check if default port 5433 is busy
    if nc -z localhost 5433 >/dev/null 2>&1 || lsof -i :5433 >/dev/null 2>&1; then
        echo "Warning: Port 5433 seems to be in use. Postgres start might fail or conflict."
    fi

    echo "Starting Postgres server on port 5433..."
    "$POSTGRES_BIN_DIR/pg_ctl" -D "$POSTGRES_DATA_DIR" -o "-p 5433" -l "$POSTGRES_DATA_DIR/server.log" start
    # Wait for the server to accept connections
    sleep 3
    echo "Postgres started successfully!"

    if [ "$SET_PASSWORD" = true ]; then
        echo "Configuring password for default 'postgres' user..."
        "$POSTGRES_BIN_DIR/psql" -U postgres -p 5433 -d postgres -c "ALTER USER postgres PASSWORD 'postgres';"
    fi
else
    echo "Postgres is already running."
fi

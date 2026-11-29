#!/usr/bin/env bash

# Exit immediately if a command exits with a non-zero status
set -e

PORT=$1

if [ -z "$PORT" ]; then
    echo "Usage: $0 <port>"
    echo "  port: database port (e.g. 5432, 5433)"
    exit 1
fi

if [ "$PORT" = "5432" ]; then
    DB_NAME="PG19_BASE"
elif [ "$PORT" = "5433" ]; then
    DB_NAME="PG19_NEW"
else
    echo "Error: Unsupported port '$PORT'. Only 5432 and 5433 are supported."
    exit 1
fi

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
POSTGRES_BIN_DIR="$SCRIPT_DIR/$DB_NAME/tmp_install/bin"
POSTGRES_DATA_DIR="$SCRIPT_DIR/$DB_NAME/tmp_install/data"

echo "=== Starting Postgres ($DB_NAME) on port $PORT ==="

# 1. Verify Postgres installation
if [ ! -d "$POSTGRES_BIN_DIR" ]; then
    echo "Error: Postgres binaries not found at $POSTGRES_BIN_DIR."
    if [ "$DB_NAME" = "PG19_BASE" ]; then
        echo "Please run ./2_compile.sh base first."
    else
        echo "Please run ./2_compile.sh new first."
    fi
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
    # Check if port is busy
    if nc -z localhost "$PORT" >/dev/null 2>&1 || lsof -i :"$PORT" >/dev/null 2>&1; then
        echo "Warning: Port $PORT seems to be in use. Postgres start might fail or conflict."
    fi

    echo "Starting Postgres server..."
    "$POSTGRES_BIN_DIR/pg_ctl" -D "$POSTGRES_DATA_DIR" -o "-p $PORT" -l "$POSTGRES_DATA_DIR/server.log" start
    # Wait for the server to accept connections
    sleep 3
    echo "Postgres started successfully!"

    if [ "$SET_PASSWORD" = true ]; then
        echo "Configuring password for default 'postgres' user..."
        "$POSTGRES_BIN_DIR/psql" -U postgres -p "$PORT" -d postgres -c "ALTER USER postgres PASSWORD 'postgres';"
    fi
else
    echo "Postgres ($DB_NAME) is already running."
fi

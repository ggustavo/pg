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
    DB_NAME="PG18_BASE"
elif [ "$PORT" = "5433" ]; then
    DB_NAME="PG18_NEW"
else
    echo "Error: Unsupported port '$PORT'. Only 5432 and 5433 are supported."
    exit 1
fi

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
POSTGRES_BIN_DIR="$SCRIPT_DIR/$DB_NAME/tmp_install/bin"
POSTGRES_DATA_DIR="$SCRIPT_DIR/$DB_NAME/tmp_install/data"

echo "=== Stopping Postgres ($DB_NAME) on port $PORT ==="

# 1. Verify Postgres installation
if [ ! -d "$POSTGRES_BIN_DIR" ]; then
    echo "Error: Postgres binaries not found at $POSTGRES_BIN_DIR."
    exit 1
fi

# 2. Stop Postgres if it is running
if "$POSTGRES_BIN_DIR/pg_ctl" status -D "$POSTGRES_DATA_DIR" >/dev/null 2>&1; then
    echo "Stopping Postgres server..."
    "$POSTGRES_BIN_DIR/pg_ctl" -D "$POSTGRES_DATA_DIR" stop -m fast
    echo "Postgres stopped successfully!"
else
    echo "Postgres ($DB_NAME) is not running."
fi

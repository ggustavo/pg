#!/usr/bin/env bash

# Exit immediately if a command exits with a non-zero status
set -e

# Get the directory where this script is located
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

POSTGRES_BIN_DIR="$SCRIPT_DIR/PG18_BASE/tmp_install/bin"
POSTGRES_DATA_DIR="$SCRIPT_DIR/PG18_BASE/tmp_install/data"

echo "=== Stopping Postgres (PG18_BASE) ==="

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
    echo "Postgres is not running."
fi

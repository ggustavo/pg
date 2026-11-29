#!/usr/bin/env bash

# Exit immediately if a command exits with a non-zero status
set -e

PORT=$1

if [ -z "$PORT" ]; then
    echo "Checking both instances..."
    $0 5432 || true
    echo "----------------------------------------"
    $0 5433 || true
    exit 0
fi

if [ "$PORT" = "5432" ]; then
    DB_NAME="PG19_BASE"
elif [ "$PORT" = "5433" ]; then
    DB_NAME="PG19_NEW"
else
    echo "Error: Invalid port '$PORT'. Only 5432 and 5433 are supported."
    exit 1
fi

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
POSTGRES_BIN_DIR="$SCRIPT_DIR/$DB_NAME/tmp_install/bin"
POSTGRES_DATA_DIR="$SCRIPT_DIR/$DB_NAME/tmp_install/data"

echo "=== Checking Status for $DB_NAME (Port $PORT) ==="

if [ ! -d "$POSTGRES_BIN_DIR" ] || [ ! -d "$POSTGRES_DATA_DIR" ]; then
    echo "Status: OFFLINE (Not initialized/compiled)"
    exit 0
fi

# Check if Postgres is running using pg_ctl status (reads PID file, zero database connection load)
if "$POSTGRES_BIN_DIR/pg_ctl" status -D "$POSTGRES_DATA_DIR" >/dev/null 2>&1; then
    echo "Status: ONLINE"
    echo ""
    echo "Databases List and Sizes:"
    
    # Query database sizes (runs once, formats sizes cleanly)
    if "$POSTGRES_BIN_DIR/psql" -p "$PORT" -U postgres -d postgres -t -A -c \
        "SELECT '  - ' || datname || ': ' || pg_database_size(datname) || ' bytes (' || pg_size_pretty(pg_database_size(datname)) || ')' FROM pg_database WHERE NOT datistemplate;" 2>/dev/null; then
        :
    else
        echo "  (Could not connect to query database sizes - database might be starting up or rejecting connections)"
    fi
else
    echo "Status: OFFLINE"
fi

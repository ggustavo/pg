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

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
source "$SCRIPT_DIR/lib_targets.sh"
if [ "$PORT" = "5433" ] && [ -z "$(default_version)" ]; then
    echo "=== Checking Status for port 5433 ==="
    echo "Status: OFFLINE (no compiled version)"
    exit 0
fi
resolve_target "$PORT"

echo "=== Checking Status for $LABEL (Port $PORT) ==="

if [ ! -d "$BIN_DIR" ] || [ ! -d "$DATA_DIR" ]; then
    echo "Status: OFFLINE (Not initialized/compiled)"
    exit 0
fi

if [ "$PORT" = "5433" ]; then
    RUNNING="$(running_version)"
    if [ -n "$RUNNING" ] && [ "$RUNNING" != "$LABEL" ]; then
        echo "Status: OFFLINE (port 5433 is running '$RUNNING')"
        exit 0
    fi
fi

# Check if Postgres is running using pg_ctl status (reads PID file, zero database connection load)
if "$BIN_DIR/pg_ctl" status -D "$DATA_DIR" >/dev/null 2>&1; then
    echo "Status: ONLINE"
    echo ""
    echo "Databases List and Sizes:"
    
    # Query database sizes (runs once, formats sizes cleanly)
    if "$BIN_DIR/psql" -p "$PORT" -U postgres -d postgres -t -A -c \
        "SELECT '  - ' || datname || ': ' || pg_database_size(datname) || ' bytes (' || pg_size_pretty(pg_database_size(datname)) || ')' FROM pg_database WHERE NOT datistemplate;" 2>/dev/null; then
        :
    else
        echo "  (Could not connect to query database sizes - database might be starting up or rejecting connections)"
    fi
else
    echo "Status: OFFLINE"
fi

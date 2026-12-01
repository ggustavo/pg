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

if [ ! -d "$BIN_DIR" ]; then
    echo "Status: OFFLINE (Not compiled)"
    exit 0
fi

# Check which target is using the data directory (reads PID file, zero database connection load)
RUNNING="$(running_target)"
if [ "$RUNNING" = "$LABEL" ]; then
    echo "Status: ONLINE"
    if [ -f "$DATA_DIR/.snapshot" ]; then echo "Data package: $(cat "$DATA_DIR/.snapshot")"; fi
    echo ""
    echo "Databases List and Sizes:"
    
    # Query database sizes (runs once, formats sizes cleanly)
    if "$BIN_DIR/psql" -p "$PORT" -U postgres -d postgres -t -A -c \
        "SELECT '  - ' || datname || ': ' || pg_database_size(datname) || ' bytes (' || pg_size_pretty(pg_database_size(datname)) || ')' FROM pg_database WHERE NOT datistemplate;" 2>/dev/null; then
        :
    else
        echo "  (Could not connect to query database sizes - database might be starting up or rejecting connections)"
    fi
elif [ -n "$RUNNING" ]; then
    echo "Status: OFFLINE ('$RUNNING' is running)"
else
    echo "Status: OFFLINE"
fi

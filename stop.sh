#!/usr/bin/env bash

# Exit immediately if a command exits with a non-zero status
set -e

if [ -z "$1" ]; then
    echo "Usage: $0 <target>"
    echo "  target: base (porta 5432), nome de uma versão ou 5433 (versão em execução)"
    exit 1
fi

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
source "$SCRIPT_DIR/lib_targets.sh"
if [ "$1" = "5433" ] && ! new_server_running; then
    echo "Postgres on port 5433 is not running."
    exit 0
fi
resolve_target "$1"

echo "=== Stopping Postgres ($LABEL) on port $PORT ==="

# 1. Verify Postgres installation
if [ ! -d "$BIN_DIR" ]; then
    echo "Error: Postgres binaries not found at $BIN_DIR."
    exit 1
fi

if [ "$PORT" = "5433" ]; then
    RUNNING="$(running_version)"
    if [ -n "$RUNNING" ] && [ "$RUNNING" != "$LABEL" ]; then
        echo "Port 5433 is running '$RUNNING', not '$LABEL'. Nothing stopped (use ./stop.sh 5433)."
        exit 0
    fi
fi

# 2. Stop Postgres if it is running
if "$BIN_DIR/pg_ctl" status -D "$DATA_DIR" >/dev/null 2>&1; then
    echo "Stopping Postgres server..."
    "$BIN_DIR/pg_ctl" -D "$DATA_DIR" stop -m fast
    if [ "$PORT" = "5433" ]; then rm -f "$RUNNING_FILE"; fi
    echo "Postgres stopped successfully!"
else
    echo "Postgres ($LABEL) is not running."
fi

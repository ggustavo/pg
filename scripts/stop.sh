#!/usr/bin/env bash

# Exit immediately if a command exits with a non-zero status
set -e

if [ -z "$1" ]; then
    echo "Usage: $0 <target>"
    echo "  target: base (port 5432), a version name, or 5433 (running version)"
    exit 1
fi

source "$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)/lib_targets.sh"
if [ "$1" = "5433" ] && [ -z "$(running_version)" ]; then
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

require_free_lock
RUNNING="$(running_target)"
if [ -z "$RUNNING" ]; then
    echo "Postgres ($LABEL) is not running."
    exit 0
fi
if [ "$RUNNING" != "$LABEL" ] && [ "$RUNNING" != "unknown" ]; then
    echo "'$RUNNING' is running, not '$LABEL'. Nothing stopped."
    exit 0
fi

# 2. Stop Postgres
stop_server
echo "Postgres stopped successfully!"

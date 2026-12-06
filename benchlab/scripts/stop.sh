#!/usr/bin/env bash
# Usage: stop.sh
# Stop the PostgreSQL server that is running, whatever it is.
set -euo pipefail
source "$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)/lib.sh"
require_free_lock
server_running || { echo "no server running"; exit 0; }
stop_server
echo "server stopped"

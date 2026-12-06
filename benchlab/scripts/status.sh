#!/usr/bin/env bash
# Usage: status.sh
# Which server is running and which data is restored.
set -euo pipefail
source "$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)/lib.sh"
RUNNING="$(running_target)"
echo "server: ${RUNNING:-stopped}"
echo "data:   $(cat "$PGDATA_DIR/.snapshot" 2>/dev/null || echo none)"

#!/usr/bin/env bash
# Usage: sql.sh "<query>"   (or any psql arguments, e.g. -f file.sql)
# psql of the running server, connected to the database of the restored workload.
set -euo pipefail
source "$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)/lib.sh"
[ $# -ge 1 ] || { echo 'Usage: sql.sh "<query>"' >&2; exit 2; }
running_server
DB="$(cat "$SESSION_DIR/database" 2>/dev/null || echo postgres)"
if [ $# -eq 1 ] && [[ "$1" != -* ]]; then "${PSQL[@]}" -d "$DB" -c "$1"; else "${PSQL[@]}" -d "$DB" "$@"; fi

#!/usr/bin/env bash
# Usage: explain.sh <folder with .sql files> [reference file]
# EXPLAIN every query on the running server. With a reference file, fail if the plans differ (creates it if missing).
set -euo pipefail
source "$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)/lib.sh"
[ $# -ge 1 ] && [ -d "$1" ] || { echo "Usage: explain.sh <folder> [reference]" >&2; exit 2; }
running_server
DB="$(cat "$SESSION_DIR/database")"
PLANS="$(mktemp)"
trap 'rm -f "$PLANS"' EXIT
for q in $(ls "$1"/*.sql | sort -V); do
    echo "-- $(basename "$q")" >> "$PLANS"
    "${PSQL[@]}" -d "$DB" -At -c "EXPLAIN $(sed -e 's/;[[:space:]]*$//' "$q" | grep -v '^[[:space:]]*--')" >> "$PLANS"
done
REF="${2:-}"
if [ -z "$REF" ]; then
    cat "$PLANS"
elif [ ! -f "$REF" ]; then
    cp "$PLANS" "$REF"; echo "reference plans saved to $REF"
elif diff "$REF" "$PLANS"; then
    echo "plans identical to $REF"
else
    echo "Error: plans differ from $REF" >&2; exit 1
fi

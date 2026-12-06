#!/usr/bin/env bash
# Usage: save.sh [label]
# Check the server log and save the last benchmark.sh result into the comparison table (inside a runbook).
set -euo pipefail
source "$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)/lib.sh"
[ -n "${BL_EXEC_ID:-}" ] || { echo "Error: save.sh only works inside a runbook execution (bl run)" >&2; exit 2; }
OUT="$(cat "$SESSION_DIR/last_result" 2>/dev/null || true)"
[ -n "$OUT" ] && [ -d "$OUT" ] || { echo "Error: nothing to save: run benchmark.sh first" >&2; exit 1; }
LOG="$PGDATA_DIR/server.log"
cp "$LOG" "$OUT/server.log"
grep -E 'FATAL:|ERROR:' "$LOG" | cut -c25- | sort | uniq -c | sort -rn | head -n 20 > "$OUT/log_errors.txt" || true
if grep -nE 'PANIC:|TRAP:|was terminated by signal' "$LOG" >&2; then
    echo "Error: the server crashed or an assertion failed: result not saved" >&2
    exit 1
fi
python3 "$BL_DIR/bl" _save "$BL_EXEC_ID" "$BL_STEP_SEQ" "$OUT" "${1:-}"
rm -f "$SESSION_DIR/last_result"

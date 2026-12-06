#!/usr/bin/env bash
# A round is invalid when the server crashed or an assertion failed.
source "$(dirname "$0")/common.sh"
in_round || { echo "check_log needs a round" >&2; exit 2; }
LOG="$BL_ROUND_DIR/server.log"
[ -f "$LOG" ] || { echo "no server.log in the round (run stop_server first)" >&2; exit 1; }
grep -E 'FATAL:|ERROR:' "$LOG" | cut -c25- | sort | uniq -c | sort -rn | head -n 20 > "$BL_ROUND_DIR/log_errors.txt" || true
if grep -nE 'PANIC:|TRAP:|was terminated by signal' "$LOG" >&2; then
    echo "server.log has a crash or a failed assertion" >&2
    exit 1
fi
echo "server.log clean ($(wc -l < "$BL_ROUND_DIR/log_errors.txt") distinct FATAL/ERROR lines in log_errors.txt)"

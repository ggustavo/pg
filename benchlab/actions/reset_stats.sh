#!/usr/bin/env bash
# The data package carries the statistics of the data load: reset them so the round counts only itself.
source "$(dirname "$0")/common.sh"
round_target

"${PSQL[@]}" -d "$BL_DB" -q -o /dev/null -c "SELECT pg_stat_reset();"
"${PSQL[@]}" -d postgres -q -o /dev/null -c "SELECT pg_stat_reset_shared('bgwriter'); SELECT pg_stat_reset_shared('io'); SELECT pg_stat_reset_shared('checkpointer'); SELECT pg_stat_reset_shared('wal');"
if "${PSQL[@]}" -d "$BL_DB" -At -c "SHOW shared_preload_libraries" | grep -q pg_stat_statements; then
    "${PSQL[@]}" -d "$BL_DB" -q -o /dev/null -c "CREATE EXTENSION IF NOT EXISTS pg_stat_statements; SELECT pg_stat_statements_reset();"
    echo "pg_stat_statements reset"
fi
echo "statistics reset at $(date -u +%FT%TZ)"

#!/usr/bin/env bash
# Counters at the end of the measurement, before the server stops (they were reset by reset_stats).
source "$(dirname "$0")/common.sh"
round_target
D="$BL_ROUND_DIR"

"${PSQL[@]}" -d postgres -At -c "
SELECT json_build_object(
  'pg_stat_io',           (SELECT COALESCE(json_agg(row_to_json(t)), '[]'::json) FROM pg_stat_io t),
  'pg_stat_checkpointer', (SELECT COALESCE(json_agg(row_to_json(t)), '[]'::json) FROM pg_stat_checkpointer t),
  'pg_stat_wal',          (SELECT COALESCE(json_agg(row_to_json(t)), '[]'::json) FROM pg_stat_wal t),
  'pg_stat_bgwriter',     (SELECT COALESCE(json_agg(row_to_json(t)), '[]'::json) FROM pg_stat_bgwriter t),
  'pg_stat_database',     (SELECT COALESCE(json_agg(row_to_json(t)), '[]'::json) FROM pg_stat_database t WHERE t.datname = '$BL_DB')
);" > "$D/pg_shared_stats.json"

"${PSQL[@]}" -d "$BL_DB" -At -c "
SELECT json_build_object(
  'pg_statio_user_tables',  (SELECT COALESCE(json_agg(row_to_json(t)), '[]'::json) FROM pg_statio_user_tables t),
  'pg_statio_user_indexes', (SELECT COALESCE(json_agg(row_to_json(t)), '[]'::json) FROM pg_statio_user_indexes t)
);" > "$D/pg_statio_stats.json"

# PBM counters, only when the server has the PBM and it is on
if [ "$("${PSQL[@]}" -d "$BL_DB" -At -c "SELECT current_setting('pbm_enabled', true)" 2>/dev/null)" = "on" ]; then
    "${PSQL[@]}" -d "$BL_DB" -q -c "CREATE OR REPLACE FUNCTION pbm_check_invariants() RETURNS int8 LANGUAGE internal AS 'pbm_check_invariants'; CREATE OR REPLACE FUNCTION pbm_stats(OUT name text, OUT value int8) RETURNS SETOF record LANGUAGE internal AS 'pbm_stats';"
    {
        echo "# pbm_stats()"
        "${PSQL[@]}" -d "$BL_DB" -At -F$'\t' -c "SELECT name, value FROM pbm_stats();"
        echo "# pbm_check_invariants()"
        "${PSQL[@]}" -d "$BL_DB" -At -c "SELECT pbm_check_invariants();"
    } > "$D/pbm_stats.txt"
    echo "PBM counters saved"
fi

if "${PSQL[@]}" -d "$BL_DB" -At -c "SELECT 1 FROM pg_extension WHERE extname='pg_stat_statements'" | grep -q 1; then
    "${PSQL[@]}" -d "$BL_DB" -At -c "SELECT COALESCE(json_agg(t), '[]'::json) FROM (SELECT query, calls, shared_blks_hit, shared_blks_read, total_exec_time FROM pg_stat_statements) t;" > "$D/pg_stat_statements.json"
    echo "pg_stat_statements saved"
fi
echo "statistics collected"

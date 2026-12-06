#!/usr/bin/env bash
# EXPLAIN each .sql file of a folder; optionally require the same plans as a reference file.
source "$(dirname "$0")/common.sh"
round_target
DIR="$BL_P_SQL_DIR"
[[ "$DIR" = /* ]] || DIR="$BL_PG_DIR/$DIR"
[ -d "$DIR" ] || { echo "sql_dir $DIR not found" >&2; exit 1; }
OUT="$BL_ROUND_DIR/explain.txt"
: > "$OUT"
for q in $(ls "$DIR"/*.sql | sort -V); do
    echo "-- $(basename "$q")" >> "$OUT"
    "${PSQL[@]}" -d "$BL_DB" -At -c "EXPLAIN $(sed -e 's/;[[:space:]]*$//' "$q" | grep -v '^[[:space:]]*--')" >> "$OUT"
done
echo "plans written to $OUT"
REF="${BL_P_COMPARE_TO:-}"
if [ -n "$REF" ]; then
    [[ "$REF" = /* ]] || REF="$BL_EXEC_DIR/$REF"
    if [ ! -f "$REF" ]; then
        cp "$OUT" "$REF"
        echo "reference plans saved to $REF"
    elif ! diff -q "$REF" "$OUT" >/dev/null; then
        diff "$REF" "$OUT" | head -n 40 >&2
        echo "plans differ from $REF" >&2
        exit 1
    else
        echo "plans identical to $REF"
    fi
fi

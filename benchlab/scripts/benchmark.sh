#!/usr/bin/env bash
# Usage: benchmark.sh <workload> [--time N] [--terminals N] [--warmup N] [--rate N] [--weights LIST] [--sampler]
#                                [--randomSeed N] [--selectivity X] [--serial true|false]
# Run BenchBase on the server that is running and collect PostgreSQL statistics. Needs a fresh restore.sh.
# The result is only compared after scripts/save.sh.
set -euo pipefail
source "$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)/lib.sh"
[ $# -ge 1 ] || { echo "Usage: benchmark.sh <workload> [--time N] ..." >&2; exit 2; }
WORKLOAD="$1"; shift
OVERRIDES=()
SAMPLER=0
SCRIPTS_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
while [ $# -gt 0 ]; do
    case "$1" in
        --sampler) SAMPLER=1; shift ;;
        --time|--terminals|--warmup|--rate|--weights|--randomSeed|--selectivity|--serial)
            [ -n "${2:-}" ] || { echo "Error: $1 needs a value" >&2; exit 2; }
            OVERRIDES+=("${1#--}=$2"); shift 2 ;;
        *) echo "Error: unknown option $1" >&2; exit 2 ;;
    esac
done

SNAPSHOT="$(workload_field "$WORKLOAD" snapshot)"
BENCHMARK="$(workload_field "$WORKLOAD" benchmark)"
DB="$(workload_field "$WORKLOAD" database)"
XML_SRC="$ROOT_DIR/$(workload_field "$WORKLOAD" config)"
BB_DIR="$ROOT_DIR/$(workload_field "$WORKLOAD" benchbase)"
DEFAULTS="$(workload_field "$WORKLOAD" overrides)"
acquire_lock
running_server
[ "$(cat "$PGDATA_DIR/.snapshot" 2>/dev/null)" = "$SNAPSHOT" ] \
    || { echo "Error: $WORKLOAD needs 'restore.sh $WORKLOAD' (and start.sh) first" >&2; exit 1; }
[ ! -e "$SESSION_DIR/used" ] || { echo "Error: this data was already used by a benchmark: restore.sh again" >&2; exit 1; }
[ -f "$SESSION_DIR/start.json" ] || { echo "Error: start the server with scripts/start.sh" >&2; exit 1; }

if [ -n "${BL_EXEC_DIR:-}" ]; then
    OUT="$BL_EXEC_DIR/results/$(printf '%03d' "$BL_STEP_SEQ")_${WORKLOAD}_${TARGET}"
else
    OUT="$BL_DIR/data/manual/$(date -u +%Y%m%d_%H%M%S)_${WORKLOAD}_${TARGET}"
fi
mkdir -p "$OUT"
touch "$SESSION_DIR/used"
rm -f "$SESSION_DIR/last_result"
cp "$SESSION_DIR"/{start.json,settings.tsv,snapshot.json,snapshot.sha256,version.json} "$OUT/"
JAR_MD5="$(md5sum "$BB_DIR/benchbase.jar" | cut -c1-32)"
python3 -I - "$OUT" "$WORKLOAD" "$TARGET" "$JAR_MD5" "$XML_SRC" "$PORT" "$DB" "$DEFAULTS" "${OVERRIDES[@]+"${OVERRIDES[@]}"}" <<'PYEOF'
import json, re, sys
out, workload, target, jar_md5, src, port, db, defaults, *extra = sys.argv[1:]
overrides = json.loads(defaults)
overrides.update(dict(o.split("=", 1) for o in extra))
text = open(src, encoding="utf-8").read()
text = re.sub(r"<url>jdbc:postgresql://[^/]+/([^?<]+)(.*?)</url>",
              lambda m: f"<url>jdbc:postgresql://localhost:{port}/{db}{m.group(2)}</url>", text, count=1)
text = re.sub(r"<username>[^<]*</username>", "<username>postgres</username>", text, count=1)
text = re.sub(r"<password>[^<]*</password>", "<password>postgres</password>", text, count=1)
for tag, value in overrides.items():
    pattern = re.compile(rf"<{tag}>[^<]*</{tag}>")
    if not pattern.search(text):
        sys.exit(f"Error: option --{tag}: <{tag}> not found in {src}")
    text = pattern.sub(f"<{tag}>{value}</{tag}>", text, count=1)
    print(f"{tag}={value}")
open(f"{out}/workload.xml", "w", encoding="utf-8").write(text)
start = json.load(open(f"{out}/start.json"))
start["benchbase_jar_md5"] = jar_md5
json.dump(start, open(f"{out}/start.json", "w"), indent=1, sort_keys=True)
json.dump({"workload": workload, "target": target}, open(f"{out}/result.json", "w"))
PYEOF

# The data package carries the statistics of the data load: reset them so only this run counts
"${PSQL[@]}" -d "$DB" -q -o /dev/null -c "SELECT pg_stat_reset();"
"${PSQL[@]}" -d postgres -q -o /dev/null -c "SELECT pg_stat_reset_shared('bgwriter'); SELECT pg_stat_reset_shared('io'); SELECT pg_stat_reset_shared('checkpointer'); SELECT pg_stat_reset_shared('wal');"
if "${PSQL[@]}" -d "$DB" -At -c "SHOW shared_preload_libraries" | grep -q pg_stat_statements; then
    "${PSQL[@]}" -d "$DB" -q -o /dev/null -c "CREATE EXTENSION IF NOT EXISTS pg_stat_statements; SELECT pg_stat_statements_reset();"
fi

cpu_snapshot() {  # CPU ticks of every postgres process (the postmaster also counts finished backends)
    python3 -I - "$1" "$(head -n 1 "$PGDATA_DIR/postmaster.pid")" <<'PYEOF'
import json, os, sys, time
ticks = 0
for pid in os.listdir('/proc'):
    if not pid.isdigit():
        continue
    try:
        s = open(f'/proc/{pid}/stat').read()
    except OSError:
        continue
    if s[s.index('(') + 1:s.rindex(')')] != 'postgres':
        continue
    f = s[s.rindex(')') + 2:].split()
    ticks += int(f[11]) + int(f[12]) + (int(f[13]) + int(f[14]) if pid == sys.argv[2] else 0)
json.dump({"ticks": ticks, "clk_tck": os.sysconf('SC_CLK_TCK'), "t": time.time()}, open(sys.argv[1], 'w'))
PYEOF
}

vmstat 5 > "$OUT/vmstat.log" 2>&1 &
VMSTAT_PID=$!
SAMPLER_PID=""
if [ "$SAMPLER" = 1 ]; then  # optional, off by default: PostgreSQL CPU every 5 s from /proc, pinned to CPUs 2,3
    taskset -c "$BENCH_CPUS" python3 -I "$SCRIPTS_DIR/cpu_timeline.py" "$OUT/timeline.jsonl" "$PGDATA_DIR/postmaster.pid" 5 > "$OUT/sampler.log" 2>&1 &
    SAMPLER_PID=$!
fi
trap 'kill "$VMSTAT_PID" 2>/dev/null || true; [ -n "$SAMPLER_PID" ] && kill -TERM "$SAMPLER_PID" 2>/dev/null || true' EXIT
cpu_snapshot "$OUT/pg_cpu_before.json"
echo "BenchBase $BENCHMARK on CPUs $BENCH_CPUS"
(cd "$BB_DIR" && LANG=en_US.UTF-8 taskset -c "$BENCH_CPUS" java -Duser.language=en -Duser.country=US \
    -jar benchbase.jar -b "$BENCHMARK" -c "$OUT/workload.xml" --execute=true -d "$OUT")
if [ -n "$SAMPLER_PID" ]; then kill -TERM "$SAMPLER_PID" 2>/dev/null || true; wait "$SAMPLER_PID" 2>/dev/null || true; fi
cpu_snapshot "$OUT/pg_cpu_after.json"
ls "$OUT"/*.summary.json >/dev/null 2>&1 || { echo "Error: BenchBase wrote no summary.json" >&2; exit 1; }

"${PSQL[@]}" -d postgres -At -c "
SELECT json_build_object(
  'pg_stat_io',           (SELECT COALESCE(json_agg(row_to_json(t)), '[]'::json) FROM pg_stat_io t),
  'pg_stat_checkpointer', (SELECT COALESCE(json_agg(row_to_json(t)), '[]'::json) FROM pg_stat_checkpointer t),
  'pg_stat_wal',          (SELECT COALESCE(json_agg(row_to_json(t)), '[]'::json) FROM pg_stat_wal t),
  'pg_stat_bgwriter',     (SELECT COALESCE(json_agg(row_to_json(t)), '[]'::json) FROM pg_stat_bgwriter t),
  'pg_stat_database',     (SELECT COALESCE(json_agg(row_to_json(t)), '[]'::json) FROM pg_stat_database t WHERE t.datname = '$DB')
);" > "$OUT/pg_shared_stats.json"
"${PSQL[@]}" -d "$DB" -At -c "
SELECT json_build_object(
  'pg_statio_user_tables',  (SELECT COALESCE(json_agg(row_to_json(t)), '[]'::json) FROM pg_statio_user_tables t),
  'pg_statio_user_indexes', (SELECT COALESCE(json_agg(row_to_json(t)), '[]'::json) FROM pg_statio_user_indexes t)
);" > "$OUT/pg_statio_stats.json"
if [ "$("${PSQL[@]}" -d "$DB" -At -c "SELECT current_setting('pbm_enabled', true)" 2>/dev/null)" = "on" ]; then
    "${PSQL[@]}" -d "$DB" -q -c "CREATE OR REPLACE FUNCTION pbm_check_invariants() RETURNS int8 LANGUAGE internal AS 'pbm_check_invariants'; CREATE OR REPLACE FUNCTION pbm_stats(OUT name text, OUT value int8) RETURNS SETOF record LANGUAGE internal AS 'pbm_stats';"
    {
        echo "# pbm_stats()"
        "${PSQL[@]}" -d "$DB" -At -F$'\t' -c "SELECT name, value FROM pbm_stats();"
        echo "# pbm_check_invariants()"
        "${PSQL[@]}" -d "$DB" -At -c "SELECT pbm_check_invariants();"
    } > "$OUT/pbm_stats.txt"
fi
if "${PSQL[@]}" -d "$DB" -At -c "SELECT 1 FROM pg_extension WHERE extname='pg_stat_statements'" | grep -q 1; then
    "${PSQL[@]}" -d "$DB" -At -c "SELECT COALESCE(json_agg(t), '[]'::json) FROM (SELECT query, calls, shared_blks_hit, shared_blks_read, total_exec_time FROM pg_stat_statements) t;" > "$OUT/pg_stat_statements.json"
fi

echo "$OUT" > "$SESSION_DIR/last_result"
python3 -I -c 'import json,glob,sys; s=json.load(open(glob.glob(sys.argv[1]+"/*.summary.json")[0])); print("throughput", s.get("Throughput (requests/second)"), "requests", s.get("Measured Requests"))' "$OUT"
echo "result in $OUT"

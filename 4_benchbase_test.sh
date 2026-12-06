#!/usr/bin/env bash
# UMA rodada: restaura o pacote congelado, liga o alvo, mede, desliga e guarda o log.

set -e

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
source "$SCRIPT_DIR/lib_targets.sh"

usage() {
    echo "Usage: $0 <workload> <target> [--smoke] [--out <pasta>]"
    echo "  workload: ycsb, tpcc, or tpch"
    echo "  target: base (porta 5432), nome de uma versão ou 5433 (versão atual)"
    echo "  --out: pasta de destino desta rodada (deve estar vazia ou não existir)"
    exit 1
}

WORKLOAD=$(echo "$1" | tr '[:upper:]' '[:lower:]')
TARGET=${2:-}

if [ -z "$WORKLOAD" ] || [ -z "$TARGET" ]; then usage; fi
shift 2

RUN_MODE=official; RESULTS_BASE=results; OUT_DIR=""
while [ $# -gt 0 ]; do
    case "$1" in
        --smoke)  RUN_MODE=smoke;    RESULTS_BASE=results_smoke ;;
        --out)
            [ -n "${2:-}" ] || usage
            OUT_DIR="$(realpath -m "$2")"
            shift ;;
        *) echo "Error: Invalid option '$1'. Use '--smoke', '--out <pasta>' or nothing for official mode (sem aquecimento: não há --warmup)."; exit 1 ;;
    esac
    shift
done

check_workload "$WORKLOAD"
DB="$(data_workload "$WORKLOAD")"   # banco e pacote (tpch_q1q6 usa o banco tpch)
resolve_target "$TARGET"

if [ "$RUN_MODE" = "smoke" ] && [ "$PORT" != "5433" ]; then
    echo "Error: --smoke mode is only allowed for versions (port 5433)."
    exit 1
fi

if [ ! -f "$BENCHBASE_DIR/benchbase.jar" ]; then
    echo "Error: Benchbase installation not found at $BENCHBASE_DIR."
    exit 1
fi

acquire_lock
require_snapshot "$WORKLOAD"

echo "=== Running Benchbase Test ==="
echo "Workload: $WORKLOAD"
echo "Target:   $LABEL (port $PORT)"
echo "Mode:     $RUN_MODE"
echo ""

export PGPASSWORD=postgres
PSQL=("$BIN_DIR/psql" -h localhost -p "$PORT" -U postgres -X -v ON_ERROR_STOP=1)

if [ -n "$OUT_DIR" ]; then
    # Pasta dada pelo chamador (ex.: a bateria): não sobrescreve nada que já exista
    if [ -n "$(ls -A "$OUT_DIR" 2>/dev/null)" ]; then
        echo "Error: --out $OUT_DIR já tem arquivos. Não sobrescrevo."
        exit 1
    fi
    RESULTS_DIR="$OUT_DIR"
else
    RESULTS_DIR="$RESULTS_ROOT/$RESULTS_BASE/$WORKLOAD/$LABEL/$(date +"%Y-%m-%d_%H-%M-%S")"
fi
VMSTAT_PID=""

save_server_log() {
    if [ -f "$DATA_DIR/server.log" ] && [ -d "$RESULTS_DIR" ]; then
        cp -- "$DATA_DIR/server.log" "$RESULTS_DIR/server.log"
    fi
}

# CPU acumulada de todos os processos "postgres" (utime+stime, em ticks) e instante, para CPU por requisição
pg_cpu_snapshot() {
    python3 -I - "$1" "$2" <<'PYEOF'
import json, os, sys, time
ticks = 0
for pid in os.listdir('/proc'):
    if not pid.isdigit():
        continue
    try:
        with open(f'/proc/{pid}/stat') as f:
            s = f.read()
    except OSError:
        continue
    if s[s.index('(') + 1:s.rindex(')')] != 'postgres':
        continue
    fields = s[s.rindex(')') + 2:].split()
    cpu = int(fields[11]) + int(fields[12])  # utime (campo 14) + stime (campo 15)
    if int(pid) == int(sys.argv[2]):
        # postmaster: soma também cutime/cstime (campos 16 e 17), que guardam o CPU dos backends já encerrados
        cpu += int(fields[13]) + int(fields[14])
    ticks += cpu
with open(sys.argv[1], 'w') as f:
    json.dump({"ticks": ticks, "clk_tck": os.sysconf('SC_CLK_TCK'), "t": time.time()}, f)
PYEOF
}

# Em caso de falha: desliga o servidor e guarda o log para investigação
on_exit() {
    local status=$?
    if [ -n "$VMSTAT_PID" ]; then kill "$VMSTAT_PID" 2>/dev/null || true; fi
    if [ "$status" -ne 0 ]; then
        stop_server || true
        save_server_log || true
        if [ -d "$RESULTS_DIR" ]; then touch "$RESULTS_DIR/FAILED"; fi
        echo "Error: round failed (exit $status). Partial results in $RESULTS_DIR"
    fi
}
trap on_exit EXIT

restore_snapshot "$WORKLOAD"
mkdir -p "$RESULTS_DIR"

"$SCRIPT_DIR/start.sh" "$LABEL"
echo ""

# Keep with the run which code, data package and CPUs produced it
if [ -n "$VERSION_DIR" ]; then
    cp "$VERSION_DIR/version.json" "$RESULTS_DIR/version.json"
else
    printf '{"name": "base", "commit": "%s"}\n' "$(git -C "$SCRIPT_DIR/PG19_BASE" rev-parse HEAD)" > "$RESULTS_DIR/version.json"
fi
cp "$SNAPSHOT_DIR/$(snapshot_name "$WORKLOAD").json" "$RESULTS_DIR/snapshot.json"
chmod u+w "$RESULTS_DIR/snapshot.json"
{
    echo "postgres: $(taskset -pc "$(head -n 1 "$DATA_DIR/postmaster.pid")" | awk -F': ' '{print $2}')"
    echo "benchbase: $BENCH_CPUS"
} > "$RESULTS_DIR/cpu_affinity.txt"

# Reset PostgreSQL stats so we don't accumulate metrics from data loading
echo "=== Resetting PostgreSQL statistics ==="
"${PSQL[@]}" -d "$DB" -q -o /dev/null -c "SELECT pg_stat_reset();"
"${PSQL[@]}" -d postgres -q -o /dev/null -c "SELECT pg_stat_reset_shared('bgwriter'); SELECT pg_stat_reset_shared('io'); SELECT pg_stat_reset_shared('checkpointer'); SELECT pg_stat_reset_shared('wal');"

# Also record the server value of every parameter frozen with the version
# EXP-10: pg_stat_statements só quando a condição carrega a biblioteca (EXTRA_PG_OPTS). Reset junto do pg_stat_reset.
if [[ "${EXTRA_PG_OPTS:-}" == *pg_stat_statements* ]]; then
    "${PSQL[@]}" -d "$DB" -q -o /dev/null -c "CREATE EXTENSION IF NOT EXISTS pg_stat_statements; SELECT pg_stat_statements_reset();"
    {
        echo "# EXTRA_PG_OPTS: $EXTRA_PG_OPTS"
        "${PSQL[@]}" -d "$DB" -At -F$'\t' -c "SELECT name, setting FROM pg_settings WHERE name IN ('shared_preload_libraries','pg_stat_statements.track','max_parallel_workers_per_gather','pbm_bg_naest_max_age','debug_io_direct') ORDER BY name;"
    } > "$RESULTS_DIR/effective_settings.txt"
fi

EXTRA_SETTINGS=""
if [ -n "$VERSION_DIR" ]; then
    EXTRA_SETTINGS="$(sed -nE "s/^[[:space:]]*([A-Za-z_][A-Za-z0-9_.]*)[[:space:]]*=.*/,'\1'/p" "$VERSION_DIR/version.conf" | tr -d '\n')"
fi

generate_config "$WORKLOAD" "$PORT"

# Record CPU usage during the run (vmstat every 5 s) to rule out CPU saturation as a confounder
vmstat 5 > "$RESULTS_DIR/vmstat.log" 2>&1 9>&- &
VMSTAT_PID=$!

echo "Results will be saved in: $RESULTS_DIR/"
PM_PID="$(head -n 1 "$DATA_DIR/postmaster.pid")"
pg_cpu_snapshot "$RESULTS_DIR/pg_cpu_before.json" "$PM_PID"
run_benchbase "$WORKLOAD" --execute=true -d "$RESULTS_DIR"
pg_cpu_snapshot "$RESULTS_DIR/pg_cpu_after.json" "$PM_PID"

kill "$VMSTAT_PID" 2>/dev/null || true
VMSTAT_PID=""

# PBM (só versões com pbm_enabled=on): diagnóstico no fim da medição, antes de desligar.
# Funções criadas só no cluster descartável data/; falha aqui interrompe a rodada.
if [ -n "$VERSION_DIR" ] && grep -qE '^[[:space:]]*pbm_enabled[[:space:]]*=[[:space:]]*on' "$VERSION_DIR/version.conf"; then
    echo ""
    echo "=== PBM: pbm_stats() e pbm_check_invariants() (fim da medição) ==="
    "${PSQL[@]}" -d "$DB" -q -c "CREATE OR REPLACE FUNCTION pbm_check_invariants() RETURNS int8 LANGUAGE internal AS 'pbm_check_invariants'; CREATE OR REPLACE FUNCTION pbm_stats(OUT name text, OUT value int8) RETURNS SETOF record LANGUAGE internal AS 'pbm_stats';"
    {
        echo "# pbm_stats()"
        "${PSQL[@]}" -d "$DB" -At -F$'\t' -c "SELECT name, value FROM pbm_stats();"
        echo "# pbm_check_invariants()"
        "${PSQL[@]}" -d "$DB" -At -c "SELECT pbm_check_invariants();"
    } > "$RESULTS_DIR/pbm_stats.txt"
    # usagecount dos buffers (pg_buffercache), se a extensão existir no binário; falha aqui não interrompe a rodada
    if "${PSQL[@]}" -d "$DB" -q -c "CREATE EXTENSION IF NOT EXISTS pg_buffercache" 2>/dev/null; then
        {
            echo "# pg_buffercache: usagecount_max, buffers_com_usagecount_gt1, buffers_validos, buffers_total"
            "${PSQL[@]}" -d "$DB" -At -F$'\t' -c "SELECT max(usagecount), count(*) FILTER (WHERE usagecount > 1), count(*) FILTER (WHERE relfilenode IS NOT NULL), count(*) FROM pg_buffercache;"
        } >> "$RESULTS_DIR/pbm_stats.txt"
    fi
    cat "$RESULTS_DIR/pbm_stats.txt"
fi

# Versão de validação (EXP-08-PBM-VALIDADE, T3/T4): pbm_validade_stats() só existe no binário pbm_validade
# e só com pbm_enabled=on. As outras versões não entram aqui.
if [ -n "$VERSION_DIR" ] && grep -q '"approach": "pbm_validade"' "$VERSION_DIR/version.json" \
   && grep -qE '^[[:space:]]*pbm_enabled[[:space:]]*=[[:space:]]*on' "$VERSION_DIR/version.conf"; then
    echo ""
    echo "=== PBM validade: pbm_validade_stats() (fim da medição) ==="
    "${PSQL[@]}" -d "$DB" -q -c "CREATE OR REPLACE FUNCTION pbm_validade_stats(OUT name text, OUT value int8) RETURNS SETOF record LANGUAGE internal AS 'pbm_validade_stats';"
    "${PSQL[@]}" -d "$DB" -At -F$'\t' -c "SELECT name, value FROM pbm_validade_stats();" > "$RESULTS_DIR/pbm_validade_stats.txt"
    cat "$RESULTS_DIR/pbm_validade_stats.txt"
fi

# Collect shared statistics (not collected natively by Benchbase) and
# inject them into the *.metrics.json produced by this run.
echo ""
echo "=== Collecting pg_stat_io/checkpointer/wal/bgwriter/database, server settings, statio per table/index ==="
STATS_FILE="$RESULTS_DIR/pg_shared_stats.json"
STATIO_FILE="$RESULTS_DIR/pg_statio_stats.json"
"${PSQL[@]}" -d postgres -At -c "
SELECT json_build_object(
  'pg_stat_io',           (SELECT COALESCE(json_agg(row_to_json(t)), '[]'::json) FROM pg_stat_io t),
  'pg_stat_checkpointer', (SELECT COALESCE(json_agg(row_to_json(t)), '[]'::json) FROM pg_stat_checkpointer t),
  'pg_stat_wal',          (SELECT COALESCE(json_agg(row_to_json(t)), '[]'::json) FROM pg_stat_wal t),
  'psql_pg_stat_bgwriter',     (SELECT COALESCE(json_agg(row_to_json(t)), '[]'::json) FROM pg_stat_bgwriter t),
  'psql_pg_stat_database',     (SELECT COALESCE(json_agg(row_to_json(t)), '[]'::json) FROM pg_stat_database t WHERE t.datname = '$DB'),
  'psql_server_settings',      (SELECT COALESCE(json_object_agg(name, setting), '{}'::json) FROM pg_settings WHERE name IN ('buffer_replacement_policy','shared_buffers','work_mem','io_method','effective_io_concurrency','io_combine_limit','debug_io_direct','track_io_timing','track_wal_io_timing'$EXTRA_SETTINGS))
);" > "$STATS_FILE"

"${PSQL[@]}" -d "$DB" -At -c "
SELECT json_build_object(
  'psql_pg_statio_user_tables',  (SELECT COALESCE(json_agg(row_to_json(t)), '[]'::json) FROM pg_statio_user_tables t),
  'psql_pg_statio_user_indexes', (SELECT COALESCE(json_agg(row_to_json(t)), '[]'::json) FROM pg_statio_user_indexes t)
);" > "$STATIO_FILE"

# EXP-10: contadores por consulta (todas as linhas), antes de desligar o servidor
if [[ "${EXTRA_PG_OPTS:-}" == *pg_stat_statements* ]]; then
    "${PSQL[@]}" -d "$DB" -At -c "SELECT COALESCE(json_agg(t), '[]'::json) FROM (SELECT query, calls, shared_blks_hit, shared_blks_read, total_exec_time FROM pg_stat_statements) t;" > "$RESULTS_DIR/pg_stat_statements.json"
fi

python3 -I - "$RESULTS_DIR" "$STATS_FILE" "$STATIO_FILE" <<'PYEOF'
import glob, json, os, sys
results_dir, stats_files = sys.argv[1], sys.argv[2:]
stats = {}
for sf in stats_files:
    with open(sf) as f:
        stats.update(json.load(f))
files = sorted(glob.glob(os.path.join(results_dir, "*.metrics.json")), key=os.path.getmtime)
if not files:
    sys.exit("Error: no *.metrics.json found in " + results_dir)
target = files[-1]
with open(target) as f:
    data = json.load(f)
data.update(stats)
with open(target, "w") as f:
    json.dump(data, f, indent=2)
print("Injected statistics into", target)
print("Active settings:", json.dumps(stats.get("psql_server_settings", {}), sort_keys=True))
PYEOF

# Desliga e guarda o log antes que a próxima rodada apague data/
"$SCRIPT_DIR/stop.sh" "$LABEL"
save_server_log
if grep -nE 'PANIC:|TRAP:|was terminated by signal' "$RESULTS_DIR/server.log"; then
    echo "Error: the server log has a crash or assertion failure."
    exit 1
fi
grep -E 'FATAL:|ERROR:' "$RESULTS_DIR/server.log" | cut -c25- | sort | uniq -c | sort -rn | head -n 20 > "$RESULTS_DIR/log_errors.txt" || true

if [ -n "$BENCH_LAST_RUN_FILE" ]; then echo "$RESULTS_DIR" > "$BENCH_LAST_RUN_FILE"; fi

echo ""
echo "=== Test completed successfully! ==="

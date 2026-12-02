#!/usr/bin/env bash
# Bateria de um alvo (um braço) para cada workload: N rodadas, cada uma a partir do pacote congelado.
# Sem aquecimento (regra do usuário, 01/12). A trava fica com a bateria do começo ao fim.
#
# Grava em Shared/experiments (ORG-01 §2), uma pasta por workload:
#   <benchmark>/scale_factor_<x>/ex_<AAAA-MM-DD>_<HHMM>_<ID>_<rótulo>/
#     raw/<posição>_<braço>/   tudo o que a rodada gerou (BenchBase, pg_*, log: round.log)
#     meta.json                 dados da bateria (análise e decisão ficam vazias para o Pesquisador)
#     summary.md                resumo gerado por summarize.py
# --smoke: só porta 5433; grava em results_smoke/experiments, nunca em Shared/experiments.

set -e

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
source "$SCRIPT_DIR/lib_targets.sh"

usage() {
    echo "Usage: $0 <target> [--rounds N] [--smoke] [--id ID] [--label RÓTULO] [--purpose TXT] [--plan CAMINHO] [workload...]"
    echo "  defaults: --rounds 5, workloads: ycsb tpcc tpch, ID: SEMID, RÓTULO: nome do alvo"
    echo "  target: base (porta 5432), nome de uma versão ou 5433 (versão atual)"
    echo "  --smoke: só porta 5433; saída em results_smoke/experiments"
    exit 1
}

[ -n "$1" ] || usage
TARGET=$1
shift
ROUNDS=5
MODE=official
EXP_ID=SEMID
LABEL_ARG=""
PURPOSE=""
PLAN=""
WORKLOADS=()
while [ $# -gt 0 ]; do
    case "$1" in
        --rounds) [ -n "${2:-}" ] || usage; ROUNDS=$2; shift 2 ;;
        --smoke)  MODE=smoke; shift ;;
        --id)     [ -n "${2:-}" ] || usage; EXP_ID=$2; shift 2 ;;
        --label)  [ -n "${2:-}" ] || usage; LABEL_ARG=$2; shift 2 ;;
        --purpose) [ -n "${2:-}" ] || usage; PURPOSE=$2; shift 2 ;;
        --plan)    [ -n "${2:-}" ] || usage; PLAN=$2; shift 2 ;;
        --*) usage ;;
        *) check_workload "$1"; WORKLOADS+=("$1"); shift ;;
    esac
done
[[ "$ROUNDS" =~ ^[1-9][0-9]*$ ]] || usage
[ ${#WORKLOADS[@]} -gt 0 ] || WORKLOADS=("${ALL_WORKLOADS[@]}")
valid_name "$EXP_ID" || { echo "Error: --id inválido: '$EXP_ID'"; exit 1; }

resolve_target "$TARGET"
RLABEL="${LABEL_ARG:-$LABEL}"
valid_name "$RLABEL" || { echo "Error: --label inválido: '$RLABEL'"; exit 1; }
if [ "$MODE" = smoke ] && [ "$PORT" != "5433" ]; then
    echo "Error: --smoke só vale para versões (porta 5433)."
    exit 1
fi
if [ ! -f "$BENCHBASE_DIR/benchbase.jar" ]; then
    echo "Error: Benchbase installation not found at $BENCHBASE_DIR."
    exit 1
fi

acquire_lock
for w in "${WORKLOADS[@]}"; do require_snapshot "$w"; done

MODE_ARGS=()
[ "$MODE" = smoke ] && MODE_ARGS=(--smoke)
STAMP="$(date +%F)_$(date +%H%M)"

for w in "${WORKLOADS[@]}"; do
    BDIR="$(battery_dir_for "$MODE" "$w" "$EXP_ID" "$RLABEL" "$STAMP")"
    if [ -e "$BDIR" ]; then echo "Error: $BDIR já existe. Escolha outro --id ou --label."; exit 1; fi
    mkdir -p "$BDIR/raw"
    INIT_ARGS=(--experiment-id "$EXP_ID" --benchmark "$(benchmark_name "$w")" --scale "$(scale_factor "$w")"
               --sample-config "$SAMPLE_DIR/sample_${w}_config.xml"
               --postgres-cpus "$PG_CPUS" --benchbase-cpus "$BENCH_CPUS"
               --design single --arm "$LABEL=$LABEL")
    [ -n "$PURPOSE" ] && INIT_ARGS+=(--purpose "$PURPOSE")
    [ -n "$PLAN" ] && INIT_ARGS+=(--plan "$PLAN")
    python3 -I "$SCRIPT_DIR/battery_meta.py" init "$BDIR" "${INIT_ARGS[@]}" > /dev/null

    echo "=== Battery: $RLABEL | workload: $w | rounds: $ROUNDS | mode: $MODE ==="
    echo "Battery folder: $BDIR"
    mkdir -p "$BDIR/logs"
    for ((i = 1; i <= ROUNDS; i++)); do
        RDIR="$BDIR/raw/${i}_${LABEL}"
        LOG="$BDIR/logs/${i}_${LABEL}.log"
        START="$(date -Is)"
        echo "$(date +%H:%M:%S) $w round $i ..."
        status=ok
        "$SCRIPT_DIR/4_benchbase_test.sh" "$w" "$LABEL" "${MODE_ARGS[@]}" --out "$RDIR" > "$LOG" 2>&1 || status=failed
        END="$(date -Is)"
        [ -d "$RDIR" ] && mv "$LOG" "$RDIR/round.log"
        python3 -I "$SCRIPT_DIR/battery_meta.py" round "$BDIR" --pos "$i" --arm "$LABEL" --dir "$RDIR" \
            --start "$START" --end "$END" --status "$status"
        if [ "$status" = failed ]; then
            echo "FAILED: $w round $i. Battery stopped. Last lines of the round log:"
            tail -n 30 "$RDIR/round.log" 2>/dev/null || tail -n 30 "$LOG" 2>/dev/null || true
            exit 1
        fi
    done
    rmdir "$BDIR/logs" 2>/dev/null || true
    python3 -I "$SCRIPT_DIR/summarize.py" "$BDIR"
    echo "=== Battery completed: $BDIR/summary.md ==="
done

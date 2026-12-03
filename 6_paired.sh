#!/usr/bin/env bash
# Bateria pareada A/B de um benchmark (desenho do EXP-08-PBM-REVIEW-5 §4 e do §M do REVIEW-2).
# Cada rodada parte do pacote congelado; a ordem é contrabalançada (padrão do plano: ABBAAB).
# A é o controle, B o tratamento. A trava fica com a bateria do começo ao fim.
#
# Uso: ./6_paired.sh <A> <B> <benchmark> --order ABBAAB --id EXP.. --label .. [--names a,b]
#                    [--purpose TXT] [--plan CAMINHO] [--smoke]
#   benchmark: ycsb_a | ycsb_b | tpcc | tpch (ycsb_a/ycsb_b: a mistura do XML tem que bater com o nome)
#   --names: nomes curtos dos braços no meta.json e nas pastas (padrão: nome de cada alvo)
#   --smoke: só versões na porta 5433; grava em results_smoke/experiments
#
# Grava em Shared/experiments/<benchmark>/scale_factor_<x>/ex_<data>_<hora>_<ID>_<rótulo>/ (ORG-01 §2),
# com raw/<posição>_<braço>/, meta.json (desenho pareado) e summary.md (análise por par, §M.3).

set -e

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
source "$SCRIPT_DIR/lib_targets.sh"

usage() {
    echo "Usage: $0 <A> <B> <benchmark> --order ABBAAB --id EXP.. --label .. [--names a,b] [--purpose TXT] [--plan CAMINHO] [--smoke]"
    echo "  A: controle; B: tratamento (base, nome de versão ou 5433)"
    echo "  benchmark: ycsb_a | ycsb_b | tpcc | tpch"
    exit 1
}

[ $# -ge 3 ] || usage
TA=$1; TB=$2; BENCH=$3
shift 3
ORDER=ABBAAB; EXP_ID=""; RLABEL=""; NAMES=""; PURPOSE=""; PLAN=""; MODE=official
while [ $# -gt 0 ]; do
    case "$1" in
        --order)   [ -n "${2:-}" ] || usage; ORDER=$2; shift 2 ;;
        --id)      [ -n "${2:-}" ] || usage; EXP_ID=$2; shift 2 ;;
        --label)   [ -n "${2:-}" ] || usage; RLABEL=$2; shift 2 ;;
        --names)   [ -n "${2:-}" ] || usage; NAMES=$2; shift 2 ;;
        --purpose) [ -n "${2:-}" ] || usage; PURPOSE=$2; shift 2 ;;
        --plan)    [ -n "${2:-}" ] || usage; PLAN=$2; shift 2 ;;
        --smoke)   MODE=smoke; shift ;;
        *) echo "Error: opção inválida '$1'"; usage ;;
    esac
done

# Ordem: pares de posições (1,2), (3,4), ... com um A e um B em cada par
[[ "$ORDER" =~ ^[AB]+$ ]] && (( ${#ORDER} % 2 == 0 )) || { echo "Error: --order deve ser só A/B, com número par de letras (ex.: ABBAAB)."; exit 1; }
for ((k = 0; k < ${#ORDER}; k += 2)); do
    [ "${ORDER:k:1}" != "${ORDER:k+1:1}" ] || { echo "Error: --order '$ORDER': cada par (1,2), (3,4)... precisa de um A e um B."; exit 1; }
done

valid_name "$EXP_ID" || { echo "Error: --id obrigatório e válido (ex.: EXP08)."; exit 1; }
valid_name "$RLABEL" || { echo "Error: --label obrigatório e válido (ex.: off-vs-all)."; exit 1; }

case "$BENCH" in
    ycsb_a|ycsb_b|tpcc|tpch|tpch_q1q6) ;;
    *) echo "Error: benchmark inválido '$BENCH'. Use ycsb_a, ycsb_b, tpcc, tpch ou tpch_q1q6."; exit 1 ;;
esac
# Mapeamento explícito (EXP-08 §6.2, S4): tpch_q1q6 não pode virar tpch (XML serial)
case "$BENCH" in
    tpch_q1q6) W=tpch_q1q6 ;;
    *) W=${BENCH%%_*} ;;
esac
check_workload "$W"
[ "$(benchmark_name "$W")" = "$BENCH" ] || { echo "Error: o XML do YCSB é '$(benchmark_name "$W")', não '$BENCH'."; exit 1; }

resolve_target "$TA"; LA=$LABEL; PORT_A=$PORT
resolve_target "$TB"; LB=$LABEL; PORT_B=$PORT
[ "$LA" != "$LB" ] || { echo "Error: A e B são o mesmo alvo ($LA)."; exit 1; }

if [ -n "$NAMES" ]; then
    IFS=, read -r NA NB _ <<< "$NAMES"
    if [ -z "$NA" ] || [ -z "$NB" ]; then echo "Error: --names precisa de dois nomes: a,b"; exit 1; fi
else
    NA=$LA; NB=$LB
fi
valid_name "$NA" && valid_name "$NB" && [ "$NA" != "$NB" ] || { echo "Error: nomes de braço inválidos ou iguais: '$NA', '$NB'."; exit 1; }

if [ "$MODE" = smoke ] && { [ "$PORT_A" != 5433 ] || [ "$PORT_B" != 5433 ]; }; then
    echo "Error: --smoke só vale para versões (porta 5433)."
    exit 1
fi
if [ ! -f "$BENCHBASE_DIR/benchbase.jar" ]; then
    echo "Error: Benchbase installation not found at $BENCHBASE_DIR."
    exit 1
fi

acquire_lock
require_snapshot "$W"

MODE_ARGS=()
[ "$MODE" = smoke ] && MODE_ARGS=(--smoke)
STAMP="$(date +%F)_$(date +%H%M)"
BDIR="$(battery_dir_for "$MODE" "$W" "$EXP_ID" "$RLABEL" "$STAMP")"
if [ -e "$BDIR" ]; then echo "Error: $BDIR já existe. Escolha outro --label."; exit 1; fi
mkdir -p "$BDIR/raw"

ARGS=(--experiment-id "$EXP_ID" --benchmark "$BENCH" --scale "$(scale_factor "$W")"
      --sample-config "$SAMPLE_DIR/sample_${W}_config.xml"
      --postgres-cpus "$PG_CPUS" --benchbase-cpus "$BENCH_CPUS"
      --design paired --order "$ORDER" --control "$NA"
      --arm "$NA=$LA" --arm "$NB=$LB")
[ -n "$PURPOSE" ] && ARGS+=(--purpose "$PURPOSE")
[ -n "$PLAN" ] && ARGS+=(--plan "$PLAN")
python3 -I "$SCRIPT_DIR/battery_meta.py" init "$BDIR" "${ARGS[@]}" > /dev/null

echo "=== Paired battery: $NA (A, $LA) vs $NB (B, $LB) | $BENCH | order $ORDER | mode $MODE ==="
echo "Battery folder: $BDIR"
mkdir -p "$BDIR/logs"
for ((pos = 1; pos <= ${#ORDER}; pos++)); do
    letter=${ORDER:pos-1:1}
    if [ "$letter" = A ]; then T=$LA; N=$NA; else T=$LB; N=$NB; fi
    RDIR="$BDIR/raw/${pos}_${N}"
    LOG="$BDIR/logs/${pos}_${N}.log"
    START="$(date -Is)"
    echo "$(date +%H:%M:%S) round $pos ($letter: $N) ..."
    status=ok
    "$SCRIPT_DIR/4_benchbase_test.sh" "$W" "$T" "${MODE_ARGS[@]}" --out "$RDIR" > "$LOG" 2>&1 || status=failed
    END="$(date -Is)"
    [ -d "$RDIR" ] && mv "$LOG" "$RDIR/round.log"
    python3 -I "$SCRIPT_DIR/battery_meta.py" round "$BDIR" --pos "$pos" --arm "$N" --dir "$RDIR" \
        --start "$START" --end "$END" --status "$status"
    if [ "$status" = failed ]; then
        echo "FAILED: round $pos ($N). Battery stopped. Last lines of the round log:"
        tail -n 30 "$RDIR/round.log" 2>/dev/null || tail -n 30 "$LOG" 2>/dev/null || true
        exit 1
    fi
done
rmdir "$BDIR/logs" 2>/dev/null || true
python3 -I "$SCRIPT_DIR/summarize.py" "$BDIR"
echo "=== Paired battery completed: $BDIR/summary.md ==="

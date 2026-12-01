#!/usr/bin/env bash
# Bateria completa de um alvo: N rodadas por workload, cada uma partindo do pacote congelado.
# Rodadas de aquecimento (descartadas) são opcionais e desligadas por padrão.
# A trava fica com a bateria do começo ao fim.

set -e

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
source "$SCRIPT_DIR/lib_targets.sh"

usage() {
    echo "Usage: $0 <target> [--rounds N] [--warmup N] [workload...]"
    echo "  defaults: --rounds 5 --warmup 0, workloads: ycsb tpcc tpch"
    exit 1
}

[ -n "$1" ] || usage
TARGET=$1
shift
ROUNDS=5
WARMUP=0
WORKLOADS=()
while [ $# -gt 0 ]; do
    case "$1" in
        --rounds) ROUNDS=$2; shift 2 ;;
        --warmup) WARMUP=$2; shift 2 ;;
        --*) usage ;;
        *) check_workload "$1"; WORKLOADS+=("$1"); shift ;;
    esac
done
[[ "$ROUNDS" =~ ^[1-9][0-9]*$ ]] && [[ "$WARMUP" =~ ^[0-9]+$ ]] || usage
[ ${#WORKLOADS[@]} -gt 0 ] || WORKLOADS=("${ALL_WORKLOADS[@]}")

resolve_target "$TARGET"
acquire_lock
# Falha antes de começar se faltar algum pacote
for w in "${WORKLOADS[@]}"; do require_snapshot "$w"; done

BATTERY_DIR="$RESULTS_ROOT/results_batteries/$(date +"%Y-%m-%d_%H-%M-%S")_$LABEL"
mkdir -p "$BATTERY_DIR/logs"
ROUNDS_FILE="$BATTERY_DIR/rounds.tsv"
printf 'workload\tround\tresult_dir\n' > "$ROUNDS_FILE"
export BENCH_LAST_RUN_FILE="$BATTERY_DIR/.last_run"

echo "=== Battery: $LABEL | workloads: ${WORKLOADS[*]} | warm-up: $WARMUP | valid rounds: $ROUNDS ==="
echo "Battery folder: $BATTERY_DIR"

run_round() {
    local workload=$1 round=$2 log="$BATTERY_DIR/logs/$1_$2.log"
    shift 2
    echo "$(date +%H:%M:%S) $workload $round ..."
    rm -f -- "$BENCH_LAST_RUN_FILE"
    if ! "$SCRIPT_DIR/4_benchbase_test.sh" "$workload" "$LABEL" "$@" > "$log" 2>&1; then
        echo "FAILED: $workload $round. Battery stopped. Last lines of $log:"
        tail -n 30 "$log"
        exit 1
    fi
}

for w in "${WORKLOADS[@]}"; do
    for ((i = 1; i <= WARMUP; i++)); do
        run_round "$w" "warmup$i" --warmup
        # Aquecimento não entra nos resultados
        warm_dir="$(cat "$BENCH_LAST_RUN_FILE")"
        case "$warm_dir" in
            "$RESULTS_ROOT/results_warmup/"?*) rm -rf -- "$warm_dir" ;;
        esac
    done
    for ((i = 1; i <= ROUNDS; i++)); do
        run_round "$w" "round$i"
        printf '%s\t%s\t%s\n' "$w" "$i" "$(cat "$BENCH_LAST_RUN_FILE")" >> "$ROUNDS_FILE"
    done
done

rm -f -- "$BENCH_LAST_RUN_FILE"
python3 -I "$SCRIPT_DIR/summarize.py" "$BATTERY_DIR"
echo "=== Battery completed: $BATTERY_DIR/summary.md ==="

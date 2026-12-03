# Funções comuns. Uso: SCRIPT_DIR definido, depois "source lib_targets.sh".
#
# Alvos aceitos:
#   base | 5432                 baseline intocável (PG19_BASE), porta 5432
#   <nome>_AAAA_MM_DD_HH_MM     versão congelada em versions/, porta 5433
#   5433                        versão em execução; senão a última iniciada; senão a mais recente
#
# Existe UMA pasta de dados (data/), usada pela base e pelas versões. Ela é descartável:
# antes de cada rodada é apagada e recriada a partir do pacote congelado do workload.

# Divisão de CPU: PostgreSQL em 2 cores próprios; BenchBase nos outros 2, junto com os agentes
PG_CPUS="0,1"
BENCH_CPUS="2,3"

# As variáveis BENCH_* só servem para testar os scripts sem tocar nos dados e resultados oficiais
VERSIONS_DIR="$SCRIPT_DIR/versions"
PGDATA_DIR="${BENCH_DATA_DIR:-$SCRIPT_DIR/data}"
SNAPSHOT_DIR="${BENCH_SNAPSHOT_DIR:-$SCRIPT_DIR/snapshots}"
BENCHBASE_DIR="$SCRIPT_DIR/benchbase-postgres"
SAMPLE_DIR="${BENCH_SAMPLE_DIR:-$BENCHBASE_DIR/config/postgres}"
RESULTS_ROOT="${BENCH_RESULTS_ROOT:-$BENCHBASE_DIR}"
BASE_BIN_DIR="$SCRIPT_DIR/PG19_BASE/tmp_install/bin"
ACTIVE_FILE="$VERSIONS_DIR/ACTIVE"
RUNNING_FILE="$PGDATA_DIR/.running_target"
LOCK_FILE="/tmp/pg_benchbase_openbot.lock"
ALL_WORKLOADS=(ycsb tpcc tpch)
# Resultados oficiais por benchmark e escala: Shared/experiments (ver ORG-01 §2). Smoke vai para results_smoke/experiments.
EXPERIMENTS_ROOT="${BENCH_EXPERIMENTS_ROOT:-$(cd "$SCRIPT_DIR/.." && pwd)/experiments}"

# ---------------------------------------------------------------- trava

# Para scripts que compilam, geram dados ou medem. Scripts filhos herdam a trava.
acquire_lock() {
    [ -n "$BENCH_LOCK_HELD" ] && return 0
    exec 9>"$LOCK_FILE"
    if ! flock -n 9; then
        echo "Error: Another build or benchmark is already running (lock held on $LOCK_FILE). Aborting."
        exit 1
    fi
    export BENCH_LOCK_HELD=1
}

# Para comandos manuais (start/stop): não mexer no servidor durante uma bateria
require_free_lock() {
    [ -n "$BENCH_LOCK_HELD" ] && return 0
    if ! flock -n "$LOCK_FILE" true; then
        echo "Error: A build or benchmark is running (lock held on $LOCK_FILE). Server not touched."
        exit 1
    fi
}

# ---------------------------------------------------------------- versões e servidor

# Versões completas (com version.json), da mais recente para a mais antiga
list_versions() {
    local d name
    for d in "$VERSIONS_DIR"/*/; do
        [ -f "$d/version.json" ] || continue
        name="$(basename "$d")"
        echo "${name: -16} $name"
    done | sort -r | awk '{print $2}'
}

is_version() {
    [[ "$1" =~ ^[a-z][a-z0-9_-]*_[0-9]{4}(_[0-9]{2}){4}$ ]] && [ -f "$VERSIONS_DIR/$1/version.json" ]
}

server_running() {
    local pid
    [ -f "$PGDATA_DIR/postmaster.pid" ] || return 1
    pid="$(head -n 1 "$PGDATA_DIR/postmaster.pid")"
    kill -0 "$pid" 2>/dev/null
}

# "base", o nome de uma versão, "unknown" ou vazio (servidor parado)
running_target() {
    server_running || return 0
    if [ -f "$RUNNING_FILE" ]; then cat "$RUNNING_FILE"; else echo unknown; fi
}

# Versão em execução na 5433 (vazio se parada ou se quem está ligada é a base)
running_version() {
    local t
    t="$(running_target)"
    if [ -n "$t" ] && is_version "$t"; then echo "$t"; fi
}

default_version() {
    local v
    v="$(running_version)"
    if [ -z "$v" ] && [ -f "$ACTIVE_FILE" ]; then v="$(cat "$ACTIVE_FILE")"; fi
    if ! is_version "$v"; then v="$(list_versions | head -n 1)"; fi
    echo "$v"
}

# Desliga o que estiver usando a pasta de dados (pg_ctl da base serve para qualquer versão)
stop_server() {
    server_running || return 0
    echo "Stopping Postgres ($(running_target))..."
    "$BASE_BIN_DIR/pg_ctl" -D "$PGDATA_DIR" stop -m fast
    rm -f "$RUNNING_FILE"
}

# Define PORT, LABEL, BIN_DIR, DATA_DIR e VERSION_DIR (vazio para base)
resolve_target() {
    local target=$1
    DATA_DIR="$PGDATA_DIR"
    case "$target" in
        base|5432)
            PORT=5432
            LABEL=base
            VERSION_DIR=""
            BIN_DIR="$BASE_BIN_DIR"
            ;;
        *)
            if [ "$target" = "5433" ]; then
                target="$(default_version)"
                if [ -z "$target" ]; then
                    echo "Error: No compiled version found. Run ./2_compile.sh <name> first."
                    return 1
                fi
            fi
            if ! is_version "$target"; then
                echo "Error: Unknown target '$1'. Use 'base' or one of these versions:"
                list_versions | sed 's/^/  - /'
                return 1
            fi
            PORT=5433
            LABEL="$target"
            VERSION_DIR="$VERSIONS_DIR/$target"
            BIN_DIR="$VERSION_DIR/bin"
            ;;
    esac
}

# ---------------------------------------------------------------- workloads e pacotes de dados

check_workload() {
    case "$1" in
        ycsb|tpcc|tpch|tpch_q1q6) ;;
        *) echo "Error: Invalid workload '$1'. Choose from: ycsb, tpcc, tpch, tpch_q1q6"; exit 1 ;;
    esac
}

# Pacote e banco de dados de cada carga. tpch_q1q6 (EXP-08-PBM-VALIDADE §6.2) usa o pacote e o banco do
# TPC-H: só muda o XML (terminais, tempo e mistura Q1/Q6).
data_workload() {
    case "$1" in
        tpch_q1q6) echo tpch ;;
        *) echo "$1" ;;
    esac
}

scale_factor() {
    local sf
    sf="$(sed -nE 's|.*<scalefactor>[[:space:]]*([0-9.]+)[[:space:]]*</scalefactor>.*|\1|p' "$SAMPLE_DIR/sample_$1_config.xml" | head -n 1)"
    if [ -z "$sf" ]; then
        echo "Error: <scalefactor> not found in $SAMPLE_DIR/sample_$1_config.xml" >&2
        return 1
    fi
    echo "$sf"
}

# data_<pacote>_scale_factor_<x> (o pacote do tpch_q1q6 é o do tpch)
snapshot_name() {
    local sf d
    d="$(data_workload "$1")"
    sf="$(scale_factor "$d")" || return 1
    echo "data_${d}_scale_factor_$sf"
}

# Nome do benchmark na pasta da bateria (ORG-01 S6): ycsb_a, ycsb_b, tpcc, tpch.
# Para YCSB, a letra vem da mistura do XML: 95/5 = B, 50/50 = A.
benchmark_name() {
    local w=$1 mix r1 _ u4
    if [ "$w" != ycsb ]; then echo "$w"; return 0; fi
    mix="$(sed -nE 's|.*<weights>([^<]*)</weights>.*|\1|p' "$SAMPLE_DIR/sample_ycsb_config.xml" | head -n 1)"
    IFS=, read -r r1 _ _ u4 _ <<< "$mix"
    if [ "$r1" = 95 ] && [ "$u4" = 5 ]; then echo ycsb_b
    elif [ "$r1" = 50 ] && [ "$u4" = 50 ]; then echo ycsb_a
    else echo "Error: mistura YCSB sem nome A/B em sample_ycsb_config.xml: '$mix'" >&2; return 1
    fi
}

# Pasta de uma bateria: <raiz>/<benchmark>/scale_factor_<x>/ex_<AAAA-MM-DD>_<HHMM>_<ID>_<rótulo>
# battery_dir_for <official|smoke> <workload> <ID> <rótulo> <AAAA-MM-DD_HHMM>
battery_dir_for() {
    local mode=$1 w=$2 id=$3 label=$4 stamp=$5 root bench sf
    if [ "$mode" = smoke ]; then root="$RESULTS_ROOT/results_smoke/experiments"; else root="$EXPERIMENTS_ROOT"; fi
    bench="$(benchmark_name "$w")" || return 1
    sf="$(scale_factor "$w")" || return 1
    echo "$root/$bench/scale_factor_$sf/ex_${stamp}_${id}_${label}"
}

# IDs, rótulos e nomes de braço: letras, números, _, - e . (sem espaço nem barra)
valid_name() {
    [[ "$1" =~ ^[A-Za-z0-9][A-Za-z0-9_.-]*$ ]]
}

require_snapshot() {
    local name
    name="$(snapshot_name "$1")" || exit 1
    if [ ! -f "$SNAPSHOT_DIR/$name.tar.zst" ] || [ ! -f "$SNAPSHOT_DIR/$name.sha256" ]; then
        echo "Error: Frozen data package '$name' not found in $SNAPSHOT_DIR."
        echo "Create it once with ./3_create_snapshot.sh $1"
        exit 1
    fi
}

# Apaga a pasta de dados inteira (dados, WAL e log). Só apaga o que é um cluster do PostgreSQL.
remove_data() {
    stop_server
    [ -e "$PGDATA_DIR" ] || return 0
    if [ ! -f "$PGDATA_DIR/PG_VERSION" ] && [ ! -f "$PGDATA_DIR/.snapshot" ] && [ -n "$(ls -A "$PGDATA_DIR")" ]; then
        echo "Error: $PGDATA_DIR is not empty and is not a Postgres data directory. Not removing it."
        exit 1
    fi
    rm -rf -- "$PGDATA_DIR"
}

# Recria data/ a partir do pacote congelado do workload
restore_snapshot() {
    local name
    require_snapshot "$1"
    name="$(snapshot_name "$1")"
    echo "=== Restoring data from frozen package '$name' ==="
    if ! (cd "$SNAPSHOT_DIR" && sha256sum --quiet -c "$name.sha256"); then
        echo "Error: Checksum mismatch: package '$name' was changed or corrupted."
        exit 1
    fi
    remove_data
    mkdir -m 700 "$PGDATA_DIR"
    echo "$name" > "$PGDATA_DIR/.snapshot"
    (set -o pipefail; zstd -dc -q "$SNAPSHOT_DIR/$name.tar.zst" | tar -xpf - -C "$PGDATA_DIR")
    sync    # nada pendente de gravação quando o teste começar
}

# ---------------------------------------------------------------- BenchBase

# Gera run_<workload>_config.xml apontando para a porta do alvo
generate_config() {
    local workload=$1 port=$2
    local src="$SAMPLE_DIR/sample_${workload}_config.xml"
    local dest="$BENCHBASE_DIR/config/postgres/run_${workload}_config.xml"
    if [ ! -f "$src" ]; then
        echo "Error: Config source $src not found."
        exit 1
    fi
    sed -E \
        -e "s|<url>jdbc:postgresql://[^/]+/([^?]+)(.*)</url>|<url>jdbc:postgresql://localhost:${port}/$(data_workload "$workload")\2</url>|g" \
        -e "s|<username>[^<]+</username>|<username>postgres</username>|g" \
        -e "s|<password>[^<]+</password>|<password>postgres</password>|g" \
        "$src" > "$dest"
}

# run_benchbase <workload> <argumentos do BenchBase...>
run_benchbase() {
    local workload=$1
    shift
    (cd "$BENCHBASE_DIR" && LANG=en_US.UTF-8 taskset -c "$BENCH_CPUS" java -Duser.language=en -Duser.country=US \
        -jar benchbase.jar -b "$(data_workload "$workload")" -c "config/postgres/run_${workload}_config.xml" "$@")
}

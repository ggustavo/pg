# Funções comuns: resolve um alvo ("base" ou o nome de uma versão) em porta e diretórios.
# Uso: SCRIPT_DIR definido, depois "source lib_targets.sh".
#
# Alvos aceitos:
#   base | 5432                 baseline intocável (PG19_BASE), porta 5432
#   <nome>_AAAA_MM_DD_HH_MM     versão congelada em versions/, porta 5433
#   5433                        versão em execução; senão a última iniciada; senão a mais recente

# Divisão de CPU: PostgreSQL em 2 cores próprios; BenchBase nos outros 2, junto com os agentes
PG_CPUS="0,1"
BENCH_CPUS="2,3"

VERSIONS_DIR="$SCRIPT_DIR/versions"
NEW_DATA_DIR="$SCRIPT_DIR/data_new"
ACTIVE_FILE="$VERSIONS_DIR/ACTIVE"
RUNNING_FILE="$NEW_DATA_DIR/.running_version"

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

new_server_running() {
    local pid
    [ -f "$NEW_DATA_DIR/postmaster.pid" ] || return 1
    pid="$(head -n 1 "$NEW_DATA_DIR/postmaster.pid")"
    kill -0 "$pid" 2>/dev/null
}

# Versão em execução na 5433 (vazio se parada)
running_version() {
    if new_server_running && [ -f "$RUNNING_FILE" ]; then
        cat "$RUNNING_FILE"
    fi
}

default_version() {
    local v
    v="$(running_version)"
    if [ -z "$v" ] && [ -f "$ACTIVE_FILE" ]; then v="$(cat "$ACTIVE_FILE")"; fi
    if ! is_version "$v"; then v="$(list_versions | head -n 1)"; fi
    echo "$v"
}

# Define PORT, LABEL, BIN_DIR, DATA_DIR e VERSION_DIR (vazio para base)
resolve_target() {
    local target=$1
    case "$target" in
        base|5432)
            PORT=5432
            LABEL=base
            VERSION_DIR=""
            BIN_DIR="$SCRIPT_DIR/PG19_BASE/tmp_install/bin"
            DATA_DIR="$SCRIPT_DIR/PG19_BASE/tmp_install/data"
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
            DATA_DIR="$NEW_DATA_DIR"
            ;;
    esac
}

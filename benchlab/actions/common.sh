# Sourced by every action. The runner provides BL_* variables (see README.md, "Action contract").
set -euo pipefail

: "${BL_PG_DIR:?run actions through bl}"
SCRIPT_DIR="$BL_PG_DIR"
# shellcheck source=/dev/null
source "$BL_PG_DIR/lib_targets.sh"
export PGPASSWORD=postgres

in_round() { [ -n "${BL_ROUND_DIR:-}" ]; }

# PORT, BIN_DIR, VERSION_DIR and PSQL for the round's target
round_target() {
    in_round || { echo "this action needs a round" >&2; exit 2; }
    resolve_target "$BL_TARGET"
    PSQL=("$BIN_DIR/psql" -h localhost -p "$PORT" -U postgres -X -v ON_ERROR_STOP=1)
}

py() { python3 -I "$@"; }

#!/usr/bin/env bash
# Usage: new_algorithm.sh <name> [from]
# Create algorithms/<name> on branch exp/<name>, starting from the baseline, or from `from`
# (another algorithm, a branch or a commit). An existing branch exp/<name> is opened again.
set -euo pipefail
ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
REPO="$ROOT_DIR/algorithms/.repo"
CONF_DIR="$ROOT_DIR/benchlab/config/algorithms"
NAME="${1:-}"
FROM="${2:-}"
[[ "$NAME" =~ ^[a-z][a-z0-9_-]{0,29}$ ]] && [[ ! "$NAME" =~ ^(new|all|base.*)$ ]] \
    || { echo "Usage: new_algorithm.sh <name> [from]   (lowercase letters, digits, - or _)" >&2; exit 2; }
[ -d "$REPO" ] || { echo "Error: $REPO not found (scripts/clone.sh)" >&2; exit 1; }
DIR="$ROOT_DIR/algorithms/$NAME"
[ ! -e "$DIR" ] || { echo "Error: $DIR already exists" >&2; exit 1; }

if git -C "$REPO" show-ref --verify -q "refs/heads/exp/$NAME"; then
    [ -z "$FROM" ] || { echo "Error: branch exp/$NAME already exists; run without 'from' to open it" >&2; exit 1; }
    git -C "$REPO" worktree add -q "$DIR" "exp/$NAME"
    echo "opened existing branch exp/$NAME in $DIR"
else
    if [ -z "$FROM" ]; then
        START="$(git -C "$ROOT_DIR/PG19_BASE" rev-parse HEAD)"
    elif [ -d "$ROOT_DIR/algorithms/$FROM" ]; then
        START="$(git -C "$ROOT_DIR/algorithms/$FROM" rev-parse HEAD)"
    else
        START="$(git -C "$REPO" rev-parse --verify -q "$FROM^{commit}")" \
            || { echo "Error: '$FROM' is not an algorithm, branch or commit" >&2; exit 1; }
    fi
    git -C "$REPO" worktree add -q -b "exp/$NAME" "$DIR" "$START"
    echo "created $DIR on branch exp/$NAME from ${FROM:-the baseline} (${START:0:10})"
fi

CONF="$CONF_DIR/$NAME.conf"
if [ ! -f "$CONF" ]; then
    mkdir -p "$CONF_DIR"
    if [ -n "$FROM" ] && [ -f "$CONF_DIR/$FROM.conf" ]; then
        sed "s|algorithms/$FROM |algorithms/$NAME |" "$CONF_DIR/$FROM.conf" > "$CONF"
    else
        echo "# Runtime parameters frozen into every version compiled from algorithms/$NAME (key=value, one per line)." > "$CONF"
    fi
    echo "parameters of its versions: $CONF"
fi

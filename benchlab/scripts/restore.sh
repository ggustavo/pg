#!/usr/bin/env bash
# Usage: restore.sh <workload>
# Stop the server, delete data/ and recreate it from the workload's frozen package (SHA-256 checked).
set -euo pipefail
source "$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)/lib.sh"
[ $# -eq 1 ] || { echo "Usage: restore.sh <workload>" >&2; exit 2; }
acquire_lock

NAME="$(workload_field "$1" snapshot)"
DB="$(workload_field "$1" database)"
for f in "$SNAPSHOT_DIR/$NAME".{tar.zst,sha256,json}; do
    [ -f "$f" ] || { echo "Error: missing $f" >&2; exit 1; }
done
echo "checking $NAME.sha256"
(cd "$SNAPSHOT_DIR" && sha256sum --quiet -c "$NAME.sha256") || { echo "Error: checksum mismatch: $NAME" >&2; exit 1; }
t0=$(date +%s)
remove_data
mkdir -m 700 "$PGDATA_DIR"
echo "$NAME" > "$PGDATA_DIR/.snapshot"
(set -o pipefail; zstd -dc -q "$SNAPSHOT_DIR/$NAME.tar.zst" | tar -xpf - -C "$PGDATA_DIR")
mkdir -p "$SESSION_DIR"
echo "$DB" > "$SESSION_DIR/database"
cp "$SNAPSHOT_DIR/$NAME.json" "$SESSION_DIR/snapshot.json"
chmod u+w "$SESSION_DIR/snapshot.json"
cut -d' ' -f1 "$SNAPSHOT_DIR/$NAME.sha256" > "$SESSION_DIR/snapshot.sha256"
sync    # nothing left to write when the test starts
echo "restored $NAME in $(( $(date +%s) - t0 )) s"

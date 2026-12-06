#!/usr/bin/env bash
# Recreate data/ from the workload's frozen package (same steps as scripts/lib_targets.sh restore_snapshot).
source "$(dirname "$0")/common.sh"
in_round || { echo "restore_snapshot needs a round" >&2; exit 2; }

NAME="$BL_SNAPSHOT"
for f in "$SNAPSHOT_DIR/$NAME.tar.zst" "$SNAPSHOT_DIR/$NAME.sha256" "$SNAPSHOT_DIR/$NAME.json"; do
    [ -f "$f" ] || { echo "missing $f" >&2; exit 1; }
done
echo "checking $NAME.sha256"
(cd "$SNAPSHOT_DIR" && sha256sum --quiet -c "$NAME.sha256") || { echo "checksum mismatch: $NAME" >&2; exit 1; }
t0=$(date +%s)
remove_data
mkdir -m 700 "$PGDATA_DIR"
echo "$NAME" > "$PGDATA_DIR/.snapshot"
(set -o pipefail; zstd -dc -q "$SNAPSHOT_DIR/$NAME.tar.zst" | tar -xpf - -C "$PGDATA_DIR")
sync
mkdir -p "$BL_ROUND_DIR"
cp "$SNAPSHOT_DIR/$NAME.json" "$BL_ROUND_DIR/snapshot.json"
chmod u+w "$BL_ROUND_DIR/snapshot.json"
cut -d' ' -f1 "$SNAPSHOT_DIR/$NAME.sha256" > "$BL_ROUND_DIR/snapshot.sha256"
echo "restored $NAME in $(( $(date +%s) - t0 )) s"

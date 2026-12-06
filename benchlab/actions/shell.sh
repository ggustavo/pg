#!/usr/bin/env bash
# Free command, run with bash from pg/. Inside a round, psql and friends are the target's own binaries and
# already point at its server (PGHOST, PGPORT, PGUSER, PGDATABASE); BL_* variables are available too.
source "$(dirname "$0")/common.sh"
if in_round; then
    round_target
    export PATH="$BIN_DIR:$PATH" PGHOST=localhost PGPORT="$PORT" PGUSER=postgres PGDATABASE="$BL_DB"
fi
bash -c "$BL_P_CMD"

#!/usr/bin/env bash
# Stop whatever server uses data/. Inside a round, keep its server.log before the next restore deletes it.
source "$(dirname "$0")/common.sh"
stop_server
if in_round && [ -f "$PGDATA_DIR/server.log" ]; then
    cp -- "$PGDATA_DIR/server.log" "$BL_ROUND_DIR/server.log"
fi
echo "server stopped"

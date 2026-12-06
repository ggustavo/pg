#!/usr/bin/env bash
# Free command. Inside a round, use BL_ROUND_DIR, BL_TARGET, BL_DB, BL_PG_OPTS and the others.
source "$(dirname "$0")/common.sh"
if in_round; then round_target; fi
bash -c "$BL_P_CMD"

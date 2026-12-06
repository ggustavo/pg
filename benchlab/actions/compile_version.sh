#!/usr/bin/env bash
# Build PG19_NEW as a frozen, described version (the runner already holds the build/benchmark lock).
source "$(dirname "$0")/common.sh"
"$BL_PG_DIR/scripts/2_compile.sh" "$BL_P_NAME" --description "$BL_P_DESCRIPTION"

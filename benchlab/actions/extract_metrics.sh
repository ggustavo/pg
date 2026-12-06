#!/usr/bin/env bash
# Metrics, settings and condition key of the round -> metrics.json and the results database.
source "$(dirname "$0")/common.sh"
in_round || { echo "extract_metrics needs a round" >&2; exit 2; }
python3 "$BL_BENCHLAB_DIR/bl" _ingest "$BL_ROUND_ID"

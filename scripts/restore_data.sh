#!/usr/bin/env bash
# Manual use: remove data/ and recreate it from the workload's frozen package.
# benchlab rounds already do this by themselves (restore_snapshot action).

set -e

source "$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)/lib_targets.sh"

if [ -z "$1" ]; then
    echo "Usage: $0 <ycsb|tpcc|tpch>"
    exit 1
fi
check_workload "$1"
acquire_lock
restore_snapshot "$1"
echo "Data restored. Start a server with scripts/start.sh <base|version>"

#!/usr/bin/env bash
# Uso manual: apaga data/ e recria a partir do pacote congelado do workload.
# Os testes (4_benchbase_test.sh) já fazem isso sozinhos.

set -e

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
source "$SCRIPT_DIR/lib_targets.sh"

if [ -z "$1" ]; then
    echo "Usage: $0 <ycsb|tpcc|tpch>"
    exit 1
fi
check_workload "$1"
acquire_lock
restore_snapshot "$1"
echo "Data restored. Start a server with ./start.sh <base|version>"

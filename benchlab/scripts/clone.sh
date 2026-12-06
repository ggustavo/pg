#!/usr/bin/env bash

# Usage: clone.sh
# Clone the PostgreSQL sources (PG19_BASE and algorithms/pbm) and BenchBase into pg/.
set -e

# Everything is cloned into the project root (pg/, two levels up)
ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"

PG19_BASE_DIR="$ROOT_DIR/PG19_BASE"
ALGO_DIR="$ROOT_DIR/algorithms"
BENCHBASE_DIR="$ROOT_DIR/benchbase"

# 1. Setup PG19_BASE Postgres Repository
echo "=== Setting up Postgres (PG19_BASE) ==="
if [ ! -d "$PG19_BASE_DIR" ]; then
    echo "Cloning Postgres branch PG19_BASE..."
    git clone -b PG19_BASE "https://github.com/ggustavo/postgres.git" "$PG19_BASE_DIR"
else
    echo "PG19_BASE directory already exists. Skipping download."
fi

echo ""

# 2. One hidden repository holds the history of all algorithms; each algorithm is a folder (git worktree)
echo "=== Setting up the algorithms repository ==="
if [ ! -d "$ALGO_DIR/.repo" ]; then
    git clone --bare "https://github.com/ggustavo/postgres.git" "$ALGO_DIR/.repo"
    git -C "$ALGO_DIR/.repo" config remote.origin.fetch "+refs/heads/*:refs/remotes/origin/*"
    git -C "$ALGO_DIR/.repo" fetch -q origin
fi
if [ ! -d "$ALGO_DIR/pbm" ]; then
    git -C "$ALGO_DIR/.repo" worktree add "$ALGO_DIR/pbm" pbm-port-validade
fi

echo ""

# 3. Setup Benchbase Repository
echo "=== Setting up Benchbase ==="
if [ ! -d "$BENCHBASE_DIR" ]; then
    echo "Cloning Benchbase..."
    git clone "https://github.com/cmu-db/benchbase.git" "$BENCHBASE_DIR"
else
    echo "Benchbase directory already exists."
fi

echo ""
echo "Setup completed successfully!"

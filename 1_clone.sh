#!/usr/bin/env bash

# Exit immediately if a command exits with a non-zero status
set -e

# Get the directory where this script is located
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

PG19_BASE_DIR="$SCRIPT_DIR/PG19_BASE"
PG19_NEW_DIR="$SCRIPT_DIR/PG19_NEW"
BENCHBASE_DIR="$SCRIPT_DIR/benchbase"

# 1. Setup PG19_BASE Postgres Repository
echo "=== Setting up Postgres (PG19_BASE) ==="
if [ ! -d "$PG19_BASE_DIR" ]; then
    echo "Cloning Postgres branch PG19_BASE..."
    git clone -b PG19_BASE "https://github.com/ggustavo/postgres.git" "$PG19_BASE_DIR"
else
    echo "PG19_BASE directory already exists. Skipping download."
fi

echo ""

# 2. Setup PG19_NEW Postgres Repository
echo "=== Setting up Postgres (PG19_NEW) ==="
if [ ! -d "$PG19_NEW_DIR" ]; then
    echo "Cloning Postgres branch PG19_NEW..."
    git clone -b PG19_NEW "https://github.com/ggustavo/postgres.git" "$PG19_NEW_DIR"
else
    echo "PG19_NEW directory already exists. Skipping download."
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

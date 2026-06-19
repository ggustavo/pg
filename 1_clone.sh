#!/usr/bin/env bash

# Exit immediately if a command exits with a non-zero status
set -e

# Get the directory where this script is located
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

PG18_BASE_DIR="$SCRIPT_DIR/PG18_BASE"
PG18_NEW_DIR="$SCRIPT_DIR/PG18_NEW"
BENCHBASE_DIR="$SCRIPT_DIR/benchbase"

# 1. Setup PG18_BASE Postgres Repository
echo "=== Setting up Postgres (PG18_BASE) ==="
if [ ! -d "$PG18_BASE_DIR" ]; then
    echo "Cloning Postgres branch PG18_BASE..."
    git clone -b PG18_BASE "https://github.com/ggustavo/postgres.git" "$PG18_BASE_DIR"
else
    echo "PG18_BASE directory already exists. Skipping download."
fi

echo ""

# 2. Setup PG18_NEW Postgres Repository
echo "=== Setting up Postgres (PG18_NEW) ==="
if [ ! -d "$PG18_NEW_DIR" ]; then
    echo "Cloning Postgres branch PG18_NEW..."
    git clone -b PG18_NEW "https://github.com/ggustavo/postgres.git" "$PG18_NEW_DIR"
else
    echo "PG18_NEW directory already exists. Skipping download."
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

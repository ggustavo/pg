#!/usr/bin/env bash

# Exit immediately if a command exits with a non-zero status
set -e

# Get the directory where this script is located
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

TARGET=$1
if [ -z "$TARGET" ]; then
    echo "Usage: $0 <target> [--clean|-c]"
    echo "  target: 'base' or 'new'"
    exit 1
fi

if [ "$TARGET" = "base" ]; then
    DB_NAME="PG19_BASE"
elif [ "$TARGET" = "new" ]; then
    DB_NAME="PG19_NEW"
else
    echo "Error: Invalid target '$TARGET'. Use 'base' or 'new'."
    exit 1
fi

POSTGRES_DIR="$SCRIPT_DIR/$DB_NAME"
INSTALL_DIR="$SCRIPT_DIR/$DB_NAME/tmp_install"

FORCE_CLEAN=false
for arg in "${@:2}"; do
    if [ "$arg" = "--clean" ] || [ "$arg" = "-c" ]; then
        FORCE_CLEAN=true
    fi
done

echo "=== Compiling Postgres ($DB_NAME) ==="

# Check if Postgres directory exists
if [ ! -d "$POSTGRES_DIR" ]; then
    echo "Error: Postgres directory not found at $POSTGRES_DIR."
    exit 1
fi

# Prevent compilation from competing with active benchmarks for CPU/I/O
LOCK_FILE="/tmp/pg_benchbase_openbot.lock"
exec 9>"$LOCK_FILE"
if ! flock -n 9; then
    echo "Error: Another build or benchmark is already running (lock held on $LOCK_FILE). Aborting to avoid CPU/I/O contention."
    exit 1
fi

cd "$POSTGRES_DIR"

# Determine number of CPU cores for parallel build
if [[ "$OSTYPE" == "darwin"* ]]; then
    NUM_CORES=$(sysctl -n hw.ncpu)
else
    NUM_CORES=$(nproc 2>/dev/null || echo 2)
fi

# Clean previous build artifacts if clean is forced
if [ "$FORCE_CLEAN" = true ] && [ -f GNUmakefile ]; then
    echo "Cleaning old build artifacts (full clean)..."
    make distclean || true
fi

# Configure if GNUmakefile doesn't exist
if [ ! -f GNUmakefile ]; then
    echo "Configuring Postgres build (installing to $INSTALL_DIR)..."
    mkdir -p "$INSTALL_DIR"
    # Try configuring with default options first, fallback to --without-icu if it fails
    if ./configure --prefix="$INSTALL_DIR" > "$INSTALL_DIR/configure.log" 2>&1; then
        echo "Configuration successful."
    else
        echo "Default configuration failed (likely missing ICU). Retrying without ICU..."
        if ./configure --prefix="$INSTALL_DIR" --without-icu > "$INSTALL_DIR/configure.log" 2>&1; then
            echo "Configuration successful (without ICU)."
        else
            echo "Error: Configuration failed. Check $INSTALL_DIR/configure.log for details."
            exit 1
        fi
    fi
else
    echo "GNUmakefile already exists. Skipping configure step (doing incremental build)."
fi

echo "Compiling Postgres with $NUM_CORES parallel jobs..."
make -j "$NUM_CORES"

echo "Installing Postgres to $INSTALL_DIR..."
make install

echo "=== Compilation and Installation Completed ==="
echo "Executables and libraries are installed in: $INSTALL_DIR"

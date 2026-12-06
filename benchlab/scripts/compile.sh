#!/usr/bin/env bash

# Usage: compile.sh <algorithm> --description "what changed"   |   compile.sh base [--clean]
# Build algorithms/<algorithm> as a frozen version in versions/<algorithm>_<UTC time>, or rebuild the baseline.
set -e

# Sources, versions and config live in the project root (pg/, two levels up)
ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"

TARGET=$1
if [ -z "$TARGET" ]; then
    echo "Usage: $0 base [--clean|-c]"
    echo "       $0 <algorithm> [--description TEXT]   (e.g. $0 pbm -> versions/pbm_YYYY_MM_DD_HH_MM)"
    exit 1
fi

FORCE_CLEAN=false
DESCRIPTION=""
shift
while [ $# -gt 0 ]; do
    case "$1" in
        --clean|-c) FORCE_CLEAN=true ;;
        --description) [ -n "${2:-}" ] || { echo "Error: --description needs a text."; exit 1; }; DESCRIPTION="$2"; shift ;;
        *) echo "Error: unknown option '$1'."; exit 1 ;;
    esac
    shift
done

if [ "$TARGET" = "base" ]; then
    LABEL="base"
    POSTGRES_DIR="$ROOT_DIR/PG19_BASE"
    INSTALL_DIR="$POSTGRES_DIR/tmp_install"
else
    # A new frozen version built from the algorithm's own folder
    if ! [[ "$TARGET" =~ ^[a-z][a-z0-9_-]{0,29}$ ]] || [[ "$TARGET" =~ ^(new|all|base.*)$ ]] || [[ "$TARGET" =~ (pgsql|postgres) ]]; then
        echo "Error: Invalid algorithm name '$TARGET'."
        echo "Use lowercase letters, digits, '-' or '_' (max 30, starting with a letter); 'new', 'all' and 'base*' are reserved."
        exit 1
    fi
    LABEL="${TARGET}_$(date +%Y_%m_%d_%H_%M)"
    POSTGRES_DIR="$ROOT_DIR/algorithms/$TARGET"
    if [ ! -d "$POSTGRES_DIR" ]; then
        echo "Error: no algorithm '$TARGET'. Create it with new_algorithm.sh $TARGET. Existing:"
        ls "$ROOT_DIR/algorithms" 2>/dev/null | sed 's/^/  - /'
        exit 1
    fi
    INSTALL_DIR="$ROOT_DIR/versions/$LABEL"
    FORCE_CLEAN=true
    if [ -e "$INSTALL_DIR" ]; then
        echo "Error: $INSTALL_DIR already exists. Wait one minute or use another name."
        exit 1
    fi
    if [ -d "$POSTGRES_DIR/tmp_install/data" ]; then
        echo "Error: $POSTGRES_DIR/tmp_install/data still exists and a clean build would delete it."
        echo "Test data lives in data/ and snapshots/; check and remove that old folder first."
        exit 1
    fi
fi

echo "=== Compiling Postgres ($LABEL) ==="

# Check if Postgres directory exists
if [ ! -d "$POSTGRES_DIR" ]; then
    echo "Error: Postgres directory not found at $POSTGRES_DIR."
    exit 1
fi

# Prevent compilation from competing with active benchmarks for CPU/I/O
# (a runbook execution already holds it and sets BENCH_LOCK_HELD)
LOCK_FILE="/tmp/pg_benchbase_openbot.lock"
if [ -z "${BENCH_LOCK_HELD:-}" ]; then
    exec 9>"$LOCK_FILE"
    if ! flock -n 9; then
        echo "Error: Another build or benchmark is already running (lock held on $LOCK_FILE). Aborting to avoid CPU/I/O contention."
        exit 1
    fi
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

# Remove a half-built version if anything fails
if [ "$TARGET" != "base" ]; then
    mkdir -p "$INSTALL_DIR"
    trap '[ -f "$INSTALL_DIR/version.json" ] || { chmod -R u+w "$INSTALL_DIR"; rm -rf "$INSTALL_DIR"; echo "Build failed: version $LABEL discarded."; }' EXIT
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
            echo "Error: Configuration failed. Last lines of configure.log:"
            tail -n 30 "$INSTALL_DIR/configure.log"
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

if [ "$TARGET" != "base" ]; then
    for ext in pg_buffercache pg_prewarm; do
        make -C "contrib/$ext" install >/dev/null
    done

    # Freeze the runtime parameters and record where the binaries came from
    ALGO_CONF="$ROOT_DIR/benchlab/config/algorithms/$TARGET.conf"
    if [ -f "$ALGO_CONF" ]; then cp "$ALGO_CONF" "$INSTALL_DIR/version.conf"; else : > "$INSTALL_DIR/version.conf"; fi
    git update-index -q --refresh || true
    DIRTY=false
    if [ -n "$(git status --porcelain)" ]; then
        DIRTY=true
        git status --porcelain > "$INSTALL_DIR/uncommitted.txt"
        git diff HEAD > "$INSTALL_DIR/uncommitted.patch"
        echo "Warning: algorithms/$TARGET has uncommitted changes (saved in versions/$LABEL/)."
    fi
    chmod -R a-w "$INSTALL_DIR/bin" "$INSTALL_DIR/lib" "$INSTALL_DIR/share" "$INSTALL_DIR/include"
    python3 -I - "$INSTALL_DIR" "$LABEL" "$TARGET" "$(git rev-parse HEAD)" "$(git rev-parse --abbrev-ref HEAD)" "$DIRTY" "$DESCRIPTION" <<'PYEOF'
import datetime, json, os, sys
install_dir, label, approach, commit, branch, dirty, description = sys.argv[1:]
params = {}
with open(os.path.join(install_dir, "version.conf"), encoding="utf-8") as f:
    for line in f:
        line = line.split("#", 1)[0].strip()
        if "=" in line:
            k, v = line.split("=", 1)
            params[k.strip()] = v.strip()
info = {"name": label, "approach": approach, "commit": commit, "branch": branch,
        "dirty": dirty == "true", "params": params, "description": description,
        "built_at": datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds")}
with open(os.path.join(install_dir, "version.json"), "w", encoding="utf-8") as f:
    json.dump(info, f, indent=2)
PYEOF
fi

echo "=== Compilation and Installation Completed ==="
echo "Executables and libraries are installed in: $INSTALL_DIR"
if [ "$TARGET" != "base" ]; then
    echo "New version: $LABEL"
fi

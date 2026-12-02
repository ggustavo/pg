# Performance Comparison Dashboard - PostgreSQL 19 (Base vs named versions)

This repository contains a complete infrastructure to compile, configure, run, and compare the performance of PostgreSQL between **PG19_BASE** (port 5432, clean baseline) and **named versions** of new approaches (port 5433) under classic OLTP and OLAP workloads (`tpcc`, `tpch`, `ycsb`) using **CMU Benchbase**.

The results are visualized in an interactive, side-by-side dashboard that analyzes transaction throughput and database internals (buffer cache hit ratios, `pg_stat_io` breakdowns, bgwriter activity, and query execution parameters).

---

## 📂 Project Architecture

| Path | Content |
|---|---|
| `PG19_BASE/` | Untouched PostgreSQL 19 (`REL_19_STABLE`) baseline, port `5432` |
| `PG19_NEW/` | Source workshop only: whatever is checked out here is what the next version is built from |
| `versions/<name>_YYYY_MM_DD_HH_MM/` | Frozen version: binaries, `version.conf` (runtime parameters) and `version.json` (commit, branch, date) |
| `data/` | The only database cluster, used by base and versions. Disposable: recreated from a frozen package before every round |
| `snapshots/` | Frozen data packages, one per workload (`data_<workload>_scale_factor_<x>.tar.zst` + `.sha256`, `.json`, `.load.log`) |
| `benchbase-postgres/results/<workload>/<base or version>/<run date>/` | Results of each round, including its `server.log` |
| `benchbase-postgres/results_batteries/<date>_<target>/` | Battery rounds list, logs, `summary.md` and `rounds_metrics.csv` |

The timestamp in a version name is its build time (server clock, UTC). Switching versions needs no branch change: just start the one you want. Only one version can run on port `5433` at a time.

---

## 📋 Prerequisites

Ensure you have the following installed depending on your operating system:

### On macOS:
1. **C/C++ Compilation Tools**: `xcode-select --install`
2. **Homebrew**: Required to install Git LFS (`brew install git-lfs`).
3. **Java JDK 17-25** and **Apache Maven**: Required to compile and run CMU Benchbase.
4. **Git** and **Python 3**.

### On Linux (e.g., Ubuntu/Debian):
1. **PostgreSQL Compilation Dependencies**:
   ```bash
   sudo apt update
   sudo apt install build-essential libreadline-dev zlib1g-dev bison flex git python3 git-lfs zstd
   ```
2. **Java JDK** and **Apache Maven**:
   ```bash
   sudo apt install openjdk-17-jdk maven
   ```

---

## 🛠️ Step-by-Step Installation and Setup

### Step 1: Clone Repositories
Run the clone script to pull the PostgreSQL source code and CMU Benchbase:
```bash
./1_clone.sh
```

### Step 2: Compile the Baseline and a Version
```bash
# Compile the baseline (installs to PG19_BASE/tmp_install)
./2_compile.sh base

# Compile the code checked out in PG19_NEW as a new version of approach "harx"
./2_compile.sh harx      # -> versions/harx_2026_12_01_14_30
```
Every version is a full clean build. The parameters in `benchmark_pg_new.conf` are copied into the version at build time; to test other parameters, edit that file and build a new version. Uncommitted source changes are allowed but flagged and saved with the version.

`./2_compile.sh base --clean` rebuilds the baseline from scratch; do it only when asked, as it changes the reference binaries.

### Step 3: Build Benchbase
To build CMU Benchbase:
1. Navigate to the benchbase directory:
   ```bash
   cd benchbase
   ```
2. Build the package skipping formatting checks and tests:
   ```bash
   mvn clean package -DskipTests -Dfmt.skip=true
   ```
3. Extract the compiled distribution to the project root:
   ```bash
   cd ..
   tar -xf benchbase/target/benchbase-postgres.tgz -C .
   ```
   *Note: This creates the `benchbase-postgres` folder in the project root.*

---

## 🧊 Frozen Data Packages

All targets (base and versions) start every round from the same bytes. Approaches must therefore keep the on-disk format.

### 1. Create the packages (only once)
```bash
./3_create_snapshot.sh all      # or: ycsb | tpcc | tpch
```
For each workload, with the baseline binaries: new empty cluster, BenchBase load, `VACUUM (FREEZE, ANALYZE)` of all databases, `CHECKPOINT`, clean shutdown, `tar` + `zstd` of the whole data directory (data and WAL; the server log is moved to `.load.log`), SHA-256 and read-only permissions.

The scale factor comes from `benchbase-postgres/config/postgres/sample_<workload>_config.xml` and is part of the package name. An existing package is never overwritten; to create it again, delete its files on purpose. A new package means a new reference: old results are no longer comparable.

### 2. What happens before every round
Stop the server, delete `data/` (data, WAL and log), verify the checksum, extract the package, `sync`, start the target and reset statistics. After the round the server is stopped and `server.log` is saved with the results.

---

## 🚀 Running Benchmarks

### Full battery (preferred)
```bash
./5_battery.sh base                                   # 5 rounds of ycsb, tpcc and tpch
./5_battery.sh harx_2026_12_01_14_30 --rounds 3 ycsb  # custom rounds and workloads
```
No warm-up round: every round starts from the same package. The battery holds the lock from start to end, stops at the first failure and writes mean, standard deviation and coefficient of variation to `summary.md`.

Results go to `Shared/experiments/<benchmark>/scale_factor_<x>/ex_<date>_<time>_<ID>_<label>/` (one folder per workload): `raw/<position>_<arm>/` per round, `meta.json` and `summary.md`. Use `--id` and `--label` to name the battery, and `--smoke` for a test run (saved in `results_smoke/experiments/`, never in `Shared/experiments/`).
```bash
./5_battery.sh harx_2026_12_01_14_30 --rounds 1 --smoke --id SMOKE --label teste ycsb
```

### Paired A/B battery
```bash
./6_paired.sh pbm_off_2026_12_02_15_06 pbm_all_2026_12_02_15_08 ycsb_b \
    --order ABBAAB --id EXP08 --label off-vs-all --names off,all
```
A is the control, B the treatment. `benchmark` is `ycsb_a`, `ycsb_b`, `tpcc` or `tpch` (for YCSB the mix in the XML must match the name). The summary includes the per-pair analysis (d per pair, D, s_d, IC = D ± 2.48·s_d, floors, control CV, contaminated pairs) of `EXP-08-PBM-REVIEW-2.md` §M.

### Single round
```bash
./4_benchbase_test.sh tpcc base
./4_benchbase_test.sh tpcc harx_2026_12_01_14_30
./4_benchbase_test.sh tpcc harx_2026_12_01_14_30 --smoke   # saved in results_smoke/, not shown in the dashboard
./4_benchbase_test.sh tpcc harx_2026_12_01_14_30 --out /path/to/folder   # round goes to that folder (must be empty)
```
A round fails if the server log shows `PANIC`, a failed assertion or a process killed by a signal.

---

## ⚙️ Database Server Management (manual use)

A `<target>` is `base` (or `5432`), a version name, or `5433` (the version running, else the last one started, else the newest). Only one server runs at a time, because there is one data directory. `start.sh` and `stop.sh` refuse to act while a build or benchmark holds the lock.

```bash
./restore_data.sh ycsb      # recreate data/ from the ycsb package
./start.sh base
./status.sh 5432
./stop.sh base
```

PostgreSQL is pinned to CPUs 0,1 and BenchBase to CPUs 2,3 (`lib_targets.sh`).

---

## 📊 Visualizing and Comparing Results

All visualization code (dashboard interface and Flask server) resides in the dedicated `visualization/` directory.

### Step 1: Set Up Python Virtual Environment
Navigate to the `visualization` directory, create a virtual environment, and install the dependencies:
```bash
cd visualization
python3 -m venv venv
source venv/bin/activate
pip install -r requirements.txt
```

### Step 2: Start the Flask Dashboard Server
Start the local server from the `visualization` directory:
```bash
python3 server.py
```
*(Make sure your virtual environment is activated when running the server).*

### Step 3: Open Dashboard
Open **`http://localhost:5050/`** in your browser. (The server is configured to run on port `5050` by default to avoid macOS AirPlay Receiver conflicts on port 5000).

### Features & Displayed Metrics:
* **Side-by-Side Comparison Panels**: Select runs by Workload, Version (`base` or a named version), and run date; commit and frozen parameters are shown.
* **Throughput Charts**: Displays overall req/s (thick solid line) and transaction-type throughput (dashed lines, mapped consistently to colors) over time.
* **Detailed `pg_stat_io` Accordions**: Color-coded, contoured chips showing:
  * **HT (Hit Ratio)** in green (`HT % = (hits / (reads + hits)) * 100`)
  * **R (Reads Volume)** in blue
  * **W (Writes Volume)** in red
  Metrics are grouped hierarchically: **Context ➔ Backend Type ➔ Object**.
* **Database Statistics (`pg_stat_database`)**: Explores 24 transactional, session, tuple, and temp file attributes.
* **Table-level Cache Hit Ratio**: Detailed breakdown of heap and index hit ratios.
* **PostgreSQL Configuration**: Displays 18 GUC memory, WAL, background writer, and autovacuum configuration parameters gathered during the test run.
* **Interactive Help Modals**: Click on any parameter name in the dashboard to open a modal window explaining the variable's meaning.

---

## 💾 Large Files & Git LFS Configuration

Since generated trace archives can exceed GitHub's 100 MB file limit, **Git LFS (Large File Storage)** is configured in this repository.

* All `.zip` files under the `visualization` folder are automatically tracked by LFS.
* **Tracking configuration**: Stored in the [.gitattributes](file:///.gitattributes) file.
* Make sure you have Git LFS initialized in your local Git environment before pushing/pulling:
  ```bash
  git lfs install
  ```

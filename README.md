# Performance Comparison Dashboard - PostgreSQL 19 (Base vs named versions)

This repository contains a complete infrastructure to compile, configure, run, and compare the performance of PostgreSQL between **PG19_BASE** (port 5432, clean baseline) and **named versions** of new approaches (port 5433) under classic OLTP and OLAP workloads (`tpcc`, `tpch`, `ycsb`) using **CMU Benchbase**.

The results are visualized in an interactive, side-by-side dashboard that analyzes transaction throughput and database internals (buffer cache hit ratios, `pg_stat_io` breakdowns, bgwriter activity, and query execution parameters).

---

## 📂 Project Architecture

| Path | Content |
|---|---|
| `PG19_BASE/` | Untouched PostgreSQL 19 (`REL_19_STABLE`) baseline, port `5432`, data in `PG19_BASE/tmp_install/data` |
| `PG19_NEW/` | Source workshop only: whatever is checked out here is what the next version is built from |
| `versions/<name>_YYYY_MM_DD_HH_MM/` | Frozen version: binaries, `version.conf` (runtime parameters) and `version.json` (commit, branch, date) |
| `data_new/` | Single database cluster for port `5433`, shared by all versions (they must keep the on-disk format) |
| `benchbase-postgres/results/<workload>/<base or version>/<run date>/` | Results of each run |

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
   sudo apt install build-essential libreadline-dev zlib1g-dev bison flex git python3 git-lfs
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

*Warning:* `./2_compile.sh base --clean` deletes the baseline database.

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

## ⚙️ Database Server Management

Unified shell scripts manage database start and stop actions. The scripts automatically initialize the data cluster, configure default parameters, and set the password for the default `postgres` user.

A `<target>` is `base` (or `5432`), a version name, or `5433` (the version running, else the last one started, else the newest).

```bash
./start.sh base
./start.sh harx_2026_12_01_14_30
./stop.sh 5433
./status.sh 5433
```

---

## 🚀 Data Loading and Running Benchmarks

### 1. Load Schemas and Data
Ensure the target database is running, then load the test datasets by specifying both the workload and the port (both arguments are mandatory):
```bash
# Load TPC-C data on the Base database (Port 5432)
./3_benchbase_loader.sh tpcc 5432

# Load TPC-H data on the New database (Port 5433)
./3_benchbase_loader.sh tpch 5433

# Load ALL workloads (tpcc, tpch, ycsb) on the Base database (Port 5432)
./3_benchbase_loader.sh all 5432
```

Loading uses the port; for `5433`, start the wanted version first (the data is shared by all versions).

### 2. Run a Benchmark Test
```bash
./4_benchbase_test.sh tpcc base
./4_benchbase_test.sh tpcc harx_2026_12_01_14_30
./4_benchbase_test.sh tpcc harx_2026_12_01_14_30 --smoke   # saved in results_smoke/, not shown in the dashboard
```
*Supported workloads:* `tpcc`, `tpch`, `ycsb`. The script stops, starts and switches the version as needed.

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

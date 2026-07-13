# Performance Comparison Dashboard - PostgreSQL 18 (Base vs New)

This repository contains a complete infrastructure to compile, configure, run, and compare the performance of PostgreSQL between **PG18_BASE** (port 5432, clean baseline) and **PG18_NEW** (port 5433, custom modified versions) under classic OLTP and OLAP workloads (`tpcc`, `tpch`, `ycsb`) using **CMU Benchbase**.

The results are visualized in an interactive, side-by-side dashboard that analyzes transaction throughput and database internals (buffer cache hit ratios, `pg_stat_io` breakdowns, bgwriter activity, and query execution parameters).

---

## 📂 Project Architecture & Git Branches

The main repository contains the helper scripts and the visualization dashboard. The core PostgreSQL code resides inside the `PG18_BASE` and `PG18_NEW` folders.

Inside the `PG18_NEW` repository, we maintain three main git branches containing different stages of development:

1. **`PG18_NEW` (Clean Baseline)**:
   * Standard PostgreSQL 18 code with zero custom eviction or performance modifications. Used as a baseline for comparing optimized builds.
2. **`OPT_1` (Ghost List / Shadow Cache & Ring Buffer Optimizations)**:
   * **Ghost List (Shadow Cache)**: Tracks the `BufferTag` of the last 131,072 evicted pages in a lock-free direct-mapped array (`CXBGhostArray`). On a cache miss, if the requested page is found in the ghost list, it receives a priority boost (`usage_count = 3`), protecting frequent pages from being evicted by one-off sequential scans.
   * **Enlarged Ring Buffer**: Expands the `BAS_BULKREAD` strategy buffer from 256 KB to 32 MB to prevent medium-sized sequential table scans from flushing out hot indexes.
   * **Prefix Caching**: Bypasses strategy ring buffers for the first 16 MB (2048 blocks) of sequential scans to keep header pages in memory.
   * **CPU Optimizations**: Disables stats calculations on read hits when custom eviction is off to eliminate CAS (Compare-And-Swap) CPU contention.
3. **`TRACE_GENERATOR` (Atomic Workload Tracer)**:
   * Injects instrumentation hooks directly into `PinBufferForBlock`, `FlushBuffer`, and `FlushLocalBuffer`.
   * Log all page references and writes directly to a centralized `data/workload_trace.csv` using POSIX atomic `O_APPEND` writes. This ensures lock-free, chronological logging under high concurrency.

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

### Step 2: Compile PostgreSQL Instances
Compile both PostgreSQL versions and install them to local isolated directories (`tmp_install` inside each repository):
```bash
# Compile the BASE branch (Installs to PG18_BASE/tmp_install)
./2_compile_base.sh

# Compile the NEW branch (Installs to PG18_NEW/tmp_install)
./2_compile_new.sh
```
*Tip:* To clean old compilation artifacts before rebuilding, pass the `-c` or `--clean` flag.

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

* **Start a database**:
  ```bash
  ./start.sh <port>
  ```
  *(e.g., `./start.sh 5432` for BASE, or `./start.sh 5433` for NEW)*

* **Stop a database**:
  ```bash
  ./stop.sh <port>
  ```
  *(e.g., `./stop.sh 5432` for BASE, or `./stop.sh 5433` for NEW)*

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

### 2. Run a Benchmark Test
Run a workload benchmark by specifying the workload name and the port (both arguments are mandatory):
```bash
# Run TPC-C on the Base database (Port 5432)
./4_benchbase_test.sh tpcc 5432

# Run TPC-C on the New database (Port 5433)
./4_benchbase_test.sh tpcc 5433
```
*Supported workloads:* `tpcc`, `tpch`, `ycsb`.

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
* **Side-by-Side Comparison Panels**: Select runs chronologically by Workload, Database Port, and Timestamp.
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

## 📝 Running Workload Tracing (`TRACE_GENERATOR`)

To generate a CSV workload trace for cache simulators:

1. Switch to the tracing branch inside the `PG18_NEW` repository:
   ```bash
   cd PG18_NEW
   git checkout TRACE_GENERATOR
   ```
2. Compile the tracer:
   ```bash
   cd ..
   ./2_compile_new.sh
   ```
3. Restart the database instance:
   ```bash
   ./stop.sh 5433 && ./start.sh 5433
   ```
4. Run your benchmark (e.g. `./4_benchbase_test.sh tpcc 5433`). 
5. The trace file will be written to `PG18_NEW/tmp_install/data/workload_trace.csv`.

### CSV Trace Column Definition:
The generated CSV trace maps the following 10 columns:
1. **Timestamp**: High-resolution microsecond timestamp since epoch.
2. **PID**: OS backend process ID.
3. **dbOid**: OID of the database.
4. **spcOid**: OID of the tablespace.
5. **relNumber**: File node ID of the relation (table or index).
6. **forkNum**: Fork number (0 for MAIN, 1 for FSM, 2 for VM, etc.).
7. **blockNum**: 0-indexed page/block number.
8. **op_type**: Operation type (`HIT` for buffer hits, `READ` for disk reads, `WRITE` for dirty page flushes).
9. **storage_str**: Storage pool type (`SHARED` for shared buffer pool, `TEMP` for local session buffers).
10. **strategy_str**: Buffer access strategy (`NORMAL`, `BULKREAD`, `BULKWRITE`, `VACUUM`).

To return to the baseline clean version, switch the branch back and recompile:
```bash
cd PG18_NEW
git checkout PG18_NEW
cd ..
./2_compile_new.sh
./stop.sh 5433 && ./start.sh 5433
```

---

## 💾 Large Files & Git LFS Configuration

Since generated trace archives can exceed GitHub's 100 MB file limit, **Git LFS (Large File Storage)** is configured in this repository.

* All `.zip` files under the `visualization` folder are automatically tracked by LFS.
* **Tracking configuration**: Stored in the [.gitattributes](file:///.gitattributes) file.
* Make sure you have Git LFS initialized in your local Git environment before pushing/pulling:
  ```bash
  git lfs install
  ```

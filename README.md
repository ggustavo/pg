# Performance Comparison Dashboard - PostgreSQL 18 (Base vs New)

This repository contains a complete infrastructure to compile, configure, run, and compare the performance of PostgreSQL between the **PG18_BASE** (port 5432) and **PG18_NEW** (port 5433) branches under classic OLTP and OLAP workloads (`tpcc`, `tpch`, `ycsb`) using **CMU Benchbase**.

The results are visualized in an interactive, side-by-side dashboard that analyzes transaction throughput and buffer cache/management behavior (cache hit ratio, bgwriter, allocations, etc.).

---

## 📋 Prerequisites

Ensure you have the following installed depending on your operating system:

### On macOS:
1. **C/C++ Compilation Tools**: `xcode-select --install`
2. **Java JDK 25** (or higher) and **Apache Maven**: Required to run and compile Benchbase.
3. **Git** and **Python 3**.

### On Linux (e.g., Ubuntu/Debian):
1. **PostgreSQL Compilation Dependencies**:
   ```bash
   sudo apt update
   sudo apt install build-essential libreadline-dev zlib1g-dev bison flex git python3
   ```
2. **Java JDK** and **Apache Maven**:
   ```bash
   sudo apt install openjdk-17-jdk maven
   ```
   *(Note: Benchbase requires Java JDK 17 or later to build and run).*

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
To build CMU Benchbase using JDK 25:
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

Dedicated shell scripts start and stop each instance, initializing the data cluster and setting the password for the superuser (`postgres` / `postgres`) automatically:

* **PostgreSQL Base (Port 5432)**:
  * Start: `./start_base.sh`
  * Stop: `./stop_base.sh`
* **PostgreSQL New (Port 5433)**:
  * Start: `./start_new.sh`
  * Stop: `./stop_new.sh`

---

## 🚀 Data Loading and Running Benchmarks

### 1. Load Schemas and Data
Ensure both databases are running, then load the test datasets by specifying both the workload and the port (both arguments are mandatory):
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

## 📊 Visualizing and Analyzing Results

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

Every page refresh dynamically parses the benchmark results directly from the `benchbase-postgres/results/` directory on-the-fly, bypassing browser caches and displaying the latest runs immediately.

### Displayed Metrics:
* **Dynamic Throughput Chart**: A thick solid line shows the overall database throughput, and dashed lines show transaction-specific throughput trends over time (e.g. `NewOrder`, `Payment`, etc.).
* **Shared Buffer Cache Hit Ratio**: Overall database block cache hit ratio.
* **Table-level Metrics**: Detailed heap and index hit ratios for each table.
* **Bgwriter Stats**: Buffers allocated, buffers written by the background writer, and clean maxwritten counts.



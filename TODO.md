# TODO: Benchmarking Adjustments for Buffer Manager Comparison

This file registers ideas and methods to improve the precision of performance benchmarks, specifically preventing the OS from masking database I/O latencies.

## 🧠 OS Page Cache & Memory Limitation

### The Problem
During local runs, the operating system caches PostgreSQL data files in its free RAM (Page Cache). If the dataset fits entirely within the free RAM, reads are served from memory instead of the SSD/HD. For testing optimizations in the PostgreSQL buffer manager (`PG19_NEW`), this OS cache makes it difficult to measure the true physical I/O impact of replacement algorithms.

### Future Solutions to Implement

#### A. Flushing the OS Cache before each Run (Cold Cache)
Force the operating system to clear its file system read cache before triggering `./4_benchbase_test.sh`:
* **On macOS:**
  ```bash
  sudo purge
  ```
* **On Linux:**
  ```bash
  sudo sync && echo 3 | sudo tee /proc/sys/vm/drop_caches
  ```

#### B. Restricting Physical RAM for the PostgreSQL process

* **On Linux (using cgroups v2):**
  Create a control group with memory limits (e.g., 1 GB) and launch the PostgreSQL server within that group:
  ```bash
  sudo cgcreate -g memory:postgres_limit
  sudo cgset -r memory.max=1G postgres_limit
  sudo cgexec -g memory:postgres_limit ./start_base.sh
  ```

* **On macOS (using Virtual Machines):**
  Run both the PostgreSQL instances and the benchmark scripts inside a lightweight Linux VM (using UTM, Lima, or Docker Desktop) configured with a strict limit of 1 GB or 2 GB of RAM. This is the cleanest approach for macOS.

* **On macOS (Boot Argument restriction):**
  Temporarily limit the host macOS memory to 4 GB via nvram boot arguments:
  ```bash
  sudo nvram boot-args="maxmem=4096"
  # To revert back to default RAM:
  sudo nvram -d boot-args
  ```

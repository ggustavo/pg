# PostgreSQL 19 buffer management experiments

Infrastructure to compile, run and compare PostgreSQL 19 builds with new buffer replacement policies, under OLTP and OLAP workloads (YCSB, TPC-C, TPC-H) driven by [CMU BenchBase](https://github.com/cmu-db/benchbase).

- **PG19_BASE** (port 5432) is the untouched baseline (`REL_19_STABLE`).
- **Named versions** of new approaches are frozen builds of `PG19_NEW` and run on port 5433.
- Experiments are defined and run with **[benchlab](benchlab/README.md)**: YAML runbooks (visible step lists with variables), versioned actions, a background runner and a read-only comparison page on port 5050.

## Layout

| Path | Content |
|---|---|
| `PG19_BASE/` | Untouched PostgreSQL 19 baseline, port 5432 |
| `PG19_NEW/` | Source workshop: whatever is checked out here is what the next version is built from |
| `versions/<name>_YYYY_MM_DD_HH_MM/` | Frozen version: binaries, `version.conf` (frozen runtime parameters) and `version.json` (commit, branch, description, build time) |
| `data/` | The only database cluster, shared by base and versions; recreated from a frozen package before every round |
| `snapshots/` | Frozen data packages, one per workload (`data_<workload>_scale_factor_<x>.tar.zst` + `.sha256`, `.json`, `.load.log`) |
| `benchlab/` | Runbooks, actions, metric catalog, runner and web app (see its README). Its runtime data is in `benchlab/data/` (ignored by Git) |
| `scripts/` | Building blocks: `1_clone.sh`, `2_compile.sh`, `3_create_snapshot.sh`, `start.sh`, `stop.sh`, `status.sh`, `restore_data.sh`, `lib_targets.sh` (shared shell functions), `stats_lib.py` (the project's only statistics code, with `test_stats_lib.py`) and `notify_discord.py` |
| `config/` | `benchmark_pg.conf` (runtime parameters common to every server start) and `benchmark_pg_new.conf` (parameters frozen into the next version) |
| `benchbase/`, `benchbase-postgres/` | BenchBase sources and the built distribution used by the standard workloads |

Outside this repository: `../legacy_experiments/` holds the batteries measured before benchlab, the old measurement scripts (`_scripts/`) and the thesis author's material (`_author/`: the author's test scripts and BenchBase fork, whose build benchlab still uses for `tpch_micro` and `tpch_mixed`).

## Prerequisites (Linux)

```bash
sudo apt install build-essential libreadline-dev zlib1g-dev bison flex git python3 python3-venv python3-yaml zstd openjdk-17-jdk maven
```

## Setup

```bash
scripts/1_clone.sh                             # PostgreSQL sources and BenchBase
scripts/2_compile.sh base                      # baseline -> PG19_BASE/tmp_install
(cd benchbase && mvn clean package -DskipTests -Dfmt.skip=true) && tar -xf benchbase/target/benchbase-postgres.tgz -C .
scripts/3_create_snapshot.sh all               # frozen data packages, once
cd benchlab && python3 -m venv venv && venv/bin/pip install -r web/requirements.txt
```

## Building a version

```bash
scripts/2_compile.sh harx --description "CLOCK with scan-resistant admission, first try"
# -> versions/harx_2026_12_01_14_30 (UTC build time), with commit, branch and description
```

Every version is a full clean build of what is checked out in `PG19_NEW`. Parameters in `config/benchmark_pg_new.conf` are frozen into the version. Runtime parameters can also be set per runbook arm in benchlab, where they are recorded with each round. Uncommitted source changes are allowed but flagged (`dirty`) and saved with the version. `scripts/2_compile.sh base --clean` rebuilds the baseline; do it only when asked, as it changes the reference binaries.

## Running and comparing

```bash
cd benchlab
./bl runbooks
./bl run paired_ycsb_b --owner me
./bl status
./bl results && ./bl compare <condition> <condition>
web/run.sh start          # http://<host>:5050, login from benchlab/.env
```

See [benchlab/README.md](benchlab/README.md) for runbooks, actions, failure handling and how rounds are grouped.

## Frozen data packages

All targets start every round from the same bytes, so approaches must keep the on-disk format (do not change `CATALOG_VERSION_NO`).

For each workload, `scripts/3_create_snapshot.sh <workload>` does this once with the baseline binaries:

1. Create an empty cluster.
2. Load the data with BenchBase.
3. Run `VACUUM (FREEZE, ANALYZE)` on every database, then `CHECKPOINT`.
4. Shut down cleanly.
5. Archive the whole data directory with `tar` + `zstd`.
6. Write the SHA-256 checksum and make the files read-only.

The scale factor comes from the workload's BenchBase XML and is part of the package name. An existing package is never overwritten. A new package means a new reference: older results are no longer comparable.

## Machine rules

- PostgreSQL is pinned to CPUs 0,1. BenchBase, the benchlab runner and the web app run on CPUs 2,3.
- One build, package or measurement at a time, under the lock `/tmp/pg_benchbase_openbot.lock`. `scripts/start.sh` and `scripts/stop.sh` refuse to act while the lock is held.
- Only one server runs at a time, because there is one data directory.

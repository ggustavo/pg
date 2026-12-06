# benchlab

benchlab runs PostgreSQL + BenchBase experiments from **runbooks**, records every step, and compares results in a read-only web page (port 5050).

It replaces long hand-written command sequences with short, reusable definitions:

- **Actions** are versioned steps, such as "restore the data package" or "run BenchBase".
- **Runbooks** are YAML files with a list of steps (shell commands and ready-made actions) and variables.
- **Executions** are frozen copies of a runbook with numbered steps, logs and results. Running a runbook again creates a new execution, so history is never overwritten.

Everything an agent needs is the `bl` command:

```bash
cd pg/benchlab
./bl runbooks                       # what exists
./bl check paired_ycsb_b            # show every step as it will run, runs nothing
./bl run paired_ycsb_b --owner Bench-Ops # start in the background; prints the execution id
./bl status                         # one line per recent execution
./bl status 12                      # rounds and the steps that are not ok
./bl log 12 18 --err                # tail of a step's stderr (stdout without --err)
```

## Rules of the machine (unchanged)

- PostgreSQL runs on CPUs 0,1. BenchBase, the runner and the web app use CPUs 2,3.
- One build, data package or measurement at a time, under `/tmp/pg_benchbase_openbot.lock`. The runner waits for the lock (status `queued`), so you can start an execution while another runs.
- One data directory, `pg/data/`, recreated from the frozen package before every round. The packages in `pg/snapshots/` are never changed.
- `base` is `PG19_BASE` on port 5432. Compiled versions are in `pg/versions/` and run on port 5433.

## Runbooks

A runbook is a YAML file with a **visible list of steps**. Nothing is implicit except the final `stop_server`.

```yaml
description: Compare a version with the baseline
scratch: false
vars:                                  # replace at run time: bl run x --set seconds=60
  version: pbm_all_2026_12_02_15_08
  seconds: 300
steps:
  - run: ./my_script.sh ${version}     # any shell command, run with bash from pg/
  - repeat:
      as: target
      each: [base, "${version}", "${version}", base]
      steps:
        - restore_snapshot: ycsb_b     # opens a measured round
        - start_server: ${target}      # what the round measures
        - reset_stats
        - run: psql -c "select 1"      # points at the round's server
        - run_benchbase:
            time: ${seconds}
        - collect_stats
        - stop_server
        - check_log
        - extract_metrics              # sends the round to the comparison
finally:                               # always runs; default: [stop_server]
  - stop_server
```

**Steps**

| Form | Meaning |
|---|---|
| `run: <command>` | Shell command. Use `run: \|` for several lines. Inside a round, `psql` and other binaries are the target's and already connect to it, and `BL_*` variables are set. |
| `restore_snapshot: <workload>` | Opens a round (`./bl workloads`). The round lasts until the next one or the end of the `repeat` iteration. |
| `start_server: <target>` | `base` or a compiled version. Long form: `{target, params, label}`; `params` are PostgreSQL settings (`-c key=value`). |
| `run_benchbase:` | Optional XML overrides: `terminals`, `time`, `warmup`, `weights`, `rate`, `randomSeed`, `selectivity`, `serial`. One per round. |
| `<action>` or `<action>: {params}` | Any action of the catalog (`./bl actions`); `name@2` pins a version. |
| `repeat` | `times: N`, or `each: [...]` with `as: name` (default `item`). Items may be mappings, whose keys become variables. `${i}` is the iteration. |

Next to a step you may add `label`, `on_failure: stop|continue`, `retries` and `timeout_s`.

**Variables.** `${name}` is replaced by a value from `vars` or `repeat`. Inside `run`, unknown names are left to the shell. Quote `"${name}"` inside `[...]` or `{...}`. Only `true`/`false` are booleans, so `on`/`off` stay text.

A server target must exist when the execution is created, so compiling a version and measuring it are two executions.

`./bl check <runbook> [--set k=v]` shows every step exactly as it will run, without running anything. Shared runbooks live in `runbooks/`; `bl run /path/file.yaml` also works.

## Actions

`./bl actions` lists them. The definitions are in `catalog/actions.json` and the scripts in `actions/`.

| Action | Scope | What it does |
|---|---|---|
| `restore_snapshot` | round, safe point | Stops any server, deletes `data/`, checks the SHA-256 and extracts the workload's package. |
| `start_server` | round | Starts the target with the common conf, the version's frozen params and the arm params. Records every setting (`settings.tsv`) and the identity (`start.json`). Fails if an arm param did not reach the server. |
| `reset_stats` | round | `pg_stat_reset()` plus shared resets (bgwriter, io, checkpointer, wal), and `pg_stat_statements` when it is loaded. |
| `run_benchbase` | round | Writes `workload.xml`, samples `vmstat` every 5 s, records postgres CPU before and after, runs BenchBase. |
| `collect_stats` | round | `pg_stat_io`, checkpointer, wal, bgwriter, database, statio tables and indexes, PBM counters, `pg_stat_statements`. |
| `stop_server` | any | Fast shutdown. Inside a round it keeps `server.log`. |
| `check_log` | round | Fails on `PANIC`, `TRAP` or a process killed by a signal. Writes `log_errors.txt`. |
| `extract_metrics` | round | Computes the metrics and the condition key and stores them for comparison. |
| `explain_queries` | round | EXPLAINs a folder of `.sql` files. With `compare_to`, fails when the plans change. |
| `compile_version` | any | `scripts/2_compile.sh <name> --description ...` under the same lock. |
| `shell` | any | Any command. Inside a round the `BL_*` variables are set. |

**Versioning rule.** A published action version is never edited. A change in behavior gets a new number (and usually a new script), so old executions keep meaning what they meant. Each step also records the SHA-256 of its script; if a script changes under an existing execution, the step notes it.

**Action contract.** Scripts run with `bash` from `pg/` and get these variables:

- **Always:** `BL_PG_DIR`, `BL_BENCHLAB_DIR`, `BL_EXEC_ID`, `BL_EXEC_DIR`, `BL_STEP_SEQ`, `BENCH_LOCK_HELD=1` (the lock is already held).
- **Inside a round:** `BL_ROUND_ID`, `BL_ROUND_SEQ`, `BL_ROUND_DIR`, `BL_TARGET`, `BL_ARM`, `BL_ARM_LABEL`, `BL_PG_PARAMS` (JSON), `BL_PG_OPTS`, `BL_WORKLOAD`, `BL_BENCHMARK`, `BL_DB`, `BL_SNAPSHOT`, `BL_XML_SRC`, `BL_BENCHBASE_DIR`, `BL_BB_OVERRIDES` (JSON).
- **Action params:** `BL_P_<NAME>`.

Exit code 0 means ok.

## When something fails

The execution stops at the failed step (unless `on_failure` is `continue`). Teardown then runs, and the message says where to look:

```bash
./bl status 12                 # which step failed
./bl log 12 18 --err           # why
./bl resume 12                 # after fixing: run again from the failed step
./bl resume 12 --from 10       # or from any step
./bl reset 12                  # throw everything away and run from step 1 (same frozen runbook)
./bl reset 12 --reload         # same, after editing the runbook file
./bl cancel 12                 # stop a running execution (teardown still runs)
./bl delete 12                 # delete an execution that went wrong: rows, logs and round folders
./bl purge-scratch --days 3    # delete old scratch executions
```

- **Resume rule.** A round's database state cannot be resumed halfway. Resuming at a step inside a round restarts that round from its safe point (`restore_snapshot`), and the round's folder and metrics are cleared first.
- **Delete rule.** Failed, cancelled and scratch executions may be deleted by the agent responsible for them. A finished official execution is deleted only on the user's request (`--force`).
- **Invalid rounds.** `./bl invalidate 12 --round 3 --reason "noisy neighbour"` removes a round from every average without deleting it. `./bl validate 12 --round 3` undoes it.

## Results and comparison

Each round of a successful `extract_metrics` gets a **condition key**: a hash of everything that must be equal for rounds to be averaged together:

- target and commit;
- the version's frozen params and the runtime params;
- the common conf;
- the workload name and the MD5 of the effective BenchBase XML;
- the SHA-256 of the data package;
- the BenchBase jar MD5;
- the CPU split.

Rounds with the same key are grouped automatically, even across executions.

```bash
./bl results                     # conditions of official executions: key, n, label
./bl results --scratch           # plus scratch executions (key@execution)
./bl compare 70de7b287ea1 4c2e91d0aa13 --metrics 'bb.throughput,hit_pct,req\.'
```

- **Column forms:** `<key>` (all official valid rounds), `<key>@<execution>` (one execution) or `r<round id>`.
- **Values:** mean ± half-width of the 95% confidence interval (t distribution, `pg/scripts/stats_lib.py`), and Δ against the first column (or `--ref`), in % or in percentage points for ratios.
- **Settings:** recorded per round. The listed ones and every setting that differs between columns are shown without averaging. "varies" means rounds inside one column disagree, which should not happen.

The web page `/compare` shows the same table with a fixed first column. Click a metric or setting name for its explanation. Metric documentation is in `catalog/metrics.json` and setting documentation in `catalog/settings.json`.

## Files

```
pg/benchlab/                 (Git)
  bl                         command line
  benchlab/                  Python package: store (SQLite), runbook, runner, ingest, compare, cli
  actions/*.sh               action scripts
  catalog/                   actions.json, workloads.json, metrics.json, settings.json
  runbooks/*.yaml            shared runbooks
  web/                       Flask app (read-only), templates, static, run.sh
  data/                      runtime data, ignored by Git (BENCHLAB_HOME overrides it)
    state.sqlite             executions, rounds, steps, metrics, settings
    web_5050.log, .pid       web app log and process id
    runs/<id>_<runbook>/     runbook.yaml, spec.json, runner.log, logs/<step>.out|.err,
                             rounds/<seq>_<workload>_<arm>/  (BenchBase output, pg stats, server.log,
                                                              settings.tsv, start.json, metrics.json)
```

## Web app

```bash
web/run.sh start|stop|restart|status     # port 5050, CPUs 2,3, nice 10
```

The login uses `AUTH_EMAIL`, `AUTH_PASSWORD` and `SECRET_KEY` from `benchlab/.env` (not in Git). The app does not start without them. The pages are read-only: overview, executions, step logs, runbooks, comparison, versions and catalog. Refresh the page to update.

First setup: `python3 -m venv venv && venv/bin/pip install -r web/requirements.txt`.

# benchlab

Run PostgreSQL + BenchBase experiments from **runbooks**, record every command and compare saved results in a read-only web page (port 5050).

- A **runbook** is a YAML file: a name, a description and a list of actions. Each action is a command.
- The **scripts** in `scripts/` do the common work (restore, start, benchmark, save, stop...).
- Running a runbook creates an **execution** with its own logs and results. History is never overwritten.

```bash
cd pg/benchlab
./bl runbooks                  # what exists
./bl check compare_ycsb_b      # validate and list the actions, runs nothing
./bl run compare_ycsb_b --owner Bench-Ops   # start in the background
./bl status                    # one line per recent execution
./bl status 12                 # every action and the saved results
./bl log 12 3 --err            # tail of action 3 (stdout without --err)
```

## Runbooks

```yaml
name: test_ycsb_b
description: |
  What is being tested and why.
scratch: true              # optional: temporary, kept out of the official results

actions:
  - command: bash
    params: scripts/restore.sh ycsb_b
  - command: bash
    params: scripts/start.sh base
  - command: bash
    params: scripts/benchmark.sh ycsb_b --time 300
  - command: bash
    params: scripts/save.sh
  - command: bash
    params: scripts/stop.sh
```

- Actions run in the order written, with bash. They start in `pg/benchlab`, and `cd` applies to the following actions.
- `command` is required; `params` is the rest of the line.
- Optional per action: `on_failure: continue` and `timeout` (seconds, default 4 h).
- There are no variables or loops: to measure again or compare another server, copy the block.
- Runbooks live in `runbooks/`; `bl run /path/file.yaml` also works.

## Scripts

`./bl scripts` prints the usage of each one. They also work by hand.

| Script | What it does |
|---|---|
| `restore.sh <workload>` | Deletes `data/` and recreates it from the workload's frozen package (`./bl workloads`). |
| `start.sh <target> [-c key=value]` | Starts `base` or a version. A name without the date means its newest build. Records every setting. |
| `benchmark.sh <workload> [--time N ...]` | Runs BenchBase and collects PostgreSQL statistics. Needs a fresh restore. |
| `save.sh [label]` | Checks the server log and saves the last benchmark into the comparison. Only inside a runbook. |
| `stop.sh` | Stops the server. |
| `status.sh`, `sql.sh "<query>"` | Which server and data are there; psql on the running server. |
| `explain.sh <folder> [reference]` | EXPLAINs `.sql` files and checks that the plans did not change. |
| `new_algorithm.sh <name> [from]` | Creates `pg/algorithms/<name>` on branch `exp/<name>`, from the baseline or from another algorithm. |
| `compile.sh <algorithm> --description "..."` | Builds `pg/algorithms/<algorithm>` as a frozen version. No branch switching. |
| `create_snapshot.sh <workload>`, `clone.sh` | One-time setup: data packages and sources. |

`config/benchmark_pg.conf` holds the parameters of every server start; `config/algorithms/<name>.conf` is frozen into each version compiled from that algorithm.

## Rules of the machine (unchanged)

- PostgreSQL runs on CPUs 0,1. BenchBase, the runner and the web app use CPUs 2,3.
- One build, data package or measurement at a time, under `/tmp/pg_benchbase_openbot.lock`. The runner waits for the lock (status `queued`), so you can start an execution while another runs.
- One data directory, `pg/data/`, recreated from the frozen package before every round. The packages in `pg/snapshots/` are never changed.
- `base` is `PG19_BASE` on port 5432. Compiled versions are in `pg/versions/` and run on port 5433.

## When something fails

The execution stops at the failed action and any server left running is stopped.

```bash
./bl status 12                 # which action failed
./bl log 12 8 --err            # why
./bl resume 12                 # after fixing: run again
./bl resume 12 --from 6        # or from any action
./bl reset 12 [--reload]       # throw everything away and run from the start (--reload re-reads the file)
./bl cancel 12                 # stop a running execution
./bl delete 12                 # delete an execution: logs and results
./bl purge-scratch --days 3    # delete old scratch executions
```

- **Resume rule.** The database changes during a measurement, so resuming restarts from the last `restore.sh` at or before that action. Results saved from there on are removed and measured again.
- **Delete rule.** Failed, cancelled and scratch executions may be deleted by the agent responsible. A finished official execution is deleted only on the user's request (`--force`).
- **Invalid results.** `./bl invalidate 12 --result 2 --reason "noisy neighbour"` removes a result from every average without deleting it. `./bl validate` undoes it.

## Results and comparison

Each result saved by `save.sh` gets a **condition key**: a hash of everything that must be equal for rounds to be averaged together:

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

- **Column forms:** `<key>` (all official valid rounds), `<key>@<execution>` (one execution) or `r<result id>`.
- **Values:** mean ± half-width of the 95% confidence interval (t distribution, `benchlab/stats_lib.py`), and Δ against the first column (or `--ref`), in % or in percentage points for ratios.
- **Settings:** recorded per round. The listed ones and every setting that differs between columns are shown without averaging. "varies" means rounds inside one column disagree, which should not happen.

The web page `/compare` shows the same table with a fixed first column. Click a metric or setting name for its explanation. Metric documentation is in `catalog/metrics.json` and setting documentation in `catalog/settings.json`. The EN/PT switch at the top of the web pages changes only these descriptions (and the workload descriptions); the Portuguese texts are in `catalog/pt.json`, so add them there when you add an entry (a missing one is shown in English).

## Files

```
pg/benchlab/
  runbooks/*.yaml        runbooks
  scripts/               the scripts used by actions
  config/                PostgreSQL parameters (common, and one file per algorithm)
  catalog/               workloads.json, metrics.json, settings.json
  benchlab/, bl          command line, runner and statistics (stats_lib.py)
  web/                   read-only web app
  tests/                 python3 -I tests/test_stats_lib.py
  data/                  runtime data, ignored by Git: state.sqlite, runs/<id>_<runbook>/{logs,results}
```

## Web app

```bash
web/run.sh start|stop|restart|status     # port 5050, CPUs 2,3, nice 10
```

The login uses `AUTH_EMAIL`, `AUTH_PASSWORD` and `SECRET_KEY` from `benchlab/.env` (not in Git). The app does not start without them. The pages are read-only: overview, executions, action logs, runbooks, comparison, versions and catalog (scripts, workloads, metrics). Refresh the page to update.

First setup: `python3 -m venv venv && venv/bin/pip install -r web/requirements.txt`.

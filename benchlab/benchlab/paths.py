"""Fixed locations. Code lives in pg/benchlab (Git); state and results live in pg/benchlab/data (ignored by Git)."""
import os

BENCHLAB_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PG_DIR = os.path.dirname(BENCHLAB_DIR)

# Runtime data (SQLite state, execution folders, web log). Ignored by Git.
DATA_ROOT = os.environ.get("BENCHLAB_HOME", os.path.join(BENCHLAB_DIR, "data"))
DB_PATH = os.path.join(DATA_ROOT, "state.sqlite")
RUNS_DIR = os.path.join(DATA_ROOT, "runs")

CATALOG_DIR = os.path.join(BENCHLAB_DIR, "catalog")
ACTIONS_DIR = os.path.join(BENCHLAB_DIR, "actions")
RUNBOOKS_DIR = os.path.join(BENCHLAB_DIR, "runbooks")
BL_SCRIPT = os.path.join(BENCHLAB_DIR, "bl")

SCRIPTS_DIR = os.path.join(PG_DIR, "scripts")
VERSIONS_DIR = os.path.join(PG_DIR, "versions")
SNAPSHOT_DIR = os.path.join(PG_DIR, "snapshots")
COMMON_CONF = os.path.join(PG_DIR, "config", "benchmark_pg.conf")

# Same lock as the shell scripts: one build, package or measurement at a time.
LOCK_FILE = "/tmp/pg_benchbase_openbot.lock"
# The runner and the web app stay off the PostgreSQL cores (0,1).
SIDE_CPUS = "2,3"

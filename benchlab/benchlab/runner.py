"""Runs one execution in a detached process: takes the shared flock, runs the actions in order and records
everything in SQLite and log files. "cd" in an action applies to the following ones."""
import fcntl
import glob
import json
import os
import shutil
import signal
import subprocess
import sys
import time

from . import paths, store

ACTIVE = ("queued", "running")
# Each action runs in its own bash that starts where the previous one ended
WRAPPER = 'cd "$(cat "$BL_CWD_FILE")" || exit 1\ntrap \'pwd > "$BL_CWD_FILE"\' EXIT\n'


def pid_alive(pid):
    if not pid:
        return False
    try:
        os.kill(pid, 0)
        with open(f"/proc/{pid}/cmdline", "rb") as f:
            return b"_runner" in f.read()
    except OSError:
        return False


def is_active(ex):
    return ex["status"] in ACTIVE and pid_alive(ex["pid"])


def spawn(eid):
    """Start the runner for execution eid, detached from this session (survives agent restarts)."""
    con = store.connect()
    ex = store.one(con, "SELECT * FROM executions WHERE id=?", eid)
    os.makedirs(ex["dir"], exist_ok=True)
    log = open(os.path.join(ex["dir"], "runner.log"), "a")
    # No nice: BenchBase is a child of the runner and must keep normal priority.
    cmd = ["taskset", "-c", paths.SIDE_CPUS, sys.executable, paths.BL_SCRIPT, "_runner", str(eid)]
    con.execute("UPDATE executions SET status='queued', message=NULL WHERE id=?", (eid,))
    subprocess.Popen(cmd, stdin=subprocess.DEVNULL, stdout=log, stderr=subprocess.STDOUT,
                     start_new_session=True, cwd=paths.BENCHLAB_DIR, close_fds=True)


def _log(msg):
    print(f"{store.now()} {msg}", flush=True)


def _cancelled(con, eid):
    return bool(store.one(con, "SELECT cancel FROM executions WHERE id=?", eid)["cancel"])


def _kill_group(pid):
    for sig, wait in ((signal.SIGTERM, 15), (signal.SIGKILL, 5)):
        try:
            os.killpg(pid, sig)
        except OSError:
            return
        for _ in range(wait * 10):
            try:
                os.killpg(pid, 0)
            except OSError:
                return
            time.sleep(0.1)


def run_step(con, eid, st, base_env):
    env = dict(base_env, BL_STEP_SEQ=str(st["seq"]))
    with open(env["BL_CWD_FILE"], encoding="utf-8") as f:
        cwd = f.read().strip()
    con.execute("UPDATE steps SET status='running', cwd=?, started_at=?, ended_at=NULL, exit_code=NULL WHERE id=?",
                (cwd, store.now(), st["id"]))
    _log(f"action {st['seq']}: {st['command']}")
    with open(st["log_out"], "w") as fo, open(st["log_err"], "w") as fe:
        p = subprocess.Popen(["bash", "-c", WRAPPER + st["command"]], env=env, stdout=fo, stderr=fe,
                             stdin=subprocess.DEVNULL, start_new_session=True, cwd=paths.BENCHLAB_DIR)
        deadline = time.time() + st["timeout_s"]
        while True:
            try:
                rc = p.wait(timeout=1)
                break
            except subprocess.TimeoutExpired:
                pass
            reason = "cancelled" if _cancelled(con, eid) else (
                f"timeout after {st['timeout_s']} s" if time.time() > deadline else None)
            if reason:
                fe.write(f"benchlab: {reason}\n")
                fe.flush()
                _kill_group(p.pid)
                p.wait()
                rc = 130 if reason == "cancelled" else 124
                break
    con.execute("UPDATE steps SET status=?, exit_code=?, ended_at=? WHERE id=?",
                ("ok" if rc == 0 else "failed", rc, store.now(), st["id"]))
    return rc == 0


def run(eid):
    con = store.connect()
    ex = store.one(con, "SELECT * FROM executions WHERE id=?", eid)
    if ex is None:
        sys.exit(f"execution {eid} not found")
    if ex["pid"] and ex["pid"] != os.getpid() and is_active(ex):
        sys.exit(f"execution {eid} already has a live runner (pid {ex['pid']})")
    con.execute("UPDATE executions SET status='queued', pid=?, message=NULL WHERE id=?", (os.getpid(), eid))
    _log(f"execution {eid} waiting for {paths.LOCK_FILE}")

    lock = open(paths.LOCK_FILE, "w")
    while True:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            break
        except OSError:
            if _cancelled(con, eid):
                con.execute("UPDATE executions SET status='cancelled', ended_at=?, pid=NULL WHERE id=?",
                            (store.now(), eid))
                return
            time.sleep(5)

    con.execute("UPDATE executions SET status='running', started_at=coalesce(started_at, ?) WHERE id=?",
                (store.now(), eid))
    cwd_file = os.path.join(ex["dir"], "cwd")
    first = store.one(con, "SELECT cwd FROM steps WHERE execution_id=? AND status='pending' ORDER BY seq LIMIT 1", eid)
    with open(cwd_file, "w", encoding="utf-8") as f:
        f.write((first["cwd"] if first and first["cwd"] else paths.BENCHLAB_DIR) + "\n")
    base_env = dict(os.environ, BL_EXEC_ID=str(eid), BL_EXEC_DIR=ex["dir"], BL_CWD_FILE=cwd_file,
                    # The scripts skip their own flock when the caller already holds it
                    BENCH_LOCK_HELD="1", PYTHONDONTWRITEBYTECODE="1")

    failed = None
    for st in store.rows(con, "SELECT * FROM steps WHERE execution_id=? ORDER BY seq", eid):
        if st["status"] not in ("pending", "running"):  # failed actions stay failed until resume/reset
            continue
        if failed or _cancelled(con, eid):
            break
        if not run_step(con, eid, st, base_env) and st["on_failure"] == "stop":
            failed = st

    cancelled = _cancelled(con, eid)
    if failed or cancelled:
        _log("stopping any server left running")
        subprocess.run(["bash", os.path.join(paths.SCRIPTS_DIR, "stop.sh")], env=base_env, check=False)
    if cancelled:
        status, msg = "cancelled", "cancelled by request"
    elif failed:
        status = "failed"
        msg = f"action {failed['seq']} failed; see: bl log {eid} {failed['seq']} --err"
    else:
        n = store.one(con, "SELECT count(*) AS c FROM steps WHERE execution_id=? AND status='failed'", eid)["c"]
        status, msg = "ok", (f"{n} action(s) failed with on_failure=continue" if n else None)
    con.execute("UPDATE executions SET status=?, message=?, cancel=0, ended_at=?, pid=NULL WHERE id=?",
                (status, msg, store.now(), eid))
    _log(f"execution {eid} finished: {status} {msg or ''}")
    fcntl.flock(lock, fcntl.LOCK_UN)
    lock.close()


def _remove_tree(path):
    real = os.path.realpath(path)
    if not real.startswith(os.path.realpath(paths.RUNS_DIR) + os.sep):
        raise RuntimeError(f"refusing to delete {path}: outside {paths.RUNS_DIR}")
    if os.path.isdir(real):
        shutil.rmtree(real)


def reset_from(con, eid, from_seq):
    """Make actions >= start pending and drop what they saved. start is moved back to the last
    data restore at or before from_seq. Returns start."""
    ex = store.one(con, "SELECT * FROM executions WHERE id=?", eid)
    if store.one(con, "SELECT id FROM steps WHERE execution_id=? AND seq=?", eid, from_seq) is None:
        raise ValueError(f"execution {eid} has no action {from_seq}")
    safe = store.one(con, "SELECT max(seq) AS s FROM steps WHERE execution_id=? AND safe_point=1 AND seq<=?",
                     eid, from_seq)["s"]
    start = safe or from_seq
    for s in store.rows(con, "SELECT * FROM steps WHERE execution_id=? AND seq>=?", eid, start):
        for p in (s["log_out"], s["log_err"]):
            if os.path.exists(p):
                os.remove(p)
        for d in glob.glob(os.path.join(glob.escape(ex["dir"]), "results", f"{s['seq']:03d}_*")):
            _remove_tree(d)
    con.execute("BEGIN IMMEDIATE")
    try:
        con.execute("DELETE FROM rounds WHERE id IN (SELECT round_id FROM steps WHERE execution_id=? AND seq>=?)",
                    (eid, start))
        con.execute("UPDATE steps SET status='pending', exit_code=NULL, started_at=NULL, ended_at=NULL"
                    " WHERE execution_id=? AND seq>=?", (eid, start))
        con.execute("UPDATE executions SET status='created', cancel=0, message=NULL, ended_at=NULL WHERE id=?", (eid,))
        con.execute("COMMIT")
    except Exception:
        con.execute("ROLLBACK")
        raise
    return start


def wipe(con, eid, spec):
    """Delete everything an execution produced and rebuild its steps from spec."""
    from . import runbook
    ex = store.one(con, "SELECT * FROM executions WHERE id=?", eid)
    for sub in ("results", "logs"):
        _remove_tree(os.path.join(ex["dir"], sub))
    for f in ("runner.log", "cwd"):
        p = os.path.join(ex["dir"], f)
        if os.path.exists(p):
            os.remove(p)
    con.execute("BEGIN IMMEDIATE")
    try:
        con.execute("DELETE FROM steps WHERE execution_id=?", (eid,))
        con.execute("DELETE FROM rounds WHERE execution_id=?", (eid,))
        con.execute("UPDATE executions SET spec=?, status='created', cancel=0, message=NULL, started_at=NULL,"
                    " ended_at=NULL, pid=NULL WHERE id=?", (json.dumps(spec), eid))
        runbook.populate(con, eid, ex["dir"], spec)
        con.execute("COMMIT")
    except Exception:
        con.execute("ROLLBACK")
        raise
    runbook.finish_dir(ex["dir"], spec)


def delete(con, eid):
    ex = store.one(con, "SELECT * FROM executions WHERE id=?", eid)
    if ex["dir"]:
        _remove_tree(ex["dir"])
    con.execute("DELETE FROM executions WHERE id=?", (eid,))

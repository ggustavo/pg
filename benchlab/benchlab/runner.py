"""Runs one execution in a detached process: takes the shared flock, runs pending steps in order,
always runs the teardown steps, and records everything in SQLite and in log files."""
import fcntl
import json
import os
import shutil
import signal
import subprocess
import sys
import time

from . import catalog, paths, store

ACTIVE = ("queued", "running")


def pid_alive(pid):
    if not pid:
        return False
    try:
        os.kill(pid, 0)
    except OSError:
        return False
    try:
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
                     start_new_session=True, cwd=paths.PG_DIR, close_fds=True)


def _log(msg):
    print(f"{store.now()} {msg}", flush=True)


def _round_env(con, round_id, spec):
    r = store.one(con, "SELECT * FROM rounds WHERE id=?", round_id)
    info = spec["rounds"][r["seq"] - 1]
    w = info["workload"]
    params = json.loads(r["params"])
    return {
        "BL_ROUND_ID": str(r["id"]), "BL_ROUND_SEQ": str(r["seq"]), "BL_ROUND_DIR": r["dir"],
        "BL_TARGET": r["target"], "BL_ARM": r["arm"], "BL_ARM_LABEL": r["arm_label"],
        "BL_PG_PARAMS": json.dumps(params, sort_keys=True),
        "BL_PG_OPTS": " ".join(f"-c {k}={v}" for k, v in sorted(params.items())),
        "BL_WORKLOAD": w["name"], "BL_BENCHMARK": w["benchmark"], "BL_DB": w["database"],
        "BL_SNAPSHOT": w["snapshot"], "BL_XML_SRC": w["config_path"], "BL_BENCHBASE_DIR": w["benchbase_path"],
        "BL_BB_OVERRIDES": json.dumps(info["overrides"], sort_keys=True),
    }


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


def _set_round(con, round_id, **kw):
    sets = ", ".join(f"{k}=?" for k in kw)
    con.execute(f"UPDATE rounds SET {sets} WHERE id=?", (*kw.values(), round_id))


def run_step(con, eid, st, base_env, spec):
    env = dict(base_env)
    env["BL_STEP_SEQ"] = str(st["seq"])
    if st["round_id"]:
        env.update(_round_env(con, st["round_id"], spec))
        r = store.one(con, "SELECT * FROM rounds WHERE id=?", st["round_id"])
        os.makedirs(r["dir"], exist_ok=True)
        if r["status"] != "running":
            _set_round(con, r["id"], status="running", started_at=r["started_at"] or store.now())
    for k, v in json.loads(st["params"]).items():
        env["BL_P_" + k.upper()] = v

    note = st["note"]
    if os.path.isfile(st["script"]):
        sha = catalog.file_sha(st["script"])
        if sha != st["script_sha"]:
            note = f"script changed since the execution was created (sha {st['script_sha'][:8]} -> {sha[:8]})"
            con.execute("UPDATE steps SET script_sha=? WHERE id=?", (sha, st["id"]))

    attempts = st["attempts"]
    rc = None
    for _ in range(st["retries"] + 1):
        attempts += 1
        con.execute("UPDATE steps SET status='running', attempts=?, started_at=?, ended_at=NULL, exit_code=NULL,"
                    " note=? WHERE id=?", (attempts, store.now(), note, st["id"]))
        _log(f"step {st['seq']} {st['name']} attempt {attempts}")
        with open(st["log_out"], "a") as fo, open(st["log_err"], "a") as fe:
            fo.write(f"=== {store.now()} attempt {attempts}: {st['action']}@{st['action_version']} ===\n")
            fo.flush()
            p = subprocess.Popen(["bash", st["script"]], env=env, stdout=fo, stderr=fe, stdin=subprocess.DEVNULL,
                                 start_new_session=True, cwd=paths.PG_DIR)
            con.execute("UPDATE steps SET pid=? WHERE id=?", (p.pid, st["id"]))
            deadline = time.time() + st["timeout_s"]
            while True:
                try:
                    rc = p.wait(timeout=2)
                    break
                except subprocess.TimeoutExpired:
                    pass
                if _cancelled(con, eid):
                    fe.write("benchlab: cancelled\n")
                    _kill_group(p.pid)
                    rc = p.wait()
                    rc = 130
                    break
                if time.time() > deadline:
                    fe.write(f"benchlab: timeout after {st['timeout_s']} s\n")
                    _kill_group(p.pid)
                    p.wait()
                    rc = 124
                    break
        ok = rc == 0
        con.execute("UPDATE steps SET status=?, exit_code=?, ended_at=?, pid=NULL WHERE id=?",
                    ("ok" if ok else "failed", rc, store.now(), st["id"]))
        if ok or _cancelled(con, eid):
            break

    if st["round_id"]:
        # A step with on_failure=continue does not fail its round
        if not ok and st["on_failure"] == "stop":
            _set_round(con, st["round_id"], status="failed", ended_at=store.now())
        else:
            last = store.one(con, "SELECT max(seq) AS m FROM steps WHERE round_id=?", st["round_id"])["m"]
            if st["seq"] == last:
                bad = store.one(con, "SELECT count(*) AS c FROM steps WHERE round_id=? AND status!='ok'"
                                     " AND on_failure='stop'", st["round_id"])["c"]
                _set_round(con, st["round_id"], status="ok" if bad == 0 else "failed", ended_at=store.now())
    return ok


def run(eid):
    con = store.connect()
    ex = store.one(con, "SELECT * FROM executions WHERE id=?", eid)
    if ex is None:
        sys.exit(f"execution {eid} not found")
    if ex["pid"] and ex["pid"] != os.getpid() and is_active(ex):
        sys.exit(f"execution {eid} already has a live runner (pid {ex['pid']})")
    spec = json.loads(ex["spec"])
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
                _log("cancelled while waiting for the lock")
                return
            time.sleep(5)

    con.execute("UPDATE executions SET status='running', started_at=coalesce(started_at, ?) WHERE id=?",
                (store.now(), eid))
    _log("lock taken, running")
    base_env = dict(os.environ)
    base_env.update({
        "BL_PG_DIR": paths.PG_DIR, "BL_BENCHLAB_DIR": paths.BENCHLAB_DIR, "BL_EXEC_ID": str(eid),
        "BL_EXEC_DIR": ex["dir"], "BL_SIDE_CPUS": paths.SIDE_CPUS,
        # The scripts in pg/ skip their own flock when the caller already holds it
        "BENCH_LOCK_HELD": "1", "PYTHONDONTWRITEBYTECODE": "1",
    })

    failed_step = None
    for st in store.rows(con, "SELECT * FROM steps WHERE execution_id=? AND phase!='teardown' ORDER BY seq", eid):
        if st["status"] not in ("pending", "running"):  # failed steps stay failed until resume/reset clears them
            continue
        if failed_step or _cancelled(con, eid):
            continue
        if not run_step(con, eid, st, base_env, spec) and st["on_failure"] == "stop":
            failed_step = st

    # Teardown always runs (it is reset every time the execution runs)
    con.execute("UPDATE steps SET status='pending', exit_code=NULL WHERE execution_id=? AND phase='teardown'", (eid,))
    cancelled = _cancelled(con, eid)
    if cancelled:
        con.execute("UPDATE executions SET cancel=0 WHERE id=?", (eid,))  # let teardown run
    teardown_failed = False
    for st in store.rows(con, "SELECT * FROM steps WHERE execution_id=? AND phase='teardown' ORDER BY seq", eid):
        if not run_step(con, eid, st, base_env, spec):
            teardown_failed = True

    if cancelled:
        status, msg = "cancelled", "cancelled by request"
    elif failed_step:
        status = "failed"
        msg = f"step {failed_step['seq']} {failed_step['name']} failed; see: bl log {eid} {failed_step['seq']} --err"
    elif teardown_failed:
        status, msg = "failed", "teardown failed"
    else:
        n_failed = store.one(con, "SELECT count(*) AS c FROM steps WHERE execution_id=? AND status='failed'", eid)["c"]
        status, msg = "ok", (f"{n_failed} step(s) failed with on_failure=continue" if n_failed else None)
    con.execute("UPDATE executions SET status=?, message=?, ended_at=?, pid=NULL WHERE id=?",
                (status, msg, store.now(), eid))
    _log(f"execution {eid} finished: {status} {msg or ''}")
    fcntl.flock(lock, fcntl.LOCK_UN)
    lock.close()


def _remove_tree(path):
    real = os.path.realpath(path)
    root = os.path.realpath(paths.RUNS_DIR)
    if not real.startswith(root + os.sep):
        raise RuntimeError(f"refusing to delete {path}: outside {paths.RUNS_DIR}")
    if os.path.isdir(real):
        shutil.rmtree(real)


def reset_from(con, eid, from_seq):
    """Mark steps >= from_seq as pending and clear the rounds that will run again from their start.
    Returns the step where the run really restarts (moved back to the round's safe point)."""
    st = store.one(con, "SELECT * FROM steps WHERE execution_id=? AND seq=?", eid, from_seq)
    if st is None:
        raise ValueError(f"execution {eid} has no step {from_seq}")
    start = from_seq
    if st["round_id"]:
        safe = store.one(con, "SELECT max(seq) AS s FROM steps WHERE round_id=? AND safe_point=1 AND seq<=?",
                         st["round_id"], from_seq)["s"]
        first = store.one(con, "SELECT min(seq) AS s FROM steps WHERE round_id=?", st["round_id"])["s"]
        start = safe if safe is not None else first
    if st["phase"] == "teardown":
        start = from_seq
    con.execute("BEGIN IMMEDIATE")
    try:
        for s in store.rows(con, "SELECT * FROM steps WHERE execution_id=? AND seq>=?", eid, start):
            for p in (s["log_out"], s["log_err"]):
                if os.path.exists(p):
                    os.remove(p)
        con.execute("UPDATE steps SET status='pending', exit_code=NULL, attempts=0, started_at=NULL, ended_at=NULL,"
                    " pid=NULL, note=NULL WHERE execution_id=? AND seq>=?", (eid, start))
        for r in store.rows(con, "SELECT r.*, min(s.seq) AS first FROM rounds r JOIN steps s ON s.round_id=r.id"
                                 " WHERE r.execution_id=? GROUP BY r.id", eid):
            if r["first"] >= start:
                _remove_tree(r["dir"]) if os.path.isdir(r["dir"]) else None
                con.execute("DELETE FROM round_metrics WHERE round_id=?", (r["id"],))
                con.execute("DELETE FROM round_settings WHERE round_id=?", (r["id"],))
                con.execute("UPDATE rounds SET status='pending', condition_key=NULL, condition=NULL, invalid=0,"
                            " invalid_reason=NULL, started_at=NULL, ended_at=NULL WHERE id=?", (r["id"],))
            elif store.one(con, "SELECT count(*) AS c FROM steps WHERE round_id=? AND seq>=?", r["id"], start)["c"]:
                con.execute("UPDATE rounds SET status='pending' WHERE id=?", (r["id"],))
        con.execute("UPDATE executions SET status='created', cancel=0, message=NULL, ended_at=NULL WHERE id=?", (eid,))
        con.execute("COMMIT")
    except Exception:
        con.execute("ROLLBACK")
        raise
    return start


def wipe(con, eid, spec):
    """Delete everything an execution produced and rebuild its rounds and steps from spec."""
    from . import runbook
    ex = store.one(con, "SELECT * FROM executions WHERE id=?", eid)
    for sub in ("rounds", "logs"):
        _remove_tree(os.path.join(ex["dir"], sub))
    for f in ("runner.log",):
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

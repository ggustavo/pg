"""bl: command line for agents. Output is short on purpose (few tokens)."""
import argparse
import datetime
import json
import os
import re
import sys

from . import catalog, compare, ingest, paths, runbook, runner, store


def _ex(con, eid):
    ex = store.one(con, "SELECT * FROM executions WHERE id=?", eid)
    if ex is None:
        sys.exit(f"execution {eid} not found")
    return ex


def _status(ex):
    s = ex["status"]
    if s in runner.ACTIVE and not runner.pid_alive(ex["pid"]):
        return s + "(stale: runner is gone, use resume)"
    return s


def _short_time(t):
    return t[5:16].replace("T", " ") if t else "—"


def _line(con, ex):
    total = store.one(con, "SELECT count(*) AS c FROM steps WHERE execution_id=?", ex["id"])["c"]
    done = store.one(con, "SELECT count(*) AS c FROM steps WHERE execution_id=? AND status='ok'", ex["id"])["c"]
    cur = store.one(con, "SELECT seq, command FROM steps WHERE execution_id=? AND status='running'", ex["id"])
    tags = " [scratch]" if ex["scratch"] else ""
    where = f" now: {cur['seq']} {' '.join(cur['command'].split())[:50]}" if cur else ""
    owner = f" owner={ex['owner']}" if ex["owner"] else ""
    msg = f" — {ex['message']}" if ex["message"] else ""
    return (f"#{ex['id']} {ex['runbook']}{tags} {_status(ex)} {done}/{total} actions{where}{owner}"
            f" {_short_time(ex['created_at'])}{msg}")


def _short(text, n=90):
    text = " ".join(text.split())
    return text if len(text) <= n else text[:n - 3] + "..."


def _expand(a):
    spec = runbook.expand(runbook.find(a.runbook), scratch=True if a.scratch else None)
    for w in runbook.warnings(spec):
        sys.exit(f"error: {w}")
    return spec


def cmd_check(a):
    spec = _expand(a)
    print(f"runbook {spec['name']} OK{' (scratch)' if spec['scratch'] else ''}: {len(spec['actions'])} actions")
    for i, x in enumerate(spec["actions"], 1):
        extra = " (on failure: continue)" if x["on_failure"] == "continue" else ""
        print(f"  {i:>3}  {x['line']}{extra}")


def cmd_run(a):
    spec = _expand(a)
    con = store.connect()
    eid = runbook.create_execution(con, spec, owner=a.owner)
    runner.spawn(eid)
    busy = store.rows(con, "SELECT id FROM executions WHERE id!=? AND status IN ('queued','running')", eid)
    queue = f"; waits for #{', #'.join(str(r['id']) for r in busy)}" if busy else ""
    print(f"started #{eid} {spec['name']}{' [scratch]' if spec['scratch'] else ''}: {len(spec['actions'])} actions{queue}")
    print(f"follow: bl status {eid}")


def cmd_status(a):
    con = store.connect()
    if a.id is None:
        for ex in store.rows(con, "SELECT * FROM executions ORDER BY id DESC LIMIT ?", 200 if a.all else 15):
            print(_line(con, ex))
        return
    ex = _ex(con, a.id)
    print(_line(con, ex))
    print(f"dir: {ex['dir']}")
    steps = store.rows(con, "SELECT * FROM steps WHERE execution_id=? ORDER BY seq", ex["id"])
    for s in steps:
        rc = f" rc={s['exit_code']}" if s["exit_code"] not in (None, 0) else ""
        print(f"  {s['seq']:>3} {s['status']:<8}{rc} {_short(s['command'])}")
    for r in store.rows(con, "SELECT * FROM rounds WHERE execution_id=? ORDER BY seq", ex["id"]):
        inv = f" INVALID: {r['invalid_reason']}" if r["invalid"] else ""
        print(f"  result {r['seq']}: {r['workload']} {r['arm_label']} cond={r['condition_key']}{inv}")
    failed = [s for s in steps if s["status"] == "failed"]
    if failed:
        print(f"see: bl log {ex['id']} {failed[-1]['seq']} --err")


def cmd_log(a):
    con = store.connect()
    s = store.one(con, "SELECT * FROM steps WHERE execution_id=? AND seq=?", a.id, a.step)
    if s is None:
        sys.exit("step not found")
    path = s["log_err"] if a.err else s["log_out"]
    print(f"# {path}")
    if not os.path.exists(path):
        print("(no log yet)")
        return
    with open(path, encoding="utf-8", errors="replace") as f:
        lines = f.readlines()
    sys.stdout.write("".join(lines[-a.tail:]))


def cmd_cancel(a):
    con = store.connect()
    ex = _ex(con, a.id)
    if not runner.is_active(ex):
        sys.exit(f"#{a.id} is not running ({ex['status']})")
    con.execute("UPDATE executions SET cancel=1 WHERE id=?", (a.id,))
    print(f"cancel requested for #{a.id}; the current step is stopped, then teardown runs")


def _not_active(ex):
    if runner.is_active(ex):
        sys.exit(f"#{ex['id']} is {ex['status']}; cancel it first (bl cancel {ex['id']})")


def cmd_resume(a):
    con = store.connect()
    ex = _ex(con, a.id)
    _not_active(ex)
    frm = a.from_step
    if frm is None:
        row = store.one(con, "SELECT min(seq) AS s FROM steps WHERE execution_id=?"
                             " AND (status='pending' OR status='running' OR (status='failed' AND on_failure='stop'))", a.id)
        if row["s"] is None:
            sys.exit(f"#{a.id}: nothing left to run (use bl reset {a.id} to run it again from zero)")
        frm = row["s"]
    start = runner.reset_from(con, a.id, frm)
    if start != frm:
        print(f"the database changed since action {start} (restore): restarting from there")
    runner.spawn(a.id)
    print(f"resumed #{a.id} from action {start}; follow: bl status {a.id}")


def cmd_reset(a):
    con = store.connect()
    ex = _ex(con, a.id)
    _not_active(ex)
    spec = runbook.expand(ex["source"], scratch=bool(ex["scratch"])) if a.reload else json.loads(ex["spec"])
    runner.wipe(con, a.id, spec)
    print(f"#{a.id} wiped ({'runbook reloaded from ' + ex['source'] if a.reload else 'same frozen runbook'})")
    if not a.no_start:
        runner.spawn(a.id)
        print(f"started again from action 1; follow: bl status {a.id}")


def cmd_delete(a):
    con = store.connect()
    for eid in a.ids:
        ex = _ex(con, eid)
        _not_active(ex)
        if ex["status"] == "ok" and not ex["scratch"] and not a.force:
            sys.exit(f"#{eid} is a finished official execution; delete it only on the user's request (--force)")
        runner.delete(con, eid)
        print(f"deleted #{eid} {ex['runbook']} (database rows and {ex['dir']})")


def cmd_purge(a):
    con = store.connect()
    limit = (datetime.datetime.now(datetime.timezone.utc) - datetime.timedelta(days=a.days)).isoformat()
    n = 0
    for ex in store.rows(con, "SELECT * FROM executions WHERE scratch=1 AND created_at<=?", limit):
        if runner.is_active(ex):
            continue
        runner.delete(con, ex["id"])
        n += 1
    print(f"deleted {n} scratch execution(s) older than {a.days} day(s)")


def cmd_invalidate(a, valid=False):
    con = store.connect()
    _ex(con, a.id)
    r = store.one(con, "SELECT * FROM rounds WHERE execution_id=? AND seq=?", a.id, a.result)
    if r is None:
        sys.exit("result not found (see bl status)")
    if valid:
        con.execute("UPDATE rounds SET invalid=0, invalid_reason=NULL WHERE id=?", (r["id"],))
        print(f"#{a.id} result {r['seq']} counts again")
    else:
        con.execute("UPDATE rounds SET invalid=1, invalid_reason=? WHERE id=?", (a.reason, r["id"]))
        print(f"#{a.id} result {r['seq']} marked invalid (excluded from results): {a.reason}")


def cmd_results(a):
    con = store.connect()
    for c in compare.conditions(con, include_scratch=a.scratch, workload=a.workload):
        sc = " [scratch]" if c["scratch"] else ""
        print(f"{c['spec']:<20} n={c['n']:<3} {c['label']}  (exec {c['executions']}, arms {c['arm_labels']}){sc}")


def cmd_compare(a):
    con = store.connect()
    data = compare.build(con, a.columns, ref=a.ref or a.columns[0])
    for col in data["columns"]:
        if col.get("missing"):
            print(f"{col['spec']}: no valid official rounds (scratch rounds need <condition>@<execution>; see bl results --scratch)",
                  file=sys.stderr)
    print(compare.text_table(data, a.metrics.split(",") if a.metrics else None))


def cmd_save(a):
    """Called by scripts/save.sh: register the result folder as a measured round of the execution."""
    con = store.connect()
    _ex(con, a.id)
    with open(os.path.join(a.dir, "result.json"), encoding="utf-8") as f:
        info = json.load(f)
    with open(os.path.join(a.dir, "start.json"), encoding="utf-8") as f:
        params = json.load(f).get("params") or {}
    seq = store.one(con, "SELECT coalesce(max(seq), 0) + 1 AS s FROM rounds WHERE execution_id=?", a.id)["s"]
    short = re.sub(r"_\d{4}(_\d{2}){4}$", "", info["target"])
    label = a.label or " ".join([short] + [f"{k}={v}" for k, v in sorted(params.items())])
    identity = (info["target"], json.dumps(params, sort_keys=True))
    arms = [(r["target"], r["params"]) for r in store.rows(con, "SELECT * FROM rounds WHERE execution_id=? ORDER BY seq", a.id)]
    distinct = list(dict.fromkeys(arms + [identity]))
    now = store.now()
    rid = con.execute(
        "INSERT INTO rounds(execution_id, seq, workload, arm, arm_label, target, params, dir, status, started_at, ended_at)"
        " VALUES (?,?,?,?,?,?,?,?,?,?,?)",
        (a.id, seq, info["workload"], chr(ord("A") + distinct.index(identity) % 26), label, info["target"],
         identity[1], a.dir, "running", now, now)).lastrowid
    try:
        key, m = ingest.ingest_round(con, rid)
    except Exception:
        con.execute("DELETE FROM rounds WHERE id=?", (rid,))
        raise
    con.execute("UPDATE rounds SET status='ok' WHERE id=?", (rid,))
    con.execute("UPDATE steps SET round_id=? WHERE execution_id=? AND seq=?", (rid, a.id, a.step))
    print(f"saved result {seq}: {info['workload']} {label}, condition {key}")
    for k in ("bb.throughput", "bb.lat_p95_ms", "db.hit_pct", "req.blocks_read", "req.cpu_us"):
        if m.get(k) is not None:
            print(f"  {k} = {m[k]:.4f}")


def cmd_reingest(a):
    con = store.connect()
    for r in store.rows(con, "SELECT * FROM rounds WHERE execution_id=? AND status='ok'", a.id):
        try:
            key, m = ingest.ingest_round(con, r["id"])
            print(f"result {r['seq']}: {len(m)} metrics, cond={key}")
        except Exception as e:  # noqa: BLE001
            print(f"result {r['seq']}: {e}")


def cmd_list(a):
    if a.what == "runbooks":
        for name, path in runbook.names():
            try:
                d = runbook.load(path).get("description", "")
            except runbook.RunbookError as e:
                d = f"INVALID: {e}"
            print(f"{name:<32} {d}")
    elif a.what == "scripts":
        for name, doc in catalog.scripts():
            print(f"scripts/{name}")
            print("".join(f"    {line}\n" for line in doc.splitlines()), end="")
    elif a.what == "workloads":
        for name, w in sorted(catalog.workloads().items()):
            print(f"{name:<12} {w['description']}")
    elif a.what == "versions":
        for v in catalog.versions():
            p = compare.describe_params(v.get("params") or {})
            print(f"{v['name']:<36} {v.get('branch', '?')}@{(v.get('commit') or '?')[:10]}"
                  f"{' dirty' if v.get('dirty') else ''}  {p}  {v.get('description', '')}")


def cmd_describe_version(a):
    path = os.path.join(paths.VERSIONS_DIR, a.name, "version.json")
    if not os.path.isfile(path):
        sys.exit(f"version {a.name} not found")
    with open(path, encoding="utf-8") as f:
        info = json.load(f)
    info["description"] = a.text
    with open(path, "w", encoding="utf-8") as f:
        json.dump(info, f, indent=2)
    print(f"{a.name}: description saved")


def main(argv=None):
    p = argparse.ArgumentParser(prog="bl", description="benchlab: run and compare PostgreSQL experiments")
    sub = p.add_subparsers(dest="cmd", required=True)

    s = sub.add_parser("check", help="validate a runbook and list its actions")
    s.add_argument("runbook")
    s.add_argument("--scratch", action="store_true")
    s.set_defaults(fn=cmd_check)
    s = sub.add_parser("run", help="create an execution of a runbook and start it in the background")
    s.add_argument("runbook")
    s.add_argument("--owner", help="agent responsible for this execution")
    s.add_argument("--scratch", action="store_true", help="temporary: kept out of official results")
    s.set_defaults(fn=cmd_run)
    s = sub.add_parser("status", help="list executions, or show one")
    s.add_argument("id", nargs="?", type=int)
    s.add_argument("--all", action="store_true")
    s.set_defaults(fn=cmd_status)
    s = sub.add_parser("log", help="tail of an action log")
    s.add_argument("id", type=int)
    s.add_argument("step", type=int)
    s.add_argument("--err", action="store_true", help="stderr instead of stdout")
    s.add_argument("--tail", type=int, default=40)
    s.set_defaults(fn=cmd_log)
    s = sub.add_parser("cancel", help="stop a running execution")
    s.add_argument("id", type=int)
    s.set_defaults(fn=cmd_cancel)
    s = sub.add_parser("resume", help="run again from an action (default: the first not ok)")
    s.add_argument("id", type=int)
    s.add_argument("--from", dest="from_step", type=int)
    s.set_defaults(fn=cmd_resume)
    s = sub.add_parser("reset", help="delete everything the execution produced and run it from zero")
    s.add_argument("id", type=int)
    s.add_argument("--reload", action="store_true", help="re-read the (edited) runbook file")
    s.add_argument("--no-start", action="store_true")
    s.set_defaults(fn=cmd_reset)
    s = sub.add_parser("delete", help="delete executions (rows and files)")
    s.add_argument("ids", type=int, nargs="+")
    s.add_argument("--force", action="store_true", help="also finished official executions (user's request only)")
    s.set_defaults(fn=cmd_delete)
    s = sub.add_parser("purge-scratch", help="delete scratch executions older than N days")
    s.add_argument("--days", type=float, default=7)
    s.set_defaults(fn=cmd_purge)
    for name, valid in (("invalidate", False), ("validate", True)):
        s = sub.add_parser(name, help=("exclude" if not valid else "include again") + " a result from the comparison")
        s.add_argument("id", type=int)
        s.add_argument("--result", type=int, required=True, help="result number shown by bl status")
        if not valid:
            s.add_argument("--reason", required=True)
        s.set_defaults(fn=(lambda a, v=valid: cmd_invalidate(a, v)))
    s = sub.add_parser("results", help="conditions with valid rounds")
    s.add_argument("--workload")
    s.add_argument("--scratch", action="store_true", help="also scratch executions")
    s.set_defaults(fn=cmd_results)
    s = sub.add_parser("compare", help="mean ± CI95 per metric; columns from bl results")
    s.add_argument("columns", nargs="+")
    s.add_argument("--ref", help="reference column (default: the first)")
    s.add_argument("--metrics", help="comma-separated regexes, e.g. bb.throughput,hit_pct")
    s.set_defaults(fn=cmd_compare)
    s = sub.add_parser("reingest", help="recompute metrics of an execution from its files")
    s.add_argument("id", type=int)
    s.set_defaults(fn=cmd_reingest)
    for what in ("runbooks", "scripts", "workloads", "versions"):
        s = sub.add_parser(what, help=f"list {what}")
        s.set_defaults(fn=cmd_list, what=what)
    s = sub.add_parser("describe-version", help="set the description of a compiled version")
    s.add_argument("name")
    s.add_argument("text")
    s.set_defaults(fn=cmd_describe_version)
    s = sub.add_parser("_runner")
    s.add_argument("id", type=int)
    s.set_defaults(fn=lambda a: runner.run(a.id))
    s = sub.add_parser("_save")
    s.add_argument("id", type=int)
    s.add_argument("step", type=int)
    s.add_argument("dir")
    s.add_argument("label", nargs="?")
    s.set_defaults(fn=cmd_save)

    a = p.parse_args(argv)
    try:
        a.fn(a)
    except (runbook.RunbookError, catalog.CatalogError, ingest.IngestError, ValueError) as e:
        sys.exit(f"error: {e}")

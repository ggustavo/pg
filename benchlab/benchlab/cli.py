"""bl: command line for agents. Output is short on purpose (few tokens)."""
import argparse
import datetime
import json
import os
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
    cur = store.one(con, "SELECT seq, name FROM steps WHERE execution_id=? AND status='running'", ex["id"])
    tags = " [scratch]" if ex["scratch"] else ""
    where = f" now: {cur['seq']} {cur['name']}" if cur else ""
    owner = f" owner={ex['owner']}" if ex["owner"] else ""
    msg = f" — {ex['message']}" if ex["message"] else ""
    return (f"#{ex['id']} {ex['runbook']}{tags} {_status(ex)} {done}/{total} steps{where}{owner}"
            f" {_short_time(ex['created_at'])}{msg}")


def _sets(a):
    out = {}
    for item in a.set or []:
        k, eq, v = item.partition("=")
        if not eq:
            sys.exit(f"--set {item}: use name=value")
        out[k] = v
    return out


def _cmd_text(action, params):
    if action == "shell":
        text = " ".join(params["cmd"].split())
    else:
        text = " ".join(f"{k}={v}" for k, v in params.items())
    return text if len(text) <= 70 else text[:67] + "..."


def cmd_check(a):
    spec = runbook.expand(runbook.find(a.runbook), scratch=True if a.scratch else None, overrides=_sets(a))
    print(f"runbook {spec['name']} OK{' (scratch)' if spec['scratch'] else ''}: "
          f"{len(spec['rounds'])} rounds, {len(spec['steps'])} steps")
    if spec["vars"]:
        print("vars: " + " ".join(f"{k}={v}" for k, v in spec["vars"].items()))
    last = None
    for seq, s in enumerate(spec["steps"], 1):
        if s["final"] and last != "final":
            print("  finally")
            last = "final"
        elif not s["final"] and s["round"] is not None and s["round"] != last:
            r = spec["rounds"][s["round"]]
            p = compare.describe_params(r["arm"]["params"])
            o = compare.describe_params(r["overrides"])
            print(f"  round {s['round'] + 1}: {r['workload']['name']} {r['arm']['key']}={r['arm']['label']}"
                  f" target={r['arm']['target']}" + (f" params: {p}" if p else "") + (f" benchbase: {o}" if o else "")
                  + ("" if r["metrics"] else " (no extract_metrics: nothing goes to the comparison)"))
            last = s["round"]
        elif not s["final"] and s["round"] is None:
            last = None
        action = "run" if s["action"] == "shell" else s["action"]
        print(f"    {seq:>3} {action:<18} {_cmd_text(s['action'], s['params'])}".rstrip())
    return spec


def cmd_run(a):
    spec = runbook.expand(runbook.find(a.runbook), scratch=True if a.scratch else None, overrides=_sets(a))
    con = store.connect()
    eid = runbook.create_execution(con, spec, owner=a.owner)
    runner.spawn(eid)
    busy = store.rows(con, "SELECT id FROM executions WHERE id!=? AND status IN ('queued','running')", eid)
    queue = f"; waits for #{', #'.join(str(r['id']) for r in busy)}" if busy else ""
    print(f"started #{eid} {spec['name']}{' [scratch]' if spec['scratch'] else ''}: "
          f"{len(spec['rounds'])} rounds, {len(spec['steps'])} steps{queue}")
    print(f"follow: bl status {eid}")


def cmd_status(a):
    con = store.connect()
    if a.id is None:
        sql = "SELECT * FROM executions ORDER BY id DESC LIMIT ?"
        for ex in store.rows(con, sql, 200 if a.all else 15):
            print(_line(con, ex))
        return
    ex = _ex(con, a.id)
    print(_line(con, ex))
    print(f"dir: {ex['dir']}")
    steps = store.rows(con, "SELECT * FROM steps WHERE execution_id=? ORDER BY seq", ex["id"])
    rounds = {r["id"]: r for r in store.rows(con, "SELECT * FROM rounds WHERE execution_id=? ORDER BY seq", ex["id"])}

    def step_line(s):
        rc = f" rc={s['exit_code']}" if s["exit_code"] not in (None, 0) else ""
        note = f" ({s['note']})" if s["note"] else ""
        tries = f" try {s['attempts']}" if s["attempts"] > 1 else ""
        cmd = f"  $ {_cmd_text(s['action'], json.loads(s['params']))}" if s["action"] == "shell" else ""
        return f"    {s['seq']:>3} {s['name']:<18} {s['status']}{rc}{tries}{note}{cmd}"

    shown = set()
    for s in steps:
        if not s["round_id"]:
            print(step_line(s))
            continue
        if s["round_id"] in shown:
            continue
        shown.add(s["round_id"])
        r = rounds[s["round_id"]]
        rs = [x for x in steps if x["round_id"] == r["id"]]
        ok = sum(1 for x in rs if x["status"] == "ok")
        inv = f" INVALID: {r['invalid_reason']}" if r["invalid"] else ""
        cond = f" cond={r['condition_key']}" if r["condition_key"] else ""
        print(f"  round {r['seq']:>2} {r['workload']} {r['arm']}={r['arm_label']} {r['status']} {ok}/{len(rs)}"
              f" steps {rs[0]['seq']}-{rs[-1]['seq']}{cond}{inv}")
        if a.verbose or r["status"] in ("failed", "running"):
            for x in rs:
                if a.verbose or x["status"] != "ok":
                    print(step_line(x))
    failed = [s for s in steps if s["status"] == "failed" and s["on_failure"] == "stop"] or \
        [s for s in steps if s["status"] == "failed"]
    if failed:
        print(f"see: bl log {ex['id']} {failed[0]['seq']} --err")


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
        row = store.one(con, "SELECT min(seq) AS s FROM steps WHERE execution_id=? AND phase!='teardown'"
                             " AND (status='pending' OR status='running' OR (status='failed' AND on_failure='stop'))",
                        a.id)
        if row["s"] is None:
            sys.exit(f"#{a.id}: nothing left to run (use bl reset {a.id} to run it again from zero)")
        frm = row["s"]
    start = runner.reset_from(con, a.id, frm)
    if start != frm:
        print(f"step {frm} is inside a round: restarting that round from its safe point, step {start}")
    runner.spawn(a.id)
    print(f"resumed #{a.id} from step {start}; follow: bl status {a.id}")


def cmd_reset(a):
    con = store.connect()
    ex = _ex(con, a.id)
    _not_active(ex)
    if a.reload:
        spec = runbook.expand(ex["source"], scratch=bool(ex["scratch"]),
                              overrides=json.loads(ex["spec"]).get("set"))
    else:
        spec = json.loads(ex["spec"])
    runner.wipe(con, a.id, spec)
    print(f"#{a.id} wiped ({'runbook reloaded from ' + ex['source'] if a.reload else 'same frozen runbook'})")
    if not a.no_start:
        runner.spawn(a.id)
        print(f"started again from step 1; follow: bl status {a.id}")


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
    if a.step is not None:
        s = store.one(con, "SELECT * FROM steps WHERE execution_id=? AND seq=?", a.id, a.step)
        if s is None or not s["round_id"]:
            sys.exit("that step does not belong to a round")
        r = store.one(con, "SELECT * FROM rounds WHERE id=?", s["round_id"])
    else:
        r = store.one(con, "SELECT * FROM rounds WHERE execution_id=? AND seq=?", a.id, a.round)
        if r is None:
            sys.exit("round not found")
    if valid:
        con.execute("UPDATE rounds SET invalid=0, invalid_reason=NULL WHERE id=?", (r["id"],))
        print(f"#{a.id} round {r['seq']} counts again")
    else:
        con.execute("UPDATE rounds SET invalid=1, invalid_reason=? WHERE id=?", (a.reason, r["id"]))
        print(f"#{a.id} round {r['seq']} marked invalid (excluded from results): {a.reason}")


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


def cmd_reingest(a):
    con = store.connect()
    for r in store.rows(con, "SELECT * FROM rounds WHERE execution_id=? AND status='ok'", a.id):
        try:
            key, m = ingest.ingest_round(con, r["id"])
            print(f"round {r['seq']}: {len(m)} metrics, cond={key}")
        except Exception as e:  # noqa: BLE001
            print(f"round {r['seq']}: {e}")


def cmd_ingest(a):
    con = store.connect()
    key, m = ingest.ingest_round(con, a.round_id)
    print(f"ingested round {a.round_id}: {len(m)} metrics, condition {key}")
    for k in ("bb.throughput", "bb.lat_p95_ms", "db.hit_pct", "req.blocks_read", "req.cpu_us"):
        if m.get(k) is not None:
            print(f"  {k} = {m[k]:.4f}")


def cmd_list(a):
    if a.what == "runbooks":
        for name, path in runbook.names():
            try:
                d = runbook.load(path).get("description", "")
            except runbook.RunbookError as e:
                d = f"INVALID: {e}"
            print(f"{name:<32} {d}")
    elif a.what == "actions":
        for name, versions in sorted(catalog.actions().items()):
            v = max(versions)
            d = versions[v]
            params = ", ".join(f"{p}{'*' if pd.get('required') else ''}" for p, pd in (d.get("params") or {}).items())
            print(f"{name + '@' + str(v):<20} {d.get('scope', 'any'):<5} {'safe ' if d.get('safe_point') else '     '}"
                  f"{d['description']}" + (f" [params: {params}]" if params else ""))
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

    s = sub.add_parser("check", help="validate a runbook and show its rounds")
    s.add_argument("runbook")
    s.add_argument("--scratch", action="store_true")
    s.add_argument("--set", action="append", metavar="VAR=VALUE", help="replace a value of vars (repeatable)")
    s.set_defaults(fn=cmd_check)
    s = sub.add_parser("run", help="create an execution of a runbook and start it in the background")
    s.add_argument("runbook")
    s.add_argument("--owner", help="agent responsible for this execution")
    s.add_argument("--scratch", action="store_true", help="temporary: kept out of official results")
    s.add_argument("--set", action="append", metavar="VAR=VALUE", help="replace a value of vars (repeatable)")
    s.set_defaults(fn=cmd_run)
    s = sub.add_parser("status", help="list executions, or show one")
    s.add_argument("id", nargs="?", type=int)
    s.add_argument("-v", "--verbose", action="store_true", help="every step")
    s.add_argument("--all", action="store_true")
    s.set_defaults(fn=cmd_status)
    s = sub.add_parser("log", help="tail of a step log")
    s.add_argument("id", type=int)
    s.add_argument("step", type=int)
    s.add_argument("--err", action="store_true", help="stderr instead of stdout")
    s.add_argument("--tail", type=int, default=40)
    s.set_defaults(fn=cmd_log)
    s = sub.add_parser("cancel", help="stop a running execution (teardown still runs)")
    s.add_argument("id", type=int)
    s.set_defaults(fn=cmd_cancel)
    s = sub.add_parser("resume", help="run again from a step (default: the first step not ok)")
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
        s = sub.add_parser(name, help=("exclude" if not valid else "include again") + " a round from the results")
        s.add_argument("id", type=int)
        g = s.add_mutually_exclusive_group(required=True)
        g.add_argument("--round", type=int)
        g.add_argument("--step", type=int)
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
    for what in ("runbooks", "actions", "workloads", "versions"):
        s = sub.add_parser(what, help=f"list {what}")
        s.set_defaults(fn=cmd_list, what=what)
    s = sub.add_parser("describe-version", help="set the description of a compiled version")
    s.add_argument("name")
    s.add_argument("text")
    s.set_defaults(fn=cmd_describe_version)
    s = sub.add_parser("_runner")
    s.add_argument("id", type=int)
    s.set_defaults(fn=lambda a: runner.run(a.id))
    s = sub.add_parser("_ingest")
    s.add_argument("round_id", type=int)
    s.set_defaults(fn=cmd_ingest)

    a = p.parse_args(argv)
    try:
        a.fn(a)
    except (runbook.RunbookError, catalog.CatalogError, ingest.IngestError, ValueError) as e:
        sys.exit(f"error: {e}")

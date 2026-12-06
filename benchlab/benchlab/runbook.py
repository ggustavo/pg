"""Runbook files: validation and expansion into a frozen execution (rounds + numbered steps)."""
import json
import os
import re
import shutil

from . import catalog, paths, store

DEFAULT_ROUND = ["restore_snapshot", "start_server", "reset_stats", "run_benchbase",
                 "collect_stats", "stop_server", "check_log", "extract_metrics"]
DEFAULT_TEARDOWN = ["stop_server"]
NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,63}$")
GUC_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_.]*$")
VALUE_RE = re.compile(r"^[^\s'\"\\]+$")
BENCHBASE_KEYS = {"terminals", "time", "warmup", "weights", "rate", "randomSeed", "selectivity", "serial"}
TOP_KEYS = {"name", "description", "scratch", "workloads", "benchbase", "benchbase_per_workload",
            "arms", "order", "setup", "round", "teardown"}


class RunbookError(Exception):
    pass


def find(ref):
    """A runbook path, or a name inside benchlab/runbooks/ (with or without .json)."""
    if os.path.isfile(ref):
        return os.path.abspath(ref)
    for cand in (os.path.join(paths.RUNBOOKS_DIR, ref), os.path.join(paths.RUNBOOKS_DIR, ref + ".json")):
        if os.path.isfile(cand):
            return cand
    raise RunbookError(f"runbook '{ref}' not found (path or name in {paths.RUNBOOKS_DIR})")


def load(path):
    with open(path, encoding="utf-8") as f:
        try:
            return json.load(f)
        except json.JSONDecodeError as e:
            raise RunbookError(f"{path}: invalid JSON: {e}") from None


def _step(spec, phase):
    if isinstance(spec, str):
        spec = {"action": spec}
    if not isinstance(spec, dict) or "action" not in spec:
        raise RunbookError(f"{phase}: each step is \"name\", \"name@N\" or an object with \"action\"")
    unknown = set(spec) - {"action", "label", "params", "on_failure", "retries", "timeout_s"}
    if unknown:
        raise RunbookError(f"{phase}: unknown step keys {sorted(unknown)}")
    name, version, d = catalog.resolve_action(spec["action"])
    if phase != "round" and d.get("scope") == "round":
        raise RunbookError(f"action '{name}' needs a round; it cannot run in {phase}")
    params = {k: str(v) for k, v in (spec.get("params") or {}).items()}
    for p, pd in (d.get("params") or {}).items():
        if pd.get("required") and p not in params:
            raise RunbookError(f"action '{name}' needs param '{p}' ({pd.get('description', '')})")
    for p in params:
        if p not in (d.get("params") or {}):
            raise RunbookError(f"action '{name}' has no param '{p}'")
    on_failure = spec.get("on_failure", "stop")
    if on_failure not in ("stop", "continue"):
        raise RunbookError(f"{name}: on_failure must be stop or continue")
    script = catalog.script_path(d)
    if not os.path.isfile(script):
        raise RunbookError(f"action '{name}@{version}': script {script} not found")
    return {
        "name": spec.get("label") or name, "action": name, "action_version": version,
        "script": script, "script_sha": catalog.file_sha(script), "params": params,
        "safe_point": bool(d.get("safe_point")), "on_failure": on_failure,
        "retries": int(spec.get("retries", 0)), "timeout_s": int(spec.get("timeout_s", d.get("timeout_s", 3600))),
    }


def _arm(key, a):
    if not re.match(r"^[A-Z]$", key):
        raise RunbookError(f"arm key '{key}' must be one capital letter (A, B, C...)")
    unknown = set(a) - {"label", "target", "params"}
    if unknown:
        raise RunbookError(f"arm {key}: unknown keys {sorted(unknown)}")
    target = a.get("target")
    if not target or not catalog.target_exists(target):
        raise RunbookError(f"arm {key}: target '{target}' is not 'base' nor a compiled version in versions/")
    label = a.get("label") or key
    if not NAME_RE.match(label):
        raise RunbookError(f"arm {key}: label '{label}' must be letters, digits, '_', '-' or '.'")
    params = {}
    for k, v in (a.get("params") or {}).items():
        if isinstance(v, bool):
            v = "on" if v else "off"
        v = str(v)
        if not GUC_RE.match(k) or not VALUE_RE.match(v):
            raise RunbookError(f"arm {key}: parameter {k}={v!r} (no spaces or quotes in values)")
        params[k] = v
    return {"key": key, "label": label, "target": target, "params": params}


def expand(path, scratch=None):
    """Validate a runbook file and return the frozen spec (nothing is written)."""
    rb = load(path)
    unknown = set(rb) - TOP_KEYS
    if unknown:
        raise RunbookError(f"unknown runbook keys {sorted(unknown)}. Allowed: {sorted(TOP_KEYS)}")
    name = rb.get("name") or os.path.splitext(os.path.basename(path))[0]
    if not NAME_RE.match(name):
        raise RunbookError(f"runbook name '{name}' must be letters, digits, '_', '-' or '.'")
    arms = {k: _arm(k, a) for k, a in (rb.get("arms") or {}).items()}
    workloads = rb.get("workloads") or []
    if arms and not workloads:
        raise RunbookError("arms given but no workloads")
    if workloads and not arms:
        raise RunbookError("workloads given but no arms")
    wl = [catalog.workload(w) for w in workloads]
    for w in wl:
        tar, sha, _ = catalog.snapshot_files(w["snapshot"])
        if not (os.path.isfile(tar) and os.path.isfile(sha)):
            raise RunbookError(f"workload {w['name']}: data package {w['snapshot']} not found in snapshots/")
        if not os.path.isfile(w["config_path"]):
            raise RunbookError(f"workload {w['name']}: config {w['config']} not found")
        if not os.path.isfile(os.path.join(w["benchbase_path"], "benchbase.jar")):
            raise RunbookError(f"workload {w['name']}: benchbase.jar not found in {w['benchbase']}")
    order = rb.get("order") or "".join(sorted(arms))
    for letter in order:
        if letter not in arms:
            raise RunbookError(f"order '{order}': arm '{letter}' is not defined")
    common = rb.get("benchbase") or {}
    per = rb.get("benchbase_per_workload") or {}
    for o in [common] + list(per.values()):
        bad = set(o) - BENCHBASE_KEYS
        if bad:
            raise RunbookError(f"benchbase overrides: unknown keys {sorted(bad)}. Allowed: {sorted(BENCHBASE_KEYS)}")
    for w in per:
        if w not in workloads:
            raise RunbookError(f"benchbase_per_workload: '{w}' is not in workloads")

    setup = [_step(s, "setup") for s in rb.get("setup") or []]
    round_steps = [_step(s, "round") for s in (rb.get("round") or DEFAULT_ROUND)] if arms else []
    teardown = [_step(s, "teardown") for s in rb.get("teardown", DEFAULT_TEARDOWN if arms else [])]
    if not setup and not round_steps and not teardown:
        raise RunbookError("runbook has no steps")

    rounds = []
    for w in wl:
        overrides = dict(w.get("overrides") or {})
        overrides.update(common)
        overrides.update(per.get(w["name"], {}))
        for letter in order:
            rounds.append({"workload": w, "arm": arms[letter], "overrides": {k: str(v) for k, v in overrides.items()}})
    return {
        "name": name, "description": rb.get("description", ""),
        "scratch": bool(rb.get("scratch")) if scratch is None else scratch,
        "source": os.path.abspath(path), "runbook": rb, "order": order,
        "setup": setup, "round": round_steps, "teardown": teardown, "rounds": rounds,
    }


def create_execution(con, spec, owner=None):
    """Insert the execution, its rounds and its numbered steps. Returns the execution id."""
    os.makedirs(paths.RUNS_DIR, exist_ok=True)
    con.execute("BEGIN IMMEDIATE")
    try:
        cur = con.execute(
            "INSERT INTO executions(runbook, source, description, scratch, owner, spec, status, dir, created_at)"
            " VALUES (?,?,?,?,?,?,?,?,?)",
            (spec["name"], spec["source"], spec["description"], int(spec["scratch"]), owner,
             json.dumps(spec), "created", "", store.now()))
        eid = cur.lastrowid
        edir = os.path.join(paths.RUNS_DIR, f"{eid:04d}_{spec['name']}")
        con.execute("UPDATE executions SET dir=? WHERE id=?", (edir, eid))
        populate(con, eid, edir, spec)
        con.execute("COMMIT")
    except Exception:
        con.execute("ROLLBACK")
        raise
    finish_dir(edir, spec)
    return eid


def finish_dir(edir, spec):
    os.makedirs(os.path.join(edir, "logs"), exist_ok=True)
    if os.path.isfile(spec["source"]):
        shutil.copyfile(spec["source"], os.path.join(edir, "runbook.json"))
    with open(os.path.join(edir, "spec.json"), "w", encoding="utf-8") as f:
        json.dump(spec, f, indent=1)


def populate(con, eid, edir, spec):
    """Insert rounds and steps of a spec (inside the caller's transaction)."""
    seq = 0

    def add(step, phase, round_id=None):
        nonlocal seq
        seq += 1
        base = os.path.join(edir, "logs", f"{seq:03d}_{step['name']}")
        con.execute(
            "INSERT INTO steps(execution_id, seq, phase, round_id, name, action, action_version, script,"
            " script_sha, params, safe_point, on_failure, retries, timeout_s, status, log_out, log_err)"
            " VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (eid, seq, phase, round_id, step["name"], step["action"], step["action_version"], step["script"],
             step["script_sha"], json.dumps(step["params"]), int(step["safe_point"]), step["on_failure"],
             step["retries"], step["timeout_s"], "pending", base + ".out", base + ".err"))

    for s in spec["setup"]:
        add(s, "setup")
    for i, r in enumerate(spec["rounds"], 1):
        rdir = os.path.join(edir, "rounds", f"{i:02d}_{r['workload']['name']}_{r['arm']['label']}")
        rid = con.execute(
            "INSERT INTO rounds(execution_id, seq, workload, arm, arm_label, target, params, dir, status)"
            " VALUES (?,?,?,?,?,?,?,?,?)",
            (eid, i, r["workload"]["name"], r["arm"]["key"], r["arm"]["label"], r["arm"]["target"],
             json.dumps(r["arm"]["params"], sort_keys=True), rdir, "pending")).lastrowid
        for s in spec["round"]:
            add(s, "round", rid)
    for s in spec["teardown"]:
        add(s, "teardown")

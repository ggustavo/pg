"""Runbook files (YAML): a visible list of steps with variables, expanded into a frozen execution.

A step is `- run: <shell command>`, an action name, or `- <action>: <value>`. `repeat` loops over
values. `restore_snapshot: <workload>` opens a measured round; `start_server: <target>` says what the
round measures. Everything else runs where it is written.
"""
import json
import os
import re
import shutil

import yaml

from . import catalog, paths, store

NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,63}$")
GUC_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_.]*$")
VALUE_RE = re.compile(r"^[^\s'\"\\]+$")
VAR_RE = re.compile(r"\$\{([A-Za-z_][A-Za-z0-9_]*)\}")
BENCHBASE_KEYS = {"terminals", "time", "warmup", "weights", "rate", "randomSeed", "selectivity", "serial"}
TOP_KEYS = {"name", "description", "scratch", "vars", "steps", "finally"}
OPTION_KEYS = {"label", "on_failure", "retries", "timeout_s"}
SUFFIXES = (".yaml", ".yml")
MAX_STEPS = 2000


class RunbookError(Exception):
    pass


class _Loader(yaml.SafeLoader):
    """YAML where only true/false are booleans, so PostgreSQL's on/off stay text."""


_Loader.yaml_implicit_resolvers = {
    k: [(tag, rx) for tag, rx in v if tag != "tag:yaml.org,2002:bool"]
    for k, v in yaml.SafeLoader.yaml_implicit_resolvers.items()
}
_Loader.add_implicit_resolver("tag:yaml.org,2002:bool", re.compile(r"^(?:true|True|false|False)$"), list("tTfF"))


def find(ref):
    """A runbook path, or a name inside benchlab/runbooks/ (with or without .yaml)."""
    if os.path.isfile(ref):
        return os.path.abspath(ref)
    for cand in [os.path.join(paths.RUNBOOKS_DIR, ref + s) for s in ("",) + SUFFIXES]:
        if os.path.isfile(cand):
            return cand
    raise RunbookError(f"runbook '{ref}' not found (path or name in {paths.RUNBOOKS_DIR})")


def names():
    """Shared runbooks: [(name, path)]."""
    if not os.path.isdir(paths.RUNBOOKS_DIR):
        return []
    return [(os.path.splitext(f)[0], os.path.join(paths.RUNBOOKS_DIR, f))
            for f in sorted(os.listdir(paths.RUNBOOKS_DIR)) if f.endswith(SUFFIXES)]


def load(path):
    with open(path, encoding="utf-8") as f:
        try:
            rb = yaml.load(f, Loader=_Loader)
        except yaml.YAMLError as e:
            raise RunbookError(f"{path}: invalid YAML: {e}") from None
    if not isinstance(rb, dict):
        raise RunbookError(f"{path}: a runbook is a mapping with 'steps'")
    return rb


def _text(v):
    if isinstance(v, bool):
        return "true" if v else "false"
    return str(v)


def _subst(value, env, shell=False):
    """Replace ${var}. Unknown names are left to the shell inside `run`, and are an error elsewhere."""
    if isinstance(value, dict):
        return {k: _subst(v, env, shell) for k, v in value.items()}
    if isinstance(value, list):
        return [_subst(v, env, shell) for v in value]
    if not isinstance(value, str):
        return value

    def one(m):
        name = m.group(1)
        if name in env:
            return _text(env[name])
        if shell or name.startswith("BL_"):
            return m.group(0)
        raise RunbookError(f"unknown variable ${{{name}}}. Declared: {', '.join(sorted(env)) or 'none'}")

    whole = VAR_RE.fullmatch(value)
    if whole and whole.group(1) in env:
        return env[whole.group(1)]
    return VAR_RE.sub(one, value)


def _split(item):
    """A step -> (key, value, options)."""
    if isinstance(item, str):
        return item, None, {}
    if isinstance(item, dict):
        keys = [k for k in item if k not in OPTION_KEYS]
        if len(keys) == 1:
            return keys[0], item[keys[0]], {k: v for k, v in item.items() if k in OPTION_KEYS}
    raise RunbookError(f"bad step {item!r}: write 'action', 'action: value' or 'run: command'"
                       f" (extra keys allowed: {', '.join(sorted(OPTION_KEYS))})")


def _opens_round(items):
    for item in items or []:
        key, value, _ = _split(item)
        if key.split("@")[0] == "restore_snapshot":
            return True
        if key == "repeat" and isinstance(value, dict) and _opens_round(value.get("steps")):
            return True
    return False


class _Builder:
    def __init__(self):
        self.steps = []
        self.rounds = []
        self.current = None  # index of the open round

    def walk(self, items, env, final=False):
        if not isinstance(items, list):
            raise RunbookError("steps must be a list")
        for item in items:
            key, value, opts = _split(item)
            if key == "repeat":
                self.repeat(value, env, final)
            else:
                self.step(key, value, _subst(opts, env), env, final)

    def repeat(self, spec, env, final):
        if not isinstance(spec, dict) or "steps" not in spec or set(spec) - {"each", "as", "times", "steps"}:
            raise RunbookError("repeat needs 'steps' and either 'times' or 'each' (with optional 'as')")
        if "each" in spec:
            values = _subst(spec["each"], env)
            if not isinstance(values, list) or not values:
                raise RunbookError("repeat.each must be a non-empty list")
        else:
            values = [None] * int(_subst(spec.get("times", 0), env))
            if not values:
                raise RunbookError("repeat needs 'times' of 1 or more, or 'each'")
        body_has_round = _opens_round(spec["steps"])
        for i, v in enumerate(values, 1):
            local = dict(env, i=i)
            if isinstance(v, dict):
                local.update(v)
            elif v is not None:
                local[spec.get("as", "item")] = v
            if body_has_round:
                self.current = None
            self.walk(spec["steps"], local, final)
            if body_has_round:
                self.current = None

    def step(self, key, value, opts, env, final):
        if len(self.steps) >= MAX_STEPS:
            raise RunbookError(f"more than {MAX_STEPS} steps")
        if key == "run":
            value = _subst(value, env, shell=True)
            if not isinstance(value, str) or not value.strip():
                raise RunbookError("run: needs a shell command")
            ref, params = "shell", {"cmd": value}
        else:
            ref = _subst(key, env)
            value = _subst(value, env)
            params = {}
        name, version, d = catalog.resolve_action(ref)

        if name == "restore_snapshot":
            if final:
                raise RunbookError("finally cannot open a round")
            if not isinstance(value, str):
                raise RunbookError("restore_snapshot: needs a workload, e.g. 'restore_snapshot: ycsb_b'")
            self.rounds.append({"workload": catalog.workload(value), "server": None, "overrides": {}, "bench": 0,
                                "metrics": False})
            self.current = len(self.rounds) - 1
        if d.get("scope") == "round" and (final or self.current is None):
            raise RunbookError(f"'{name}' measures a round: put 'restore_snapshot: <workload>' before it"
                               if not final else f"'{name}' cannot run in finally")
        rnd = None if final or self.current is None else self.rounds[self.current]

        if name == "start_server":
            self.server(rnd, value)
        elif name == "run_benchbase":
            rnd["bench"] += 1
            if rnd["bench"] > 1:
                raise RunbookError("one run_benchbase per round; start another round with restore_snapshot")
            over = value or {}
            if not isinstance(over, dict) or set(over) - BENCHBASE_KEYS:
                raise RunbookError(f"run_benchbase: overrides are {', '.join(sorted(BENCHBASE_KEYS))}")
            rnd["overrides"] = {k: _text(v) for k, v in over.items()}
        elif name != "restore_snapshot" and key != "run" and value is not None:
            if not isinstance(value, dict):
                raise RunbookError(f"{name}: parameters are written as a mapping")
            params = {k: _text(v) for k, v in value.items()}
        if name == "extract_metrics":
            rnd["metrics"] = True

        for p, pd in (d.get("params") or {}).items():
            if pd.get("required") and p not in params:
                raise RunbookError(f"action '{name}' needs '{p}' ({pd.get('description', '')})")
        for p in params:
            if p not in (d.get("params") or {}):
                raise RunbookError(f"action '{name}' has no param '{p}'")
        on_failure = opts.get("on_failure", "stop")
        if on_failure not in ("stop", "continue"):
            raise RunbookError(f"{name}: on_failure must be stop or continue")
        label = str(opts.get("label") or ("run" if key == "run" else name))
        if not NAME_RE.match(label):
            raise RunbookError(f"label '{label}' must be letters, digits, '_', '-' or '.'")
        script = catalog.script_path(d)
        if not os.path.isfile(script):
            raise RunbookError(f"action '{name}@{version}': script {script} not found")
        self.steps.append({
            "name": label, "action": name, "action_version": version, "script": script,
            "script_sha": catalog.file_sha(script), "params": params, "safe_point": bool(d.get("safe_point")),
            "on_failure": on_failure, "retries": int(opts.get("retries", 0)),
            "timeout_s": int(opts.get("timeout_s", d.get("timeout_s", 3600))),
            "round": None if rnd is None else self.current, "final": final,
        })

    def server(self, rnd, value):
        if isinstance(value, str):
            value = {"target": value}
        if not isinstance(value, dict) or set(value) - {"target", "params", "label"}:
            raise RunbookError("start_server: write a target, or {target, params, label}")
        target = value.get("target")
        if not target or not catalog.target_exists(target):
            raise RunbookError(f"start_server: '{target}' is not 'base' nor a compiled version in versions/")
        params = {}
        for k, v in (value.get("params") or {}).items():
            v = ("on" if v else "off") if isinstance(v, bool) else str(v)
            if not GUC_RE.match(k) or not VALUE_RE.match(v):
                raise RunbookError(f"start_server: parameter {k}={v!r} (no spaces or quotes in values)")
            params[k] = v
        label = value.get("label")
        if label is None:
            short = re.sub(r"_\d{4}(_\d{2}){4}$", "", target)
            label = re.sub(r"[^A-Za-z0-9_.-]", "-", "_".join([short] + list(params.values())))[:64]
        if not NAME_RE.match(str(label)):
            raise RunbookError(f"start_server: label '{label}' must be letters, digits, '_', '-' or '.'")
        server = {"target": target, "params": params, "label": str(label)}
        if rnd["server"] and (rnd["server"]["target"], rnd["server"]["params"]) != (target, params):
            raise RunbookError("a round measures one server: use restore_snapshot to start another round")
        rnd["server"] = server


def expand(path, scratch=None, overrides=None):
    """Validate a runbook file and return the frozen spec (nothing is written).

    overrides: {var: text} from `--set`, replacing values declared in `vars`."""
    rb = load(path)
    unknown = set(rb) - TOP_KEYS
    if unknown:
        raise RunbookError(f"unknown runbook keys {sorted(unknown)}. Allowed: {sorted(TOP_KEYS)}")
    name = str(rb.get("name") or os.path.splitext(os.path.basename(path))[0])
    if not NAME_RE.match(name):
        raise RunbookError(f"runbook name '{name}' must be letters, digits, '_', '-' or '.'")
    env = dict(rb.get("vars") or {})
    overrides = dict(overrides or {})
    for k, v in overrides.items():
        if k not in env:
            raise RunbookError(f"--set {k}: not in vars. Declared: {', '.join(sorted(env)) or 'none'}")
        env[k] = yaml.load(v, Loader=_Loader) if isinstance(env[k], (list, dict)) else v
    for k in list(env):
        env[k] = _subst(env[k], env)

    b = _Builder()
    b.walk(rb.get("steps") or [], env)
    b.current = None
    default_final = ["stop_server"] if b.rounds else []
    b.walk(rb.get("finally", default_final) or [], env, final=True)
    if not b.steps:
        raise RunbookError("runbook has no steps")

    arms, rounds = {}, []
    for i, r in enumerate(b.rounds, 1):
        w, server = r["workload"], r["server"]
        if server is None:
            raise RunbookError(f"round {i}: no start_server, so it is unknown what the round measures")
        tar, sha, _ = catalog.snapshot_files(w["snapshot"])
        if not (os.path.isfile(tar) and os.path.isfile(sha)):
            raise RunbookError(f"workload {w['name']}: data package {w['snapshot']} not found in snapshots/")
        if not os.path.isfile(w["config_path"]):
            raise RunbookError(f"workload {w['name']}: config {w['config']} not found")
        if not os.path.isfile(os.path.join(w["benchbase_path"], "benchbase.jar")):
            raise RunbookError(f"workload {w['name']}: benchbase.jar not found in {w['benchbase']}")
        identity = json.dumps([server["target"], server["params"]], sort_keys=True)
        letter = arms.setdefault(identity, chr(ord("A") + len(arms) % 26))
        over = {k: _text(v) for k, v in (w.get("overrides") or {}).items()}
        over.update(r["overrides"])
        rounds.append({"workload": w, "arm": dict(server, key=letter), "overrides": over, "metrics": r["metrics"]})
    return {
        "name": name, "description": str(rb.get("description", "")),
        "scratch": bool(rb.get("scratch")) if scratch is None else scratch,
        "source": os.path.abspath(path), "set": overrides, "vars": env,
        "order": "".join(r["arm"]["key"] for r in rounds),
        "steps": b.steps, "rounds": rounds,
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
        shutil.copyfile(spec["source"], os.path.join(edir, "runbook.yaml"))
    with open(os.path.join(edir, "spec.json"), "w", encoding="utf-8") as f:
        json.dump(spec, f, indent=1)


def populate(con, eid, edir, spec):
    """Insert rounds and steps of a spec (inside the caller's transaction)."""
    ids = []
    for i, r in enumerate(spec["rounds"], 1):
        rdir = os.path.join(edir, "rounds", f"{i:02d}_{r['workload']['name']}_{r['arm']['label']}")
        ids.append(con.execute(
            "INSERT INTO rounds(execution_id, seq, workload, arm, arm_label, target, params, dir, status)"
            " VALUES (?,?,?,?,?,?,?,?,?)",
            (eid, i, r["workload"]["name"], r["arm"]["key"], r["arm"]["label"], r["arm"]["target"],
             json.dumps(r["arm"]["params"], sort_keys=True), rdir, "pending")).lastrowid)
    for seq, step in enumerate(spec["steps"], 1):
        phase = "teardown" if step["final"] else ("round" if step["round"] is not None else "setup")
        base = os.path.join(edir, "logs", f"{seq:03d}_{step['name']}")
        con.execute(
            "INSERT INTO steps(execution_id, seq, phase, round_id, name, action, action_version, script,"
            " script_sha, params, safe_point, on_failure, retries, timeout_s, status, log_out, log_err)"
            " VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (eid, seq, phase, None if step["round"] is None else ids[step["round"]], step["name"], step["action"],
             step["action_version"], step["script"], step["script_sha"], json.dumps(step["params"]),
             int(step["safe_point"]), step["on_failure"], step["retries"], step["timeout_s"], "pending",
             base + ".out", base + ".err"))

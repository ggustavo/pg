"""Runbook files (YAML): name, description and a list of actions. Each action is a command, run in order.

  actions:
    - command: bash
      params: scripts/start.sh base
"""
import json
import os
import re
import shutil

import yaml

from . import paths, store

NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,63}$")
TOP_KEYS = {"name", "description", "scratch", "actions"}
ACTION_KEYS = {"command", "params", "on_failure", "timeout"}
SUFFIXES = (".yaml", ".yml")
DEFAULT_TIMEOUT = 4 * 3600
SCRIPT_RE = re.compile(r"(?:^|\s)((?:\./)?scripts/[A-Za-z0-9_.-]+)")


class RunbookError(Exception):
    pass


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
            rb = yaml.safe_load(f)
        except yaml.YAMLError as e:
            raise RunbookError(f"{path}: invalid YAML: {e}") from None
    if not isinstance(rb, dict):
        raise RunbookError(f"{path}: a runbook has 'name', 'description' and 'actions'")
    return rb


def expand(path, scratch=None):
    """Validate a runbook file and return the frozen spec (nothing is written)."""
    rb = load(path)
    unknown = set(rb) - TOP_KEYS
    if unknown:
        raise RunbookError(f"unknown keys {sorted(unknown)}. Allowed: {sorted(TOP_KEYS)}")
    name = str(rb.get("name") or os.path.splitext(os.path.basename(path))[0])
    if not NAME_RE.match(name):
        raise RunbookError(f"name '{name}' must be letters, digits, '_', '-' or '.'")
    if not isinstance(rb.get("actions"), list) or not rb["actions"]:
        raise RunbookError("'actions' must be a list with at least one action")
    actions = []
    for i, a in enumerate(rb["actions"], 1):
        if not isinstance(a, dict) or not str(a.get("command") or "").strip():
            raise RunbookError(f"action {i}: needs 'command'")
        if set(a) - ACTION_KEYS:
            raise RunbookError(f"action {i}: unknown keys {sorted(set(a) - ACTION_KEYS)}. Allowed: {sorted(ACTION_KEYS)}")
        params = a.get("params")
        if isinstance(params, list):
            params = " ".join(str(p) for p in params)
        line = str(a["command"]).strip()
        if params is not None and str(params).strip():
            line += " " + str(params).strip()
        on_failure = a.get("on_failure", "stop")
        if on_failure not in ("stop", "continue"):
            raise RunbookError(f"action {i}: on_failure must be stop or continue")
        actions.append({"line": line, "on_failure": on_failure,
                        "timeout_s": int(a.get("timeout", DEFAULT_TIMEOUT)),
                        # A failed run is restarted from the last data restore: the database changed since then
                        "safe_point": "scripts/restore.sh" in line})
    return {"name": name, "description": str(rb.get("description") or "").strip(),
            "scratch": bool(rb.get("scratch")) if scratch is None else scratch,
            "source": os.path.abspath(path), "actions": actions}


def warnings(spec):
    """Scripts named in actions that do not exist (relative to benchlab/)."""
    out = []
    for i, a in enumerate(spec["actions"], 1):
        for m in SCRIPT_RE.findall(a["line"]):
            if not os.path.isfile(os.path.join(paths.BENCHLAB_DIR, m)):
                out.append(f"action {i}: {m} not found in {paths.BENCHLAB_DIR}")
    return out


def create_execution(con, spec, owner=None):
    """Insert the execution and its numbered steps. Returns the execution id."""
    os.makedirs(paths.RUNS_DIR, exist_ok=True)
    con.execute("BEGIN IMMEDIATE")
    try:
        eid = con.execute(
            "INSERT INTO executions(runbook, source, description, scratch, owner, spec, status, dir, created_at)"
            " VALUES (?,?,?,?,?,?,?,?,?)",
            (spec["name"], spec["source"], spec["description"], int(spec["scratch"]), owner,
             json.dumps(spec), "created", "", store.now())).lastrowid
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


def populate(con, eid, edir, spec):
    """Insert the steps of a spec (inside the caller's transaction)."""
    for seq, a in enumerate(spec["actions"], 1):
        base = os.path.join(edir, "logs", f"{seq:03d}")
        con.execute(
            "INSERT INTO steps(execution_id, seq, command, safe_point, on_failure, timeout_s, status, log_out, log_err)"
            " VALUES (?,?,?,?,?,?,?,?,?)",
            (eid, seq, a["line"], int(a["safe_point"]), a["on_failure"], a["timeout_s"], "pending",
             base + ".out", base + ".err"))

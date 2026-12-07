"""Grouping of rounds into conditions and the comparison table (shared by the CLI and the web app).

Column specs:
  <condition_key>             all valid rounds of that condition in non-scratch executions
  <condition_key>@<exec_id>   only the valid rounds of that execution (scratch or not)
  r<round_id>                 one round
"""
import glob
import json
import os
import re

from . import catalog, stats_lib, store

VALID = "r.status='ok' AND r.invalid=0 AND r.condition_key IS NOT NULL"
# Settings that differ for reasons unrelated to the experiment (port of base vs versions, file paths)
NOISE_SETTINGS = {"port", "data_directory", "config_file", "hba_file", "ident_file", "external_pid_file",
                  "application_name", "shared_memory_size_in_huge_pages"}


def describe_params(params):
    return " ".join(f"{k}={v}" for k, v in sorted(params.items())) if params else ""


def streams_of(con, key):
    """Number of BenchBase terminals (= streams) of a condition, read from its saved workload.xml."""
    for row in store.rows(con, "SELECT dir FROM rounds WHERE condition_key=? AND dir IS NOT NULL", key):
        for name in ("workload.xml", "*.config.xml"):
            for path in sorted(glob.glob(os.path.join(row["dir"], name))):
                m = re.search(r"<terminals>\s*(\d+)\s*</terminals>", open(path, encoding="utf-8").read())
                if m:
                    return int(m.group(1))
    return None


def label(cond, streams=None):
    p = describe_params(cond.get("params") or {})
    fl = f" · {streams} streams" if streams else ""
    return f"{cond['target']} · {cond['workload']}{fl}" + (f" · {p}" if p else "")


def conditions(con, include_scratch=False, workload=None):
    """One entry per condition key (official rounds) and, optionally, per scratch execution."""
    sql = (f"SELECT r.condition_key AS key, r.condition AS cond, r.workload, count(*) AS n,"
           f" group_concat(DISTINCT e.id) AS execs, max(r.ended_at) AS last, max(e.scratch) AS scratch,"
           f" group_concat(DISTINCT r.arm_label) AS labels"
           f" FROM rounds r JOIN executions e ON e.id=r.execution_id WHERE {VALID}")
    args = []
    if workload:
        sql += " AND r.workload=?"
        args.append(workload)
    out = []
    official = store.rows(con, sql + " AND e.scratch=0 GROUP BY r.condition_key ORDER BY last DESC", *args)
    for row in official:
        cond = json.loads(row["cond"])
        out.append({"spec": row["key"], "key": row["key"], "cond": cond, "label": label(cond, streams_of(con, row["key"])), "n": row["n"],
                    "workload": row["workload"], "executions": row["execs"], "last": row["last"],
                    "arm_labels": row["labels"], "scratch": False})
    if include_scratch:
        for row in store.rows(con, sql + " AND e.scratch=1 GROUP BY r.condition_key, e.id ORDER BY last DESC", *args):
            cond = json.loads(row["cond"])
            out.append({"spec": f"{row['key']}@{row['execs']}", "key": row["key"], "cond": cond,
                        "label": label(cond, streams_of(con, row["key"])), "n": row["n"], "workload": row["workload"],
                        "executions": row["execs"], "last": row["last"], "arm_labels": row["labels"],
                        "scratch": True})
    return out


def _rounds_for(con, spec):
    m = re.match(r"^r(\d+)$", spec)
    if m:
        return store.rows(con, "SELECT r.*, e.scratch FROM rounds r JOIN executions e ON e.id=r.execution_id"
                               " WHERE r.id=? AND r.condition_key IS NOT NULL", int(m.group(1)))
    key, _, eid = spec.partition("@")
    if eid:
        return store.rows(con, f"SELECT r.*, e.scratch FROM rounds r JOIN executions e ON e.id=r.execution_id"
                               f" WHERE {VALID} AND r.condition_key=? AND e.id=? ORDER BY r.id", key, int(eid))
    return store.rows(con, f"SELECT r.*, e.scratch FROM rounds r JOIN executions e ON e.id=r.execution_id"
                           f" WHERE {VALID} AND r.condition_key=? AND e.scratch=0 ORDER BY r.id", key)


def _metric_order(keys, docs):
    """Group order = first appearance of the group in metrics.json; inside a group, documented keys first."""
    group_rank = {}
    for d in docs.values():
        group_rank.setdefault(d.get("group", "Other"), len(group_rank))
    listed = {k: i for i, k in enumerate(docs)}

    def rank(k):
        g = metric_doc(k, docs).get("group", "Other")
        return (group_rank.get(g, len(group_rank)), g, listed.get(k, len(listed)), k)
    return sorted(keys, key=rank)


def metric_doc(key, docs=None):
    docs = docs if docs is not None else catalog.metrics_doc()
    if key in docs:
        return docs[key]
    for k, d in docs.items():
        if k.endswith("*") and key.startswith(k[:-1]):
            d = dict(d)
            d["label"] = key
            return d
    return {"label": key, "group": "Other", "unit": "", "description": "No description yet."}


def build(con, specs, ref=None):
    """Comparison data: columns (with stats per metric) and settings rows."""
    docs = catalog.metrics_doc()
    columns = []
    for spec in specs:
        rounds = _rounds_for(con, spec)
        if not rounds:
            columns.append({"spec": spec, "missing": True, "label": spec, "n": 0, "stats": {}, "settings": {}})
            continue
        cond = json.loads(rounds[0]["condition"])
        ids = [r["id"] for r in rounds]
        q = ",".join("?" * len(ids))
        values = {}
        for row in store.rows(con, f"SELECT key, value FROM round_metrics WHERE round_id IN ({q}) ORDER BY round_id", *ids):
            values.setdefault(row["key"], []).append(row["value"])
        stats = {k: stats_lib.mean_ci(v) for k, v in values.items() if v}
        for k, v in values.items():
            stats[k]["values"] = v
        settings = {}
        for row in store.rows(con, f"SELECT name, value FROM round_settings WHERE round_id IN ({q})", *ids):
            settings.setdefault(row["name"], set()).add(row["value"])
        columns.append({"spec": spec, "missing": False, "label": label(cond, streams_of(con, rounds[0]["condition_key"] if "condition_key" in rounds[0].keys() else spec)), "cond": cond, "n": len(ids),
                        "rounds": [{"id": r["id"], "exec": r["execution_id"], "seq": r["seq"], "arm": r["arm_label"]}
                                   for r in rounds],
                        "scratch": any(r["scratch"] for r in rounds), "stats": stats,
                        "settings": {k: (next(iter(v)) if len(v) == 1 else "varies") for k, v in settings.items()}})

    keys = set()
    for c in columns:
        keys.update(c["stats"])
    metrics = _metric_order(keys, docs)

    refcol = next((c for c in columns if c["spec"] == ref and not c["missing"]), None)
    for c in columns:
        c["delta"] = {}
        if not refcol or c is refcol:
            continue
        for k, st in c["stats"].items():
            r = refcol["stats"].get(k)
            if not r or r["mean"] is None or st["mean"] is None:
                continue
            unit = metric_doc(k, docs).get("unit", "")
            if unit == "%":
                c["delta"][k] = {"value": st["mean"] - r["mean"], "unit": "pp"}
            elif r["mean"]:
                c["delta"][k] = {"value": 100.0 * (st["mean"] - r["mean"]) / abs(r["mean"]), "unit": "%"}

    # Settings rows: the curated list plus every setting whose value differs between columns
    sdocs = catalog.settings_doc()
    names = [n for n in sdocs if any(n in c["settings"] for c in columns)]
    all_names = set()
    for c in columns:
        all_names.update(c["settings"])
    live = [c for c in columns if not c["missing"]]
    for n in sorted(all_names - set(names) - NOISE_SETTINGS):
        vals = {c["settings"].get(n) for c in live}
        if len(vals) > 1 or "varies" in vals:
            names.append(n)
    differ = {n for n in names if len({c["settings"].get(n) for c in live}) > 1
              or any(c["settings"].get(n) == "varies" for c in live)}
    workloads = {c["cond"]["workload"] for c in live}
    return {"columns": columns, "metrics": metrics, "settings": names, "settings_differ": differ,
            "ref": refcol["spec"] if refcol else None,
            "mixed_workloads": len(workloads) > 1, "docs": {k: metric_doc(k, docs) for k in metrics},
            "settings_docs": sdocs}


def fmt(v, digits=None):
    if v is None:
        return "—"
    a = abs(v)
    if digits is None:
        digits = 0 if a >= 1000 else 2 if a >= 1 else 4
    s = f"{v:,.{digits}f}"
    return s


def text_table(data, metrics_filter=None):
    """Plain-text table for the CLI (few tokens)."""
    cols = [c for c in data["columns"] if not c["missing"]]
    lines = []
    for i, c in enumerate(cols, 1):
        lines.append(f"[{i}] {c['spec']}  n={c['n']}  {c['label']}")
    if data["mixed_workloads"]:
        lines.append("WARNING: columns use different workloads")
    lines.append("")
    keys = [k for k in data["metrics"] if not metrics_filter or any(re.search(f, k) for f in metrics_filter)]
    width = max([len(k) for k in keys] + [len(n) for n in data["settings"]] + [6])
    lines.append(" " * width + "".join(f" | [{i}] mean ± ci95" for i in range(1, len(cols) + 1)))
    for k in keys:
        cells = []
        for c in cols:
            st = c["stats"].get(k)
            if not st:
                cells.append("—")
                continue
            cell = fmt(st["mean"]) + (f" ± {fmt(st['half'])}" if st["half"] is not None else "")
            d = c["delta"].get(k)
            if d:
                cell += f" ({d['value']:+.2f}{d['unit']})"
            cells.append(cell)
        lines.append(k.ljust(width) + "".join(f" | {x}" for x in cells))
    if data["settings"]:
        lines.append("")
        for n in data["settings"]:
            lines.append(n.ljust(width) + "".join(f" | {c['settings'].get(n, '—')}" for c in cols))
    return "\n".join(lines)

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

from . import catalog, charts, stats_lib, store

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


def _pair(d, hits, reads):
    d[0] += hits or 0
    d[1] += reads or 0


def statio_tables(round_dirs):
    """Per-table and per-index buffer counts, summed over the saved pg_statio_stats.json of the rounds.

    Only tables and indexes with accesses (hits + reads > 0) are returned. Read-only: nothing is collected.
    """
    agg = {}
    for rdir in round_dirs:
        path = os.path.join(rdir, "pg_statio_stats.json") if rdir else None
        if not path or not os.path.exists(path):
            continue
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
        for t in data.get("pg_statio_user_tables", []):
            e = agg.setdefault(t["relname"], {"heap": [0, 0], "idx": [0, 0], "toast": [0, 0], "tidx": [0, 0], "indexes": {}})
            _pair(e["heap"], t.get("heap_blks_hit"), t.get("heap_blks_read"))
            _pair(e["idx"], t.get("idx_blks_hit"), t.get("idx_blks_read"))
            _pair(e["toast"], t.get("toast_blks_hit"), t.get("toast_blks_read"))
            _pair(e["tidx"], t.get("tidx_blks_hit"), t.get("tidx_blks_read"))
        for ix in data.get("pg_statio_user_indexes", []):
            e = agg.setdefault(ix["relname"], {"heap": [0, 0], "idx": [0, 0], "toast": [0, 0], "tidx": [0, 0], "indexes": {}})
            _pair(e["indexes"].setdefault(ix["indexrelname"], [0, 0]), ix.get("idx_blks_hit"), ix.get("idx_blks_read"))
    out = []
    for name in sorted(agg):
        e = agg[name]
        total_hits = sum(e[k][0] for k in ("heap", "idx", "toast", "tidx"))
        total_reads = sum(e[k][1] for k in ("heap", "idx", "toast", "tidx"))
        if total_hits + total_reads <= 0:
            continue
        idx_sum = e["idx"]
        indexes = [{"name": n, "hits": h, "reads": r} for n, (h, r) in sorted(e["indexes"].items()) if h + r > 0]
        out.append({"name": name, "total": total_hits + total_reads,
                    "hit_pct": 100.0 * total_hits / (total_hits + total_reads),
                    "heap": _row(e["heap"]), "idx": _row(idx_sum), "toast": _row(e["toast"]), "tidx": _row(e["tidx"]),
                    "has_toast": e["toast"][0] + e["toast"][1] > 0, "has_tidx": e["tidx"][0] + e["tidx"][1] > 0,
                    "indexes": [dict(ix, pct=_pct(ix["hits"], ix["reads"])) for ix in indexes]})
    return out


def _pct(h, r):
    return 100.0 * h / (h + r) if h + r else None


def _row(pair):
    return {"hits": pair[0], "reads": pair[1], "pct": _pct(pair[0], pair[1])}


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


def _chart_rows(columns):
    """Charts for /compare: one row per panel, one cell per column. Every row uses one shared scale
    (max over all columns), so the cells compare directly. Colours are fixed per round."""
    color_of, legend = {}, []
    for c in columns:
        for rid, label, _ in c.get("round_series", []):
            if rid not in color_of:
                color_of[rid] = charts.COLORS[len(color_of) % len(charts.COLORS)]
                legend.append({"id": rid, "label": label, "color": color_of[rid]})
    rows = []
    for key, title, unit in charts.PANELS:
        lines_by_col = []
        for c in columns:
            lines = [(rid, label, ser[key], color_of[rid]) for rid, label, ser in c.get("round_series", []) if ser.get(key)]
            lines_by_col.append((c, lines))
        all_lines = [ln for _, lines in lines_by_col for ln in lines]
        scale = charts.scale_of(all_lines) if all_lines else None
        cells = []
        for c, lines in lines_by_col:
            cells.append(charts.svg_panel(lines, unit, scale) if lines else "")
        rows.append({"key": key, "title": title, "unit": unit, "cells": cells})
    return {"rows": rows, "legend": legend}


def build(con, specs, ref=None, lang="en"):
    """Comparison data: columns (with stats per metric) and settings rows."""
    docs = catalog.metrics_doc(lang)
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
                        "tables": statio_tables([r["dir"] for r in rounds]),
                        "round_series": [(r["id"], f"exec #{r['execution_id']} · r{r['seq']} · {r['arm_label']}",
                                          charts.series_for(r["dir"], r["workload"])) for r in rounds],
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
    sdocs = catalog.settings_doc(lang)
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
    charts_block = _chart_rows(columns)
    for c in columns:
        c.pop("round_series", None)
    return {"columns": columns, "chart_rows": charts_block["rows"], "chart_legend": charts_block["legend"], "metrics": metrics, "settings": names, "settings_differ": differ,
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

"""Turns the files of one round into flat metrics, recorded settings and a condition key.

Inputs (written by scripts/start.sh, benchmark.sh and save.sh):
  *.summary.json          BenchBase summary
  pg_shared_stats.json    pg_stat_io, checkpointer, wal, bgwriter, database (read at the end; reset at the start)
  pg_statio_stats.json    pg_statio_user_tables / _indexes
  pg_cpu_before/after.json  CPU ticks of all postgres processes
  vmstat.log              5 s samples during BenchBase
  pbm_stats.txt           PBM counters (only when the PBM is on)
  settings.tsv            every pg_settings row (name, value with unit, source) right after start
  start.json              target, commit, frozen version params, runbook params, common conf, CPUs
  workload.xml            BenchBase config actually used
"""
import glob
import hashlib
import json
import os
import re

from . import paths, store

IO_FIELDS = ("reads", "read_bytes", "read_time", "writes", "write_bytes", "write_time", "writebacks",
             "extends", "hits", "evictions", "reuses", "fsyncs", "fsync_time")
BLOCK = 8192


class IngestError(Exception):
    pass


def _json(path):
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def _one(round_dir, pattern):
    files = glob.glob(os.path.join(round_dir, pattern))
    if len(files) != 1:
        raise IngestError(f"expected one {pattern} in {round_dir}, found {len(files)}")
    return files[0]


def _num(v):
    if isinstance(v, bool) or v is None:
        return None
    if isinstance(v, (int, float)):
        return float(v)
    return None


def _sum(rows, key):
    return float(sum((r.get(key) or 0) for r in rows))


def benchbase_metrics(round_dir):
    s = _json(_one(round_dir, "*.summary.json"))
    lat = s.get("Latency Distribution", {})
    # The author's BenchBase writes "Benchmark Runtime" and no "Measured Requests": take the
    # runtime from the summary, and count the requests in raw.csv (one row per request, no warm-up).
    runtime_ns = s.get("Elapsed Time (nanoseconds)", s.get("Benchmark Runtime (nanoseconds)")) or 0
    requests = s.get("Measured Requests")
    if requests is None:
        with open(_one(round_dir, "*.raw.csv"), encoding="utf-8") as f:
            requests = sum(1 for _ in f) - 1
    m = {
        "bb.throughput": s.get("Throughput (requests/second)"),
        "bb.goodput": s.get("Goodput (requests/second)"),
        "bb.requests": requests,
        "bb.elapsed_s": runtime_ns / 1e9,
    }
    for key, name in (("avg", "Average"), ("p50", "Median"), ("p95", "95th Percentile"),
                      ("p99", "99th Percentile"), ("max", "Maximum")):
        v = lat.get(f"{name} Latency (microseconds)")
        m[f"bb.lat_{key}_ms"] = v / 1000 if v is not None else None
    return m


def pg_metrics(round_dir, requests):
    shared = _json(os.path.join(round_dir, "pg_shared_stats.json"))
    m = {}
    db = (shared.get("pg_stat_database") or [{}])[0]
    for k, v in db.items():
        if k not in ("datid", "numbackends") and _num(v) is not None:
            m[f"db.{k}"] = _num(v)
    blocks = (db.get("blks_hit") or 0) + (db.get("blks_read") or 0)
    m["db.hit_pct"] = 100.0 * db.get("blks_hit", 0) / blocks if blocks else None
    xacts = (db.get("xact_commit") or 0) + (db.get("xact_rollback") or 0)
    m["db.rollback_pct"] = 100.0 * (db.get("xact_rollback") or 0) / xacts if xacts else None
    for view, prefix in (("pg_stat_bgwriter", "bgw"), ("pg_stat_checkpointer", "ckpt"), ("pg_stat_wal", "wal")):
        row = (shared.get(view) or [{}])[0]
        for k, v in row.items():
            if _num(v) is not None:
                m[f"{prefix}.{k}"] = _num(v)

    io = shared.get("pg_stat_io") or []
    rel = [r for r in io if r.get("object") == "relation"]
    groups = {
        "io.rel": rel,
        "io.client": [r for r in rel if r.get("backend_type") == "client backend" and r.get("context") == "normal"],
        "io.bgwriter": [r for r in rel if r.get("backend_type") == "background writer"],
        "io.checkpointer": [r for r in rel if r.get("backend_type") == "checkpointer"],
        "io.ioworker": [r for r in rel if r.get("backend_type") == "io worker"],
        "io.autovacuum": [r for r in rel if r.get("backend_type") == "autovacuum worker"],
        "io.wal": [r for r in io if r.get("object") == "wal"],
        "io.temp": [r for r in io if r.get("object") == "temp relation"],
    }
    for ctx in ("normal", "bulkread", "bulkwrite", "vacuum"):
        groups[f"io.ctx_{ctx}"] = [r for r in rel if r.get("context") == ctx]
    for g, rows in groups.items():
        for f in IO_FIELDS:
            m[f"{g}.{f}"] = _sum(rows, f)
    reads, hits = m["io.rel.reads"], m["io.rel.hits"]
    m["io.rel.blocks_read"] = m["io.rel.read_bytes"] / BLOCK
    m["io.rel.blocks_written"] = m["io.rel.write_bytes"] / BLOCK
    m["io.rel.hit_pct"] = 100.0 * hits / (hits + reads) if (hits + reads) else None

    statio = _json(os.path.join(round_dir, "pg_statio_stats.json"))
    tables = statio.get("pg_statio_user_tables") or []
    hh, hr = _sum(tables, "heap_blks_hit"), _sum(tables, "heap_blks_read")
    ih, ir = _sum(tables, "idx_blks_hit"), _sum(tables, "idx_blks_read")
    m.update({"statio.heap_blks_hit": hh, "statio.heap_blks_read": hr,
              "statio.idx_blks_hit": ih, "statio.idx_blks_read": ir,
              "statio.heap_hit_pct": 100.0 * hh / (hh + hr) if hh + hr else None,
              "statio.idx_hit_pct": 100.0 * ih / (ih + ir) if ih + ir else None,
              "statio.hit_pct": 100.0 * (hh + ih) / (hh + hr + ih + ir) if hh + hr + ih + ir else None})

    before, after = os.path.join(round_dir, "pg_cpu_before.json"), os.path.join(round_dir, "pg_cpu_after.json")
    if os.path.exists(before) and os.path.exists(after):
        b, a = _json(before), _json(after)
        m["cpu.pg_s"] = (a["ticks"] - b["ticks"]) / a["clk_tck"]
        m["cpu.pg_cores"] = m["cpu.pg_s"] / (a["t"] - b["t"]) if a["t"] > b["t"] else None

    if requests:
        m["req.blocks_read"] = m["io.rel.blocks_read"] / requests
        m["req.reads"] = m["io.rel.reads"] / requests
        m["req.writes_client"] = m["io.client.writes"] / requests
        m["req.writes_all"] = m["io.rel.writes"] / requests
        m["req.evictions"] = m["io.rel.evictions"] / requests
        if m.get("cpu.pg_s") is not None:
            m["req.cpu_us"] = m["cpu.pg_s"] * 1e6 / requests
    return m


def vmstat_metrics(round_dir):
    path = os.path.join(round_dir, "vmstat.log")
    if not os.path.exists(path):
        return {}
    header, samples = None, []
    with open(path, encoding="utf-8", errors="replace") as f:
        for line in f:
            parts = line.split()
            if "us" in parts and "sy" in parts:
                header = parts
            elif header and parts and all(p.lstrip("-").isdigit() for p in parts) and len(parts) == len(header):
                samples.append(dict(zip(header, map(int, parts))))
    samples = samples[1:]  # the first line is the average since boot
    if not samples:
        return {}
    return {f"vm.{k}": sum(s[k] for s in samples) / len(samples) for k in ("us", "sy", "id", "wa") if k in header}


def pbm_metrics(round_dir):
    path = os.path.join(round_dir, "pbm_stats.txt")
    if not os.path.exists(path):
        return {}
    m, section = {}, None
    with open(path, encoding="utf-8") as f:
        for line in f:
            line = line.rstrip("\n")
            if line.startswith("#"):
                section = line
                continue
            if section == "# pbm_stats()" and "\t" in line:
                k, v = line.split("\t", 1)
                if re.match(r"^-?\d+$", v):
                    m[f"pbm.{k}"] = float(v)
            elif section == "# pbm_check_invariants()" and re.match(r"^-?\d+$", line):
                m["pbm.invariants"] = float(line)
    return m


def read_settings(round_dir):
    path = os.path.join(round_dir, "settings.tsv")
    out = {}
    if os.path.exists(path):
        with open(path, encoding="utf-8") as f:
            for line in f:
                parts = line.rstrip("\n").split("\t")
                if len(parts) >= 2:
                    out[parts[0]] = (parts[1], parts[2] if len(parts) > 2 else None)
    return out


def xml_md5(path):
    with open(path, encoding="utf-8") as f:
        text = re.sub(r"<!--.*?-->", "", f.read(), flags=re.S)
    text = re.sub(r"\s+", "", re.sub(r"localhost:\d+", "localhost:PORT", text))
    return hashlib.md5(text.encode()).hexdigest()


def condition(round_dir, workload):
    """What must be equal for two rounds to be averaged together."""
    start = _json(os.path.join(round_dir, "start.json"))
    with open(os.path.join(round_dir, "snapshot.sha256"), encoding="utf-8") as f:
        snap = {"sha256": f.read().strip()}
    cond = {
        "workload": workload,
        "target": start["target"],
        "commit": start.get("commit"),
        "version_params": start.get("version_params") or {},
        "params": start.get("params") or {},
        "common_conf": start.get("common_conf") or {},
        "cpus": start.get("cpus"),
        "snapshot_sha256": snap.get("sha256"),
        "workload_xml_md5": xml_md5(os.path.join(round_dir, "workload.xml")),
        "benchbase_jar_md5": start.get("benchbase_jar_md5"),
    }
    key = hashlib.sha1(json.dumps(cond, sort_keys=True).encode()).hexdigest()[:12]
    return key, cond


def ingest_round(con, round_id):
    r = store.one(con, "SELECT * FROM rounds WHERE id=?", round_id)
    if r is None:
        raise IngestError(f"round {round_id} not found")
    d = r["dir"]
    m = benchbase_metrics(d)
    m.update(pg_metrics(d, m.get("bb.requests")))
    m.update(vmstat_metrics(d))
    m.update(pbm_metrics(d))
    settings = read_settings(d)
    key, cond = condition(d, r["workload"])
    with open(os.path.join(d, "metrics.json"), "w", encoding="utf-8") as f:
        json.dump({"condition_key": key, "condition": cond, "metrics": m}, f, indent=1, sort_keys=True)
    con.execute("BEGIN IMMEDIATE")
    try:
        con.execute("DELETE FROM round_metrics WHERE round_id=?", (round_id,))
        con.execute("DELETE FROM round_settings WHERE round_id=?", (round_id,))
        con.executemany("INSERT INTO round_metrics(round_id, key, value) VALUES (?,?,?)",
                        [(round_id, k, v) for k, v in m.items() if v is not None])
        con.executemany("INSERT INTO round_settings(round_id, name, value, source) VALUES (?,?,?,?)",
                        [(round_id, k, v[0], v[1]) for k, v in settings.items()])
        con.execute("UPDATE rounds SET condition_key=?, condition=? WHERE id=?",
                    (key, json.dumps(cond, sort_keys=True), round_id))
        con.execute("COMMIT")
    except Exception:
        con.execute("ROLLBACK")
        raise
    return key, m

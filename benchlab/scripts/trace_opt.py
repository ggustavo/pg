#!/usr/bin/env python3
"""EXP-17 (test only): offline OPT / LRU / CLOCK on a PostgreSQL access trace.

usage: trace_opt.py <trace dir> [--buffers 327680] [--relmap FILE] [--out opt.json]

<trace dir> holds the <pid>.trc files written with pbm_debug_trace_dir (24-byte
records; a truncated last record is dropped).  --relmap lists the relNumbers
(first token of each line) of the user relations that count for the hit rate
(heap + indexes, like statio.hit_pct); without it relNumber >= 16384 is used.
The cache receives every access (catalogs included); hits are counted on user
relations.  The simulation core is trace_opt_sim.c (compiled on first use).
"""
import argparse, glob, json, os, subprocess, sys

HERE = os.path.dirname(os.path.abspath(__file__))


def build():
    src = os.path.join(HERE, "trace_opt_sim.c")
    exe = os.path.join(HERE, ".trace_opt_sim")
    if not os.path.exists(exe) or os.path.getmtime(exe) < os.path.getmtime(src):
        subprocess.run(["gcc", "-O2", "-o", exe, src], check=True)
    return exe


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("dir")
    ap.add_argument("--buffers", type=int, default=327680)
    ap.add_argument("--relmap")
    ap.add_argument("--out")
    a = ap.parse_args()
    files = sorted(glob.glob(os.path.join(a.dir, "*.trc")))
    if not files:
        sys.exit("no .trc files in " + a.dir)
    files = [f for f in files if os.path.getsize(f) >= 24]
    cmd = [build(), str(a.buffers), a.relmap or "-"] + files
    p = subprocess.run(cmd, capture_output=True, text=True)
    if p.returncode:
        sys.exit("simulation failed: " + p.stderr)
    r = {k: int(v) for k, v in (l.split("=") for l in p.stdout.split())}
    au, at = r["accesses_user"], r["accesses_total"]
    out = {
        "buffers": a.buffers,
        "files": len(files),
        "accesses_total": at,
        "accesses_user": au,
        "distinct_pages_total": r["distinct_total"],
        "distinct_pages_user": r["distinct_user"],
        "compulsory_ceiling_user": (1 - r["distinct_user"] / au) if au else None,
        "found_frac_user": r["found_user"] / au if au else None,
        "found_frac_total": r["found_total"] / at if at else None,
        "strategy_accesses_user": r["strategy_user"],
        "strategy_accesses_total": r["strategy_total"],
    }
    for pol in ("opt", "lru", "clock"):
        out[pol + "_hit_user"] = r[pol + "_hits_user"] / au if au else None
        out[pol + "_hit_total"] = r[pol + "_hits_total"] / at if at else None
    out["note"] = "clock ignores buffer-access strategies (rings); demand paging, empty cache at start"
    path = a.out or os.path.join(a.dir, "opt.json")
    with open(path, "w") as f:
        json.dump(out, f, indent=2)
    print(json.dumps(out, indent=2))


if __name__ == "__main__":
    main()

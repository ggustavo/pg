#!/usr/bin/env python3
"""EXP-18 (test only): why does the server miss pages that OPT would hit?

usage: trace_gap.py <trace dir> [--buffers 327680] [--relmap FILE] [--out DIR]

<trace dir> holds the <pid>.trc files of pbm_debug_trace_dir.  The pad byte of
each record carries the autopsy miss code (0 on a hit, or when the autopsy was
off).  The core is trace_gap.c (compiled on first use).  Writes gap.json and
gap.txt (default: <trace dir>) and prints gap.txt.  Never run it during a
measurement: it uses one core and several GB of memory.

Miss categories (user relations, server miss = found 0):
  A group     taken along with the 1 MiB group, not chosen as a victim
  B early     requested by a scan, came back before the predicted time
  B' late     requested by a scan, came back at/after the predicted time
  C no scan   no scan requested it (class "nr")
  D other     random choice / unclassified
  E1 first    no ghost, first access to the page in the trace
  E2 lost     no ghost, but the page was seen before (ghost overwritten)
  X no code   record without autopsy code
"""
import argparse, glob, json, os, subprocess, sys

HERE = os.path.dirname(os.path.abspath(__file__))
CATS = ["A group", "B early", "B' late", "C no scan", "D other",
        "E1 first read", "E2 ghost lost", "X no code"]
BUCKETS = ["first", "<1s", "1-10s", "10-60s", "60-120s", "120-240s", ">=240s"]
TB = ["<1s", "1-10s", "10-60s", ">=60s"]
RANGES = [("first", [0]), ("<1s", [1]), ("1-10s", [2]), ("10-60s", [3]),
          (">=60s", [4, 5, 6])]


def build():
    src = os.path.join(HERE, "trace_gap.c")
    exe = os.path.join(HERE, ".trace_gap")
    if not os.path.exists(exe) or os.path.getmtime(exe) < os.path.getmtime(src):
        subprocess.run(["gcc", "-O2", "-o", exe, src], check=True)
    return exe


def pct(a, b):
    return "%.1f%%" % (100.0 * a / b) if b else "-"


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("dir")
    ap.add_argument("--buffers", type=int, default=327680)
    ap.add_argument("--relmap")
    ap.add_argument("--out")
    a = ap.parse_args()
    files = [f for f in sorted(glob.glob(os.path.join(a.dir, "*.trc")))
             if os.path.getsize(f) >= 24]
    if not files:
        sys.exit("no .trc files in " + a.dir)
    p = subprocess.run([build(), str(a.buffers), a.relmap or "-"] + files,
                       capture_output=True, text=True)
    if p.returncode:
        sys.exit("simulation failed: " + p.stderr)
    S, T0, T1, T3 = {}, [], {}, {}
    for line in p.stdout.splitlines():
        f = line.split("\t")
        if f[0] == "S":
            S[f[1]] = int(f[2])
        elif f[0] == "T0":
            T0.append([int(x) for x in f[2:]])
        elif f[0] == "T1":
            T1[(int(f[1]), int(f[2]), int(f[3]))] = int(f[4])
        elif f[0] == "T3":
            T3[(int(f[1]), int(f[2]))] = int(f[3])

    def t1(c, bs, o):
        return sum(T1.get((c, b, o), 0) for b in bs)

    gain = sum(r[3] for r in T0)
    loss = sum(r[4] for r in T0)
    out = {"buffers": a.buffers, "files": len(files), **S,
           "opt_only": gain, "pbm_only": loss, "saldo": gain - loss,
           "T0_age": {}, "T1": {}, "T2": {}, "T3": {}}
    txt = []
    txt.append("accesses_user=%d server_misses=%d with_code=%d without_code=%d"
               % (S["accesses_user"], S["server_misses_user"],
                  S["misses_with_code"], S["misses_without_code"]))
    txt.append("opt_only=%d pbm_only=%d saldo=%d" % (gain, loss, gain - loss))
    txt.append("\nT0 age since previous access\taccesses\tshare\tserver_hit\topt_hit"
               "\topt_only(M)\tpbm_only(M)\tshare_of_gap")
    tot = sum(r[0] for r in T0)
    for i, r in enumerate(T0):
        acc, ph, oh, g, l = r
        txt.append("%s\t%.2fM\t%s\t%s\t%s\t%.2f\t%.2f\t%s" % (
            BUCKETS[i], acc / 1e6, pct(acc, tot), pct(ph, acc), pct(oh, acc),
            g / 1e6, l / 1e6, pct(g - l, gain - loss)))
        out["T0_age"][BUCKETS[i]] = {"accesses": acc, "server_hit": ph,
                                      "opt_hit": oh, "opt_only": g, "pbm_only": l}
    txt.append("\nT1 server misses by category x age (count; opt hits | opt misses)")
    txt.append("category\ttotal\t" + "\t".join(n for n, _ in RANGES))
    for c, name in enumerate(CATS):
        h = t1(c, range(7), 1)
        m = t1(c, range(7), 0)
        row = [name, "%d|%d" % (h, m)]
        out["T1"][name] = {}
        for rn, bs in RANGES:
            row.append("%d|%d" % (t1(c, bs, 1), t1(c, bs, 0)))
            out["T1"][name][rn] = {"opt_hit": t1(c, bs, 1), "opt_miss": t1(c, bs, 0)}
        txt.append("\t".join(row))
    txt.append("\nT2 misses that OPT avoids (server miss, OPT hit): share of each category")
    txt.append("category\tcount\tshare\t" + "\t".join(n for n, _ in RANGES))
    tot_av = sum(t1(c, range(7), 1) for c in range(len(CATS)))
    for c, name in enumerate(CATS):
        h = t1(c, range(7), 1)
        row = [name, str(h), pct(h, tot_av)]
        out["T2"][name] = {"count": h, "share": h / tot_av if tot_av else None}
        for rn, bs in RANGES:
            v = t1(c, bs, 1)
            row.append("%d (%s)" % (v, pct(v, sum(t1(k, bs, 1) for k in range(len(CATS))))))
            out["T2"][name][rn] = v
        txt.append("\t".join(row))
    txt.append("\nT3 time since eviction, misses OPT avoids with age 1-10 s")
    txt.append("category\ttotal\t" + "\t".join(TB))
    for c, name in enumerate(CATS[:-1]):
        vals = [T3.get((c, b), 0) for b in range(4)]
        txt.append("\t".join([name, str(sum(vals))] + [str(v) for v in vals]))
        out["T3"][name] = dict(zip(TB, vals))
    out["note"] = ("T3 and the categories A-E need a trace from a server with "
                   "pbm_debug_autopsy=on; X = records without code.")
    d = a.out or a.dir
    with open(os.path.join(d, "gap.json"), "w") as f:
        json.dump(out, f, indent=2)
    with open(os.path.join(d, "gap.txt"), "w") as f:
        f.write("\n".join(txt) + "\n")
    print("\n".join(txt))


if __name__ == "__main__":
    main()

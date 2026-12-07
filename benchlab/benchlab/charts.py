"""Time series of one or more rounds, read only from their saved files (nothing is collected here).

- throughput: TPC-H-like workloads (raw.csv): cumulative completed requests over time;
  other workloads (samples.csv): requests per second.
- requests/s (TPC-H): completions per 5 s bin, from raw.csv.
- PostgreSQL cores busy: from timeline.jsonl (opt-in --sampler runs only; /proc only, no database query).
- machine CPU %: from vmstat.log of older rounds (whole machine, not PostgreSQL only).
"""
import csv
import glob
import json
import os
from datetime import datetime

BIN = 5  # seconds per bin for requests/s and the timeline
PANELS = [
    ("throughput", "Throughput", "requests done (cumulative or per s)"),
    ("req_s", "Requests per second", "requests / s"),
    ("cores", "PostgreSQL CPU", "cores busy (only --sampler rounds)"),
    ("machine_cpu", "Machine CPU", "% us+sy (whole machine, vmstat)"),
]


def _one(d, pattern):
    files = sorted(glob.glob(os.path.join(d, pattern)))
    return files[0] if files else None


def _raw_finish_times(round_dir):
    path = _one(round_dir, "*.raw.csv")
    if not path:
        return None
    rows = []
    with open(path, encoding="utf-8") as f:
        for r in csv.DictReader(f):
            start = float(r["Start Time (microseconds)"])  # epoch seconds with fraction, despite the header
            lat = float(r["Latency (microseconds)"]) / 1e6
            rows.append((start, start + lat))
    if not rows:
        return None
    t0 = min(s for s, _ in rows)
    return t0, sorted(e - t0 for _, e in rows)


def _samples(round_dir):
    path = _one(round_dir, "*.samples.csv")
    if not path:
        return None
    out = []
    with open(path, encoding="utf-8") as f:
        for r in csv.DictReader(f):
            try:
                out.append((float(r["Time (seconds)"]), float(r["Throughput (requests/second)"])))
            except (ValueError, KeyError):
                continue
    return out


def _timeline(round_dir):
    path = os.path.join(round_dir, "timeline.jsonl")
    if not os.path.exists(path):
        return None
    rows = []
    with open(path, encoding="utf-8") as f:
        for line in f:
            if line.strip():
                rows.append(json.loads(line))
    return rows or None


def _vmstat(round_dir):
    path = os.path.join(round_dir, "vmstat.log")
    if not os.path.exists(path):
        return None
    out, idx = [], None
    with open(path, encoding="utf-8") as f:
        for line in f:
            parts = line.split()
            if not parts:
                continue
            if "us" in parts and "sy" in parts:
                idx = {name: i for i, name in enumerate(parts)}
                continue
            if idx and parts[0].isdigit() and len(parts) >= len(idx):
                try:
                    out.append(float(parts[idx["us"]]) + float(parts[idx["sy"]]))
                except (ValueError, IndexError):
                    pass
    return out or None


def series_for(round_dir, workload):
    """Returns {panel_key: [(t_seconds, value), ...]} for one round; missing panels are left out."""
    s = {}
    raw = _raw_finish_times(round_dir)
    if raw and workload.startswith("tpch"):
        _, ends = raw
        total = len(ends)
        end_t = ends[-1] if ends else 0
        pts = []
        t = 0
        while t <= end_t + BIN:
            done = sum(1 for e in ends if e <= t)
            pts.append((t, done))
            t += BIN
        s["throughput"] = pts
        counts = {}
        for e in ends:
            counts[int(e // BIN) * BIN] = counts.get(int(e // BIN) * BIN, 0) + 1
        s["req_s"] = [(t, counts.get(t, 0) / BIN) for t in range(0, int(end_t) + BIN, BIN)]
        s["_total"] = total
    else:
        samples = _samples(round_dir)
        if samples:
            s["throughput"] = [(t, v) for t, v in samples]
            s["req_s"] = [(t, v) for t, v in samples]
    vm = _vmstat(round_dir)
    if vm:
        s["machine_cpu"] = [(i * BIN, v) for i, v in enumerate(vm)]
    tl = _timeline(round_dir)
    if tl:
        cores = []
        for a, b in zip(tl, tl[1:]):
            dt = b["t"] - a["t"]
            if dt > 0:
                cores.append((b["t"] - tl[0]["t"], (b["ticks"] - a["ticks"]) / b["clk_tck"] / dt))
        s["cores"] = cores
    return s


def _iso(ts):
    return datetime.utcfromtimestamp(ts).isoformat()


COLORS = ["#1f77b4", "#d62728", "#2ca02c", "#9467bd", "#ff7f0e", "#17becf", "#8c564b", "#e377c2"]


def scale_of(lines):
    """Shared (x_max, y_max) over lines = [(round_id, label, pts, color)]: every column of one row uses the same axes."""
    xs = [x for _, _, pts, _ in lines for x, y in pts if y is not None]
    ys = [y for _, _, pts, _ in lines for x, y in pts if y is not None]
    return (max(xs) if xs else 1.0) or 1.0, (max(ys) if ys else 1.0) or 1.0


def svg_panel(lines, unit, scale, width=360, height=190):
    """Inline SVG, one polyline per round. lines: [(round_id, label, [(x, y)...], color)].
    Every polyline has data-round=<id>, so the page can hide it. No scripts, no external files."""
    if not lines:
        return ""
    x_max, y_max = scale
    left, right, top, bottom = 52, 8, 16, 30
    w, h = width - left - right, height - top - bottom

    def X(x):
        return left + w * x / x_max

    def Y(y):
        return top + h * (1 - y / y_max)

    parts = [f'<svg viewBox="0 0 {width} {height}" xmlns="http://www.w3.org/2000/svg" role="img">',
             f'<line x1="{left}" y1="{top + h}" x2="{left + w}" y2="{top + h}" stroke="#888"/>',
             f'<line x1="{left}" y1="{top}" x2="{left}" y2="{top + h}" stroke="#888"/>']
    for frac in (0, 0.5, 1):
        yy = top + h * (1 - frac)
        parts.append(f'<line x1="{left - 3}" y1="{yy}" x2="{left}" y2="{yy}" stroke="#888"/>')
        parts.append(f'<text x="{left - 5}" y="{yy + 4}" text-anchor="end" font-size="10">{y_max * frac:.4g}</text>')
    for k in range(0, 5):
        xv = x_max * k / 4
        parts.append(f'<text x="{X(xv):.1f}" y="{top + h + 13}" text-anchor="middle" font-size="10">{xv:.0f}</text>')
    parts.append(f'<text x="{left + w}" y="{top + h + 26}" text-anchor="end" font-size="10" fill="#555">time (s)</text>')
    parts.append(f'<text x="{left}" y="10" font-size="10" fill="#555">{unit}</text>')
    for rid, label, pts, color in lines:
        run = []
        for x, y in pts:
            if y is None:
                if len(run) > 1:
                    parts.append(f'<polyline class="ln" data-round="{rid}" fill="none" stroke="{color}" stroke-width="1.6" points="{" ".join(run)}"><title>{label}</title></polyline>')
                run = []
                continue
            run.append(f"{X(x):.1f},{Y(y):.1f}")
        if len(run) > 1:
            parts.append(f'<polyline class="ln" data-round="{rid}" fill="none" stroke="{color}" stroke-width="1.6" points="{" ".join(run)}"><title>{label}</title></polyline>')
    parts.append("</svg>")
    return "".join(parts)

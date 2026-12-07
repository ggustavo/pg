"""Time series of one or more rounds, read only from their saved files (nothing is collected here).

- throughput: requests/s. TPC-H-like workloads (raw.csv) have long queries, so each point is the number of
  queries finished in the previous WINDOW seconds divided by WINDOW. Other workloads use samples.csv.
- PostgreSQL cores busy: from timeline.jsonl (opt-in --sampler runs only; /proc only, no database query).
- machine CPU %: from vmstat.log (whole machine, not PostgreSQL only).
"""
import csv
import glob
import json
import math
import os

BIN = 5  # seconds per timeline / vmstat sample
WINDOW = 60  # seconds averaged in each TPC-H throughput point
PANELS = [  # key, title, y axis title
    ("req_s", "Throughput", "transactions / s (TPS)"),
    ("cores", "PostgreSQL CPU", "cores busy"),
    ("machine_cpu", "Machine CPU", "CPU % (us+sy)"),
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
    return out[1:] or None  # the first vmstat line is the average since boot


def series_for(round_dir, workload):
    """Returns {panel_key: [(t_seconds, value), ...]} for one round; missing panels are left out."""
    s = {}
    raw = _raw_finish_times(round_dir) if workload.startswith("tpch") else None
    if raw:
        _, ends = raw
        s["req_s"] = [(t, sum(t - WINDOW < e <= t for e in ends) / WINDOW)
                      for t in range(WINDOW, int(ends[-1]) + 1, BIN)]
    else:
        samples = _samples(round_dir)
        if samples:
            s["req_s"] = samples
    vm = _vmstat(round_dir)
    if vm:
        s["machine_cpu"] = [(i * BIN, v) for i, v in enumerate(vm, 1)]
    tl = _timeline(round_dir)
    if tl:
        cores = []
        for a, b in zip(tl, tl[1:]):
            dt = b["t"] - a["t"]
            if dt > 0:
                cores.append((b["t"] - tl[0]["t"], (b["ticks"] - a["ticks"]) / b["clk_tck"] / dt))
        s["cores"] = cores
    return s


COLORS = ["#1f77b4", "#d62728", "#2ca02c", "#9467bd", "#ff7f0e", "#17becf", "#8c564b", "#e377c2"]


def _ticks(top, steps):
    """Round tick values from 0 up to at least top (at most `steps` intervals)."""
    raw = top / steps
    mag = 10 ** math.floor(math.log10(raw))
    step = next(m * mag for m in (1, 2, 2.5, 5, 10) if m * mag >= raw)
    return [step * i for i in range(math.ceil(top / step - 1e-9) + 1)]


def scale_of(lines):
    """Shared (x_ticks, y_ticks) over lines = [(round_id, label, pts, color)]: every column of one row uses the same axes."""
    xs = [x for _, _, pts, _ in lines for x, _ in pts]
    ys = [y for _, _, pts, _ in lines for _, y in pts]
    return _ticks(max(xs, default=0) or 1, 8), _ticks(max(ys, default=0) or 1, 10)


def svg_panel(lines, unit, scale, width=352, height=280):
    """Inline SVG on a white background, one polyline per round. lines: [(round_id, label, [(x, y)...], color)].
    Every polyline has data-round=<id>, so the page can hide it. No external files."""
    if not lines:
        return ""
    xt, yt = scale
    left, right, top, bottom = 52, 14, 12, 44
    w, h = width - left - right, height - top - bottom

    def X(x):
        return left + w * x / xt[-1]

    def Y(y):
        return top + h * (1 - y / yt[-1])

    parts = [f'<svg viewBox="0 0 {width} {height}" width="{width}" height="{height}" xmlns="http://www.w3.org/2000/svg" role="img" font-size="11" fill="#222">',
             f'<rect width="{width}" height="{height}" fill="#fff"/>']
    for v in yt:
        parts.append(f'<line x1="{left}" y1="{Y(v):.1f}" x2="{left + w}" y2="{Y(v):.1f}" stroke="#e4e4e4"/>')
        parts.append(f'<text x="{left - 6}" y="{Y(v) + 4:.1f}" text-anchor="end">{v:g}</text>')
    for v in xt:
        parts.append(f'<line x1="{X(v):.1f}" y1="{top}" x2="{X(v):.1f}" y2="{top + h}" stroke="#e4e4e4"/>')
        parts.append(f'<text x="{X(v):.1f}" y="{top + h + 16}" text-anchor="middle">{v:g}</text>')
    parts.append(f'<path d="M{left} {top}V{top + h}H{left + w}" fill="none" stroke="#444"/>')
    parts.append(f'<text x="{left + w / 2}" y="{height - 8}" text-anchor="middle">time (s)</text>')
    parts.append(f'<text transform="translate(14 {top + h / 2}) rotate(-90)" text-anchor="middle">{unit}</text>')
    for rid, label, pts, color in lines:
        points = " ".join(f"{X(x):.1f},{Y(y):.1f}" for x, y in pts)
        parts.append(f'<polyline data-round="{rid}" fill="none" stroke="{color}" stroke-width="1.8" points="{points}"><title>{label}</title></polyline>')
    parts.append("</svg>")
    return "".join(parts)

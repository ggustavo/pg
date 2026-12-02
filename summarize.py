#!/usr/bin/env python3
"""Resume uma bateria: métricas por rodada, média, desvio-padrão, CV e, se pareada, a análise por par.

Uso: python3 summarize.py <pasta_da_bateria> [--out <pasta_de_saida>]

Rodadas: meta.json (lista rounds: pos, arm, dir; esquema do §3 do ORG-01). Em baterias antigas,
sem meta.json, lê rounds.tsv (workload, round, result_dir).
Grava summary.md e rounds_metrics.csv na própria bateria, ou em --out (para conferir dados
existentes sem gravar dentro deles).

Desenho pareado (meta.json: design.type = "paired", design.control = braço controle): análise
do §M.3 do EXP-08-PBM-REVIEW-2.md. Pares = blocos de duas posições (1,2), (3,4), ...; cada bloco
tem um braço de cada. d = (tratamento − controle) / controle (acerto: em pontos percentuais);
D = média dos d; s_d = desvio-padrão dos d; IC95 % = D ± 2,48·s_d (t de Student, 2 g.l.).
"""
import csv
import glob
import hashlib
import json
import os
import re
import statistics
import sys

T_CRIT = 2.48  # 4,30/√3: t de Student a 95 %, 2 graus de liberdade (3 pares), §M.3

METRICS = [
    ("throughput", "Vazão (req/s)"),
    ("elapsed_s", "Tempo medido (s)"),
    ("lat_sum_s", "Soma das latências (s)"),
    ("lat_avg_ms", "Latência média (ms)"),
    ("lat_p95_ms", "Latência p95 (ms)"),
    ("requests", "Requisições medidas"),
    ("hit_pct", "Acerto no cache (%)"),
    ("reads_normal", "Leituras normal (client backend)"),
    ("reads_all", "Leituras de relação (total)"),
    ("writes_backend", "Escritas normal (client backend)"),
    ("writes_all", "Escritas de relação (total)"),
]

# Análise pareada: (chave, rótulo, tipo, piso). rel = variação relativa; abs = pontos percentuais
PAIRED_METRICS = [
    ("thr", "Vazão (req/s)", "rel", 0.05),
    ("p95", "p95 (ms)", "rel", 0.07),
    ("hit", "Acerto (%)", "abs", 0.2),
    ("rel", "Leituras de relação/req", "rel", 0.05),
    ("wb", "Escritas de backend/req", "rel", 0.10),
    ("wa", "Escritas totais/req", "rel", None),
    ("cpu", "CPU PostgreSQL/req (µs)", "rel", 0.05),
]


def load(pattern):
    files = glob.glob(pattern)
    if len(files) != 1:
        sys.exit(f"Error: expected one file for {pattern}, found {len(files)}")
    with open(files[0], encoding="utf-8") as f:
        return json.load(f)


def round_metrics(result_dir):
    summary = load(os.path.join(result_dir, "*.summary.json"))
    data = load(os.path.join(result_dir, "*.metrics.json"))
    latency = summary["Latency Distribution"]
    database = data["psql_pg_stat_database"][0]
    blocks = database["blks_hit"] + database["blks_read"]
    relation = [r for r in data["pg_stat_io"] if r["object"] == "relation"]
    backend = [r for r in relation if r["backend_type"] == "client backend" and r["context"] == "normal"]

    def total(rows, key):
        return sum(r.get(key) or 0 for r in rows)

    return {
        "throughput": summary["Throughput (requests/second)"],
        "elapsed_s": summary["Elapsed Time (nanoseconds)"] / 1e9,
        "lat_sum_s": latency["Average Latency (microseconds)"] * summary["Measured Requests"] / 1e6,
        "lat_avg_ms": latency["Average Latency (microseconds)"] / 1000,
        "lat_p95_ms": latency["95th Percentile Latency (microseconds)"] / 1000,
        "requests": summary["Measured Requests"],
        "hit_pct": 100 * database["blks_hit"] / blocks if blocks else 0,
        "reads_normal": total(backend, "reads"),
        "reads_all": total(relation, "reads"),
        "writes_backend": total(backend, "writes"),
        "writes_all": total(relation, "writes"),
    }


def per_request(result_dir):
    """Valores por requisição usados na análise pareada (CPU do PostgreSQL vem de pg_cpu_*.json)."""
    m = round_metrics(result_dir)
    n = m["requests"]
    cpu = None
    before_file = os.path.join(result_dir, "pg_cpu_before.json")
    after_file = os.path.join(result_dir, "pg_cpu_after.json")
    if os.path.exists(before_file) and os.path.exists(after_file):
        with open(before_file, encoding="utf-8") as f:
            before = json.load(f)
        with open(after_file, encoding="utf-8") as f:
            after = json.load(f)
        cpu = (after["ticks"] - before["ticks"]) / after["clk_tck"] * 1e6 / n
    return {
        "thr": m["throughput"],
        "p95": m["lat_p95_ms"],
        "hit": m["hit_pct"],
        "rel": m["reads_all"] / n,
        "wb": m["writes_backend"] / n,
        "wa": m["writes_all"] / n,
        "cpu": cpu,
    }


def extras(result_dir):
    """Colunas gerais por rodada (resumo do REVIEW-5): bgwriter e pg_stat_io por contexto; PBM só se existir."""
    with open(os.path.join(result_dir, "pg_shared_stats.json"), encoding="utf-8") as f:
        shared = json.load(f)
    bg = shared["psql_pg_stat_bgwriter"][0]
    io = {}
    for ctx in ("normal", "bulkread", "bulkwrite", "vacuum"):
        rows = [r for r in shared["pg_stat_io"] if r.get("context") == ctx]  # todos os objetos, como no REVIEW-5
        io[ctx] = {k: sum((r.get(k) or 0) for r in rows) for k in ("reads", "writes", "reuses", "evictions")}
    pbm_inv = None
    pbm_file = os.path.join(result_dir, "pbm_stats.txt")
    if os.path.exists(pbm_file):
        with open(pbm_file, encoding="utf-8") as f:
            lines = f.read().splitlines()
        if "# pbm_check_invariants()" in lines:
            pbm_inv = int(lines[lines.index("# pbm_check_invariants()") + 1])
    return {"buffers_clean": bg["buffers_clean"], "maxwritten_clean": bg["maxwritten_clean"],
            "io": io, "pbm_invariants": pbm_inv}


def config_md5(result_dir):
    """MD5 do XML da carga, sem comentários, espaços e porta (igual em todas as rodadas do mesmo workload)."""
    config_file = glob.glob(os.path.join(result_dir, "*.config.xml"))[0]
    with open(config_file, encoding="utf-8") as f:
        config = re.sub(r"<!--.*?-->", "", f.read(), flags=re.S)
    config = re.sub(r"\s+", "", re.sub(r"localhost:\d+", "localhost:PORT", config))
    return hashlib.md5(config.encode()).hexdigest()[:8]


def run_identity(result_dir):
    """O que precisa ser igual em todas as rodadas de um workload (exceto o que muda entre braços)."""
    def text(name):
        with open(os.path.join(result_dir, name), encoding="utf-8") as f:
            return f.read().strip()

    version = json.loads(text("version.json"))
    snapshot = json.loads(text("snapshot.json"))
    settings = load(os.path.join(result_dir, "*.metrics.json")).get("psql_server_settings", {})
    return {
        "commit": version.get("commit"),
        "pacote": snapshot["name"],
        "sha256 do pacote": snapshot["sha256"][:12],
        "XML da carga (md5)": config_md5(result_dir),
        "CPUs": text("cpu_affinity.txt").replace("\n", "; "),
        "parâmetros": json.dumps(settings, sort_keys=True),
    }


def load_rounds(battery):
    """Devolve (meta ou None, lista de rodadas). Cada rodada: group, pos, arm, dir."""
    meta_path = os.path.join(battery, "meta.json")
    if os.path.exists(meta_path):
        with open(meta_path, encoding="utf-8") as f:
            meta = json.load(f)
        group = meta["workload"]["benchmark"]
        rows = [
            {"group": group, "pos": r["pos"], "arm": r["arm"],
             "dir": os.path.normpath(os.path.join(battery, r["dir"]))}
            for r in meta["rounds"] if r.get("status", "ok") == "ok"
        ]
        return meta, rows
    # Formato antigo (sem meta.json): rounds.tsv
    with open(os.path.join(battery, "rounds.tsv"), encoding="utf-8") as f:
        legacy = list(csv.DictReader(f, delimiter="\t"))
    rows, count = [], {}
    for r in legacy:
        count[r["workload"]] = count.get(r["workload"], 0) + 1
        rows.append({"group": r["workload"], "pos": count[r["workload"]], "arm": None,
                     "dir": r["result_dir"]})
    return None, rows


def fmt(value):
    # sem separador de milhar, para não confundir vírgula e ponto
    if abs(value) >= 1000 or value == int(value):
        return f"{value:.0f}"
    return f"{value:.3f}"


def cv(xs):
    return 100 * statistics.stdev(xs) / statistics.fmean(xs)


def unit(kind):
    if kind == "abs":
        return lambda x: f"{x:+.3f} pp"
    return lambda x: f"{100 * x:+.2f}%"


def differing_keys(selected, ids, paired):
    """Chaves que mudam entre rodadas. Pareada: commit e parâmetros só precisam ser iguais dentro de cada braço."""
    diff = []
    for key in ids[0]:
        if paired and key in ("commit", "parâmetros"):
            by_arm = {}
            for r, i in zip(selected, ids):
                by_arm.setdefault(r["arm"], set()).add(i[key])
            bad = any(len(v) > 1 for v in by_arm.values())
        else:
            bad = len({i[key] for i in ids}) > 1
        if bad:
            diff.append(key)
    return diff


def comparable_text(selected, ids, paired):
    if not paired:
        items = "; ".join(f"{k} `{v}`" for k, v in ids[0].items() if k != "parâmetros")
        return "Rodadas comparáveis: " + items + "; mesmos parâmetros."
    shared = "; ".join(f"{k} `{v}`" for k, v in ids[0].items() if k not in ("commit", "parâmetros"))
    commits = {}
    for r, i in zip(selected, ids):
        commits.setdefault(r["arm"], i["commit"])
    per_arm = ", ".join(f"{arm} `{c}`" for arm, c in commits.items())
    return ("Rodadas comparáveis entre os braços: " + shared + f"; commit por braço: {per_arm}; "
            "parâmetros iguais dentro de cada braço.")


def make_pairs(selected, control):
    """Blocos (1,2), (3,4), ... Devolve ([(pos_controle, pos_tratamento)], [blocos incompletos])."""
    by_pos = {r["pos"]: r for r in selected}
    pairs, incomplete = [], []
    for first in range(1, max(by_pos) + 1, 2):
        a, b = first, first + 1
        if a not in by_pos or b not in by_pos:
            incomplete.append((a, b))
            continue
        arm_a, arm_b = by_pos[a]["arm"], by_pos[b]["arm"]
        if arm_a == arm_b:
            sys.exit(f"Error: bloco ({a},{b}) tem o mesmo braço nas duas posições ({arm_a}).")
        ctrl, treat = (a, b) if arm_a == control else (b, a)
        pairs.append((ctrl, treat))
    return pairs, incomplete


def paired_lines(selected, vals, control, treat):
    arm_of = {r["pos"]: r["arm"] for r in selected}
    pairs, incomplete = make_pairs(selected, control)
    lines = ["", "### Pares (§M.3): d = (B − A)/A, acerto em pp; D ± 2,48·s_d", ""]
    used = ", ".join(f"({c},{t})" for c, t in pairs) or "nenhum"
    lines.append(f"A = `{control}` (controle), B = `{treat}`. Pares usados: {used}."
                 + (f" Blocos incompletos (fora da análise): {incomplete}." if incomplete else ""))
    if len(pairs) < 2:
        lines.append("Pares insuficientes: são necessários 2 ou mais.")
        return lines
    if any(vals[p]["cpu"] is None for p in arm_of):
        sys.exit("Error: pg_cpu_before/after.json ausente em alguma rodada; a análise pareada precisa do CPU.")

    headers = ["Métrica"] + [f"d par {k + 1} ({c},{t})" for k, (c, t) in enumerate(pairs)] \
        + ["D", "s_d", "IC95%", "Piso", "Detectável"]
    lines += ["", "| " + " | ".join(headers) + " |", "|" + "---|" * len(headers)]
    for key, name, kind, floor in PAIRED_METRICS:
        ds = []
        for c, t in pairs:
            a, b = vals[c][key], vals[t][key]
            ds.append((b - a) if kind == "abs" else (b - a) / a)
        D = statistics.fmean(ds)
        sd = statistics.stdev(ds)
        half = T_CRIT * sd
        u = unit(kind)
        if floor is None:
            detect, fl = "—", "—"
        else:
            detect = "sim" if (((D - half > 0) or (D + half < 0)) and abs(D) > floor) else "não"
            fl = f"{floor:.2f} pp" if kind == "abs" else f"{floor * 100:.0f}%"
        lines.append(f"| {name} | " + " | ".join(u(d) for d in ds)
                     + f" | {u(D)} | {u(sd)} | [{u(D - half)} ; {u(D + half)}] | {fl} | {detect} |")

    # Validade do controle (§M.4)
    ctrl_pos = sorted(p for p in arm_of if arm_of[p] == control)
    ct = [vals[p]["thr"] for p in ctrl_pos]
    ch = [vals[p]["hit"] for p in ctrl_pos]
    cr = [vals[p]["rel"] for p in ctrl_pos]
    med_t, med_h = statistics.median(ct), statistics.median(ch)
    cv_t = cv(ct)
    contam = [p for p in ctrl_pos if vals[p]["thr"] < 0.9 * med_t or abs(vals[p]["hit"] - med_h) > 0.2]
    status = ("normal (≤5%)" if cv_t <= 5 else
              "alerta (5–10%): vazão só informativa" if cv_t <= 10 else
              "instável (>10%): parar e avisar")
    lines += ["", "### Validade do controle (§M.4)", ""]
    lines.append(f"- CV da vazão do controle ({len(ct)} rodadas): {cv_t:.2f}% → {status}.")
    lines.append(f"- Pares contaminados (controle com vazão >10% abaixo da mediana {med_t:.3f}, "
                 f"ou acerto >0,2 pp da mediana): "
                 + (", ".join(f"pos {p}" for p in contam) if contam else "nenhum") + ".")
    lines.append(f"- Acerto do controle: desvio {statistics.stdev(ch):.3f} pp; "
                 f"leituras/req do controle: CV {cv(cr):.2f}%.")

    # Consolidado por braço
    treat_pos = sorted(p for p in arm_of if arm_of[p] != control)
    lines += ["", "### Consolidado por braço (média ± desvio, CV)", "",
              f"| Métrica | Controle ({control}) | Tratamento ({treat}) |", "|---|---|---|"]
    for key, name, _kind, _floor in PAIRED_METRICS:
        def show(positions):
            xs = [vals[p][key] for p in positions]
            return f"{statistics.fmean(xs):.4f} ± {statistics.stdev(xs):.4f} (CV {cv(xs):.2f}%)"
        lines.append(f"| {name} | {show(ctrl_pos)} | {show(treat_pos)} |")
    return lines


def group_section(name, selected, paired, control, treat):
    """Devolve (linhas do markdown, linhas do csv)."""
    lines = ["", f"## {name} ({len(selected)} rodadas)", ""]
    if name.startswith("tpch"):
        lines += ["Medição: uma passada serial de 22 consultas por rodada.", ""]

    ids = [run_identity(r["dir"]) for r in selected]
    diff = differing_keys(selected, ids, paired)
    if diff:
        lines.append(f"**ATENÇÃO: rodadas não comparáveis. Mudou entre elas: {', '.join(diff)}.**")
    else:
        lines.append(comparable_text(selected, ids, paired))

    raw = {r["pos"]: round_metrics(r["dir"]) for r in selected}
    headers = [f"R{r['pos']}" + (f" ({r['arm']})" if r["arm"] else "") for r in selected]
    lines += ["", "| Métrica | " + " | ".join(headers) + " | Média | Desvio | CV |",
              "|---|" + "---|" * (len(selected) + 3)]
    for key, label in METRICS:
        series = [raw[r["pos"]][key] for r in selected]
        mean = statistics.fmean(series)
        stdev = statistics.stdev(series) if len(series) > 1 else 0
        cvs = f"{100 * stdev / mean:.2f}%" if mean else "-"
        lines.append(f"| {label} | " + " | ".join(fmt(x) for x in series)
                     + f" | {fmt(mean)} | {fmt(stdev)} | {cvs} |")

    req = {r["pos"]: per_request(r["dir"]) for r in selected}
    ext = {r["pos"]: extras(r["dir"]) for r in selected}

    def cell(value, spec):
        return "—" if value is None else format(value, spec)

    lines += ["", "### Por rodada (colunas gerais)", "",
              "| Rodada | Acerto (%) | Leit. rel./req | Escr. backend/req | Escr. totais/req | CPU µs/req "
              "| buffers_clean | maxwritten_clean | pbm_check |",
              "|---|---|---|---|---|---|---|---|---|"]
    for r in selected:
        p = r["pos"]
        q, e = req[p], ext[p]
        lines.append(f"| {headers[selected.index(r)]} | {cell(q['hit'], '.3f')} | {cell(q['rel'], '.4f')} "
                     f"| {cell(q['wb'], '.5f')} | {cell(q['wa'], '.5f')} | {cell(q['cpu'], '.1f')} "
                     f"| {e['buffers_clean']} | {e['maxwritten_clean']} | {cell(e['pbm_invariants'], 'd')} |")
    lines += ["", "### pg_stat_io por contexto (todos os objetos): reads/writes/reuses/evictions", "",
              "| Rodada | normal | bulkread | bulkwrite | vacuum |", "|---|---|---|---|---|"]
    for r in selected:
        io = ext[r["pos"]]["io"]
        f_ = lambda c: "/".join(str(io[c][k]) for k in ("reads", "writes", "reuses", "evictions"))
        lines.append(f"| {headers[selected.index(r)]} | {f_('normal')} | {f_('bulkread')} | "
                     f"{f_('bulkwrite')} | {f_('vacuum')} |")

    if paired:
        lines += paired_lines(selected, req, control, treat)
    csv_rows = []
    for r in selected:
        row = {"group": name, "pos": r["pos"], "arm": r["arm"] or "", "dir": r["dir"], **raw[r["pos"]]}
        row.update({f"req_{k}": v for k, v in req[r["pos"]].items()})
        e = ext[r["pos"]]
        row.update({"buffers_clean": e["buffers_clean"], "maxwritten_clean": e["maxwritten_clean"],
                    "pbm_invariants": e["pbm_invariants"]})
        row.update({f"io_{ctx}_{k}": v for ctx, d in e["io"].items() for k, v in d.items()})
        csv_rows.append(row)
    return lines, csv_rows


def main():
    args = sys.argv[1:]
    out_dir = None
    if "--out" in args:
        i = args.index("--out")
        if i + 1 >= len(args):
            sys.exit(__doc__)
        out_dir = args[i + 1]
        del args[i:i + 2]
    if len(args) != 1:
        sys.exit(__doc__)
    battery = os.path.normpath(args[0])

    meta, rows = load_rounds(battery)
    if not rows:
        sys.exit("Error: no rounds found in " + battery)
    design = meta.get("design", {}) if meta else {}
    paired = design.get("type") == "paired"
    control = design.get("control") if paired else None
    treat = None
    if paired:
        if control not in meta["arms"]:
            sys.exit(f"Error: braço controle '{control}' não está em arms.")
        others = [a for a in meta["arms"] if a != control]
        if len(others) != 1:
            sys.exit("Error: a análise pareada precisa de exatamente dois braços.")
        treat = others[0]

    lines = [f"# Resumo da bateria `{os.path.basename(battery)}`", ""]
    if paired:
        lines.append(f"Desenho pareado, ordem {design.get('order')}, controle A = `{control}`, "
                     f"tratamento B = `{treat}`.")
    lines.append("Sem aquecimento (decisão do usuário em 02/12): vazão, latência e contadores cobrem "
                 "a mesma medição.")

    groups = {}
    for r in rows:
        groups.setdefault(r["group"], []).append(r)
    all_csv = []
    for name, selected in groups.items():
        section, csv_rows = group_section(name, selected, paired, control, treat)
        lines += section
        all_csv += csv_rows

    target = out_dir or battery
    os.makedirs(target, exist_ok=True)
    with open(os.path.join(target, "rounds_metrics.csv"), "w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=list(all_csv[0].keys()))
        writer.writeheader()
        writer.writerows(all_csv)
    with open(os.path.join(target, "summary.md"), "w", encoding="utf-8") as f:
        f.write("\n".join(lines) + "\n")
    print("Summary written to", os.path.join(target, "summary.md"))


if __name__ == "__main__":
    main()

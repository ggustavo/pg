#!/usr/bin/env python3
"""Resume uma bateria: análise (dicionário), resumo em Markdown e CSV por rodada.

Uso: python3 summarize.py <pasta_da_bateria> [--out <pasta_de_saida>]

Rodadas: meta.json (lista rounds: pos, arm, dir; esquema do §3 do ORG-01). Em baterias antigas,
sem meta.json, lê rounds.tsv (workload, round, result_dir).
Grava summary.md e rounds_metrics.csv na própria bateria, ou em --out (para conferir dados
existentes sem gravar dentro deles).

Desenho pareado (meta.json: design.type = "paired", design.control = braço controle): análise
do §M.3 do EXP-08-PBM-REVIEW-2.md. As contas estão em stats_lib.py (uma conta só, ORG-02 O1).

Para o painel: analyze_battery(), list_batteries(), compare_groups() devolvem dados sem texto.
"""
import csv
import glob
import hashlib
import json
import os
import re
import statistics
import sys
from collections import OrderedDict

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import stats_lib as L  # noqa: E402

METRICS = [
    ("throughput", "Vazão (req/s)"),
    ("elapsed_s", "Tempo medido (s)"),
    ("lat_sum_s", "Soma das latências (s)"),
    ("lat_avg_ms", "Latência média (ms)"),
    ("lat_p95_ms", "Latência p95 (ms)"),
    ("requests", "Requisições medidas"),
    ("hit_pct", "Acerto no cache (%)"),
    ("reads_normal", "Leituras normal (client backend)"),
    ("reads_all", "Leituras de relação (total, operações)"),
    ("blocks_read_all", "Blocos lidos de relação (total)"),
    ("writes_backend", "Escritas normal (client backend)"),
    ("writes_all", "Escritas de relação (total)"),
]

# Análise pareada: (chave, rótulo, tipo, piso). rel = variação relativa; abs = pontos percentuais
PAIRED_METRICS = [
    ("thr", "Vazão (req/s)", "rel", 0.05),
    ("p95", "p95 (ms)", "rel", 0.07),
    ("hit", "Acerto (%)", "abs", 0.2),
    ("blk", "Blocos lidos/req", "rel", 0.05),
    ("rel", "Leituras de relação/req (operações)", "rel", 0.05),
    ("wb", "Escritas de backend/req", "rel", 0.10),
    ("wa", "Escritas totais/req", "rel", None),
    ("cpu", "CPU PostgreSQL/req (µs)", "rel", 0.05),
]

# Grupos montados à mão (painel): métricas por requisição e colunas gerais
GROUP_METRICS = [
    ("thr", "Vazão (req/s)"),
    ("p95", "p95 (ms)"),
    ("hit", "Acerto (%)"),
    ("blk", "Blocos lidos/req"),
    ("rel", "Leituras de relação/req (operações)"),
    ("wb", "Escritas de backend/req"),
    ("wa", "Escritas totais/req"),
    ("cpu", "CPU PostgreSQL/req (µs)"),
    ("buffers_clean", "buffers_clean"),
    ("maxwritten_clean", "maxwritten_clean"),
]


# ----------------------------------------------------------------- leitura das rodadas

def load(pattern):
    files = glob.glob(pattern)
    if len(files) != 1:
        raise ValueError(f"expected one file for {pattern}, found {len(files)}")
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
        "blocks_read_all": total(relation, "read_bytes") / 8192,
        "writes_backend": total(backend, "writes"),
        "writes_all": total(relation, "writes"),
    }


def per_request(result_dir):
    """Valores por requisição (CPU do PostgreSQL vem de pg_cpu_*.json; None se o arquivo não existe)."""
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
        "blk": m["blocks_read_all"] / n,
        "wb": m["writes_backend"] / n,
        "wa": m["writes_all"] / n,
        "cpu": cpu,
    }


def pbm_values(result_dir):
    """Contadores de pbm_stats() (pbm_stats.txt), só nas rodadas com a política ligada; senão None."""
    path = os.path.join(result_dir, "pbm_stats.txt")
    if not os.path.exists(path):
        return None
    with open(path, encoding="utf-8") as f:
        lines = f.read().splitlines()
    end = lines.index("# pbm_check_invariants()") if "# pbm_check_invariants()" in lines else len(lines)
    values = {}
    for line in lines[1:end]:
        if "\t" in line:
            name, value = line.split("\t", 1)
            if value.lstrip("-").isdigit():
                values[name] = int(value)
    return values


def extras(result_dir):
    """Colunas gerais por rodada (REVIEW-5): bgwriter, pg_stat_io por contexto e PBM, se houver."""
    with open(os.path.join(result_dir, "pg_shared_stats.json"), encoding="utf-8") as f:
        shared = json.load(f)
    bg = shared["psql_pg_stat_bgwriter"][0]
    io = {}
    for ctx in ("normal", "bulkread", "bulkwrite", "vacuum"):
        rows = [r for r in shared["pg_stat_io"] if r.get("context") == ctx]  # todos os objetos, como no REVIEW-5
        io[ctx] = {k: sum((r.get(k) or 0) for r in rows) for k in ("reads", "writes", "reuses", "evictions")}
    pbm = pbm_values(result_dir)
    pbm_inv = None
    pbm_file = os.path.join(result_dir, "pbm_stats.txt")
    if os.path.exists(pbm_file):
        with open(pbm_file, encoding="utf-8") as f:
            lines = f.read().splitlines()
        if "# pbm_check_invariants()" in lines:
            pbm_inv = int(lines[lines.index("# pbm_check_invariants()") + 1])
    return {"buffers_clean": bg["buffers_clean"], "maxwritten_clean": bg["maxwritten_clean"],
            "io": io, "pbm_invariants": pbm_inv, "pbm": pbm}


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


def read_round(result_dir):
    return {
        "raw": round_metrics(result_dir),
        "req": per_request(result_dir),
        "ext": extras(result_dir),
        "identity": run_identity(result_dir),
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


# ----------------------------------------------------------------- análise (dados, sem texto)

def analyze_pairs(rounds, control, treat, scan=False):
    arm_of = {r["pos"]: r["arm"] for r in rounds}
    req = {r["pos"]: r["req"] for r in rounds}
    pairs, incomplete = L.make_pairs(arm_of, control)
    out = {"control": control, "treat": treat, "pairs": pairs, "incomplete": incomplete,
           "enough": len(pairs) >= 2, "factor": None, "metrics": [], "validity": None, "consolidated": []}
    if len(pairs) < 2:
        return out
    if any(req[p]["cpu"] is None for p in arm_of):
        raise ValueError("pg_cpu_before/after.json ausente em alguma rodada; a análise pareada precisa do CPU")
    out["factor"] = L.pair_factor(len(pairs))
    for key, name, kind, floor in PAIRED_METRICS:
        # d = (B − A)/A: com A = 0 (ex.: nenhuma escrita de backend no controle), d não existe.
        # Esse par fica de fora da métrica e o resumo diz qual foi (EXP-08-PBM-VALIDADE, T2a rodada 4).
        ds = []
        for c, t in pairs:
            a, b = req[c][key], req[t][key]
            if kind == "abs":
                ds.append(b - a)
            elif a == 0:
                ds.append(0.0 if b == 0 else None)
            else:
                ds.append((b - a) / a)
        valid = [d for d in ds if d is not None]
        undefined = [pairs[i] for i, d in enumerate(ds) if d is None]
        if len(valid) < 2:
            ps, detect = None, None
        else:
            ps = L.pair_summary(valid)
            detect = None if floor is None else L.detectable(ps["D"], ps["half"], floor)
        out["metrics"].append({"key": key, "label": name, "kind": kind, "floor": floor, "ds": ds,
                               "undefined": undefined, **(ps or {"n": len(valid), "D": None, "sd": None,
                                                                  "half": None, "lo": None, "hi": None}),
                               "detect": detect})

    ctrl_pos = sorted(p for p in arm_of if arm_of[p] == control)
    treat_pos = sorted(p for p in arm_of if arm_of[p] != control)
    ct = [req[p]["thr"] for p in ctrl_pos]
    ch = [req[p]["hit"] for p in ctrl_pos]
    cr = [req[p]["rel"] for p in ctrl_pos]
    med_t, med_h = statistics.median(ct), statistics.median(ch)
    if scan:
        # M3: em varredura concorrente o acerto do CLOCK depende do encontro das varreduras; a medida que
        # decide é o volume lido (blocos/req), com o mesmo limite de 10 % da vazão.
        cb = [req[p]["blk"] for p in ctrl_pos]
        med_b = statistics.median(cb)
        contam = [p for p in ctrl_pos if req[p]["thr"] < 0.9 * med_t or abs(req[p]["blk"] - med_b) > 0.10 * med_b]
    else:
        med_b = None
        contam = [p for p in ctrl_pos if req[p]["thr"] < 0.9 * med_t or abs(req[p]["hit"] - med_h) > 0.2]
    out["validity"] = {"scan": scan, "median_blk": med_b, "n": len(ct), "cv_thr": L.cv_pct(ct), "median_thr": med_t, "median_hit": med_h,
                       "contaminated": contam, "hit_sd": L.sd(ch), "rel_cv": L.cv_pct(cr),
                       "ctrl_pos": ctrl_pos}
    for key, name, _kind, _floor in PAIRED_METRICS:
        c = [req[p][key] for p in ctrl_pos]
        t = [req[p][key] for p in treat_pos]
        out["consolidated"].append({
            "key": key, "label": name,
            "control": {"mean": statistics.fmean(c), "sd": L.sd(c), "cv": L.cv_pct(c)},
            "treat": {"mean": statistics.fmean(t), "sd": L.sd(t), "cv": L.cv_pct(t)},
        })
    return out


def analyze_group(name, selected, paired, control, treat):
    rounds = [{"pos": r["pos"], "arm": r["arm"], "dir": r["dir"], **read_round(r["dir"])} for r in selected]
    comp = L.comparability([(r["arm"], r["identity"]) for r in rounds], paired)
    return {"name": name, "n": len(rounds), "rounds": rounds, "comparability": comp,
            "metrics": group_metrics(rounds),
            "pairs": analyze_pairs(rounds, control, treat, scan=(name == "tpch_q1q6")) if paired else None}


def analyze_battery(battery):
    """Análise completa de uma bateria (o que o summary.md e a tela mostram)."""
    battery = os.path.normpath(battery)
    meta, rows = load_rounds(battery)
    if not rows:
        raise ValueError("no rounds found in " + battery)
    design = meta.get("design", {}) if meta else {}
    paired = design.get("type") == "paired"
    control = design.get("control") if paired else None
    treat = None
    if paired:
        if control not in meta["arms"]:
            raise ValueError(f"braço controle '{control}' não está em arms")
        others = [a for a in meta["arms"] if a != control]
        if len(others) != 1:
            raise ValueError("a análise pareada precisa de exatamente dois braços")
        treat = others[0]
    groups = OrderedDict()
    for r in rows:
        groups.setdefault(r["group"], []).append(r)
    return {
        "battery": os.path.basename(battery),
        "path": battery,
        "meta": meta,
        "paired": paired,
        "control": control,
        "treat": treat,
        "order": design.get("order"),
        "groups": [analyze_group(name, sel, paired, control, treat) for name, sel in groups.items()],
    }


# ----------------------------------------------------------------- texto (summary.md)

def fmt(value):
    # sem separador de milhar, para não confundir vírgula e ponto
    if abs(value) >= 1000 or value == int(value):
        return f"{value:.0f}"
    return f"{value:.3f}"


def unit(kind):
    if kind == "abs":
        return lambda x: f"{x:+.3f} pp"
    return lambda x: f"{100 * x:+.2f}%"


def comparable_text(comp, paired):
    first = comp["first"]
    if not paired:
        items = "; ".join(f"{k} `{v}`" for k, v in first.items() if k != "parâmetros")
        return "Rodadas comparáveis: " + items + "; mesmos parâmetros."
    shared = "; ".join(f"{k} `{v}`" for k, v in first.items() if k not in ("commit", "parâmetros"))
    per_arm = ", ".join(f"{arm} `{c}`" for arm, c in comp["commits"].items())
    return ("Rodadas comparáveis entre os braços: " + shared + f"; commit por braço: {per_arm}; "
            "parâmetros iguais dentro de cada braço.")


def render_pairs(p):
    lines = ["", f"### Pares (§M.3): d = (B − A)/A, acerto em pp; D ± {str(p['factor']).replace('.', ',')}·s_d", ""]
    used = ", ".join(f"({c},{t})" for c, t in p["pairs"]) or "nenhum"
    incomplete = [tuple(x) for x in p["incomplete"]]
    lines.append(f"A = `{p['control']}` (controle), B = `{p['treat']}`. Pares usados: {used}."
                 + (f" Blocos incompletos (fora da análise): {incomplete}." if incomplete else ""))
    if not p["enough"]:
        lines.append("Pares insuficientes: são necessários 2 ou mais.")
        return lines
    headers = ["Métrica"] + [f"d par {k + 1} ({c},{t})" for k, (c, t) in enumerate(p["pairs"])] \
        + ["D", "s_d", "IC95%", "Piso", "Detectável"]
    lines += ["", "| " + " | ".join(headers) + " |", "|" + "---|" * len(headers)]
    notes = []
    for m in p["metrics"]:
        u = unit(m["kind"])
        cell = lambda d, u=u: "—" if d is None else u(d)
        if m["floor"] is None:
            fl = "—"
        else:
            fl = f"{m['floor']:.2f} pp" if m["kind"] == "abs" else f"{m['floor'] * 100:.0f}%"
        if m["D"] is None:
            stats = "— | — | —"
            detect = "—"
        else:
            stats = f"{u(m['D'])} | {u(m['sd'])} | [{u(m['lo'])} ; {u(m['hi'])}]"
            detect = "—" if m["floor"] is None else ("sim" if m["detect"] else "não")
        lines.append(f"| {m['label']} | " + " | ".join(cell(d) for d in m["ds"])
                     + f" | {stats} | {fl} | {detect} |")
        if m["undefined"]:
            notes.append(f"{m['label']}: pares {[tuple(x) for x in m['undefined']]} com controle = 0 "
                         "(d indefinido, fora da métrica)")
    for note in notes:
        lines.append("")
        lines.append(f"Nota: {note}.")

    v = p["validity"]
    status = ("normal (≤5%)" if v["cv_thr"] <= 5 else
              "alerta (5–10%): vazão só informativa" if v["cv_thr"] <= 10 else
              "instável (>10%): parar e avisar")
    lines += ["", "### Validade do controle (§M.4)", ""]
    lines.append(f"- CV da vazão do controle ({v['n']} rodadas): {v['cv_thr']:.2f}% → {status}.")
    if v["cv_thr"] > 10:
        lines.append(f"- Nota: controle instável (CV da vazão {v['cv_thr']:.0f}%): máquina instável (§M.4); números só informativos.")
    if v.get("scan"):
        rule = f"vazão >10% abaixo da mediana {v['median_thr']:.3f}, ou blocos/req >10% fora da mediana {v['median_blk']:.0f}"
    else:
        rule = f"vazão >10% abaixo da mediana {v['median_thr']:.3f}, ou acerto >0,2 pp da mediana"
    lines.append(f"- Pares contaminados (controle com {rule}): "
                 + (", ".join(f"pos {x}" for x in v["contaminated"]) if v["contaminated"] else "nenhum") + ".")
    lines.append(f"- Acerto do controle: desvio {v['hit_sd']:.3f} pp; "
                 f"leituras/req do controle: CV {v['rel_cv']:.2f}%.")

    lines += ["", "### Consolidado por braço (média ± desvio, CV)", "",
              f"| Métrica | Controle ({p['control']}) | Tratamento ({p['treat']}) |", "|---|---|---|"]
    for c in p["consolidated"]:
        def show(s):
            return f"{s['mean']:.4f} ± {s['sd']:.4f} (CV {s['cv']:.2f}%)"
        lines.append(f"| {c['label']} | {show(c['control'])} | {show(c['treat'])} |")
    return lines


def q1q6_text(round_dir):
    """Linha de medição do tpch_q1q6 (EXP-08-PBM-VALIDADE §6.2): lida do XML que a rodada usou (S5)."""
    cfg = glob.glob(os.path.join(round_dir, "*.config.xml"))[0]
    with open(cfg, encoding="utf-8") as f:
        text = f.read()
    terminals = re.search(r"<terminals>(\d+)</terminals>", text).group(1)
    seconds = re.search(r"<time>(\d+)</time>", text).group(1)
    weights = re.search(r"<weights>([^<]*)</weights>", text).group(1).split(",")
    mix = "/".join(f"Q{i + 1}" for i, w in enumerate(weights) if w.strip() != "0")
    return f"Medição: {terminals} terminais, {seconds} s, {mix} (varreduras concorrentes)."


def render_group(g, paired):
    lines = ["", f"## {g['name']} ({g['n']} rodadas)", ""]
    if g["name"] == "tpch":
        lines += ["Medição: uma passada serial de 22 consultas por rodada.", ""]
    elif g["name"] == "tpch_q1q6":
        lines += [q1q6_text(g["rounds"][0]["dir"]), ""]
    comp = g["comparability"]
    if comp["diff"]:
        lines.append(f"**ATENÇÃO: rodadas não comparáveis. Mudou entre elas: {', '.join(comp['diff'])}.**")
    else:
        lines.append(comparable_text(comp, paired))

    rounds = g["rounds"]
    n = len(rounds)
    headers = [f"R{r['pos']}" + (f" ({r['arm']})" if r["arm"] else "") for r in rounds]
    lines += ["", "| Métrica | " + " | ".join(headers) + " | Média | Desvio | CV |",
              "|---|" + "---|" * (n + 3)]
    for key, label in METRICS:
        series = [r["raw"][key] for r in rounds]
        mean = statistics.fmean(series)
        stdev = statistics.stdev(series) if n > 1 else 0
        cvs = f"{100 * stdev / mean:.2f}%" if mean else "-"
        lines.append(f"| {label} | " + " | ".join(fmt(x) for x in series)
                     + f" | {fmt(mean)} | {fmt(stdev)} | {cvs} |")

    def cell(value, spec):
        return "—" if value is None else format(value, spec)

    lines += ["", "### Por rodada (colunas gerais)", "",
              "| Rodada | Acerto (%) | Leit. rel./req | Blocos lid./req | Escr. backend/req | Escr. totais/req | CPU µs/req "
              "| buffers_clean | maxwritten_clean | pbm_check |",
              "|---|---|---|---|---|---|---|---|---|---|"]
    for h, r in zip(headers, rounds):
        q, e = r["req"], r["ext"]
        lines.append(f"| {h} | {cell(q['hit'], '.3f')} | {cell(q['rel'], '.4f')} | {cell(q['blk'], '.1f')} "
                     f"| {cell(q['wb'], '.5f')} | {cell(q['wa'], '.5f')} | {cell(q['cpu'], '.1f')} "
                     f"| {e['buffers_clean']} | {e['maxwritten_clean']} | {cell(e['pbm_invariants'], 'd')} |")
    lines += ["", "### pg_stat_io por contexto (todos os objetos): reads/writes/reuses/evictions", "",
              "| Rodada | normal | bulkread | bulkwrite | vacuum |", "|---|---|---|---|---|"]
    for h, r in zip(headers, rounds):
        io = r["ext"]["io"]
        f_ = lambda c: "/".join(str(io[c][k]) for k in ("reads", "writes", "reuses", "evictions"))
        lines.append(f"| {h} | {f_('normal')} | {f_('bulkread')} | {f_('bulkwrite')} | {f_('vacuum')} |")

    if g["pairs"] is not None:
        lines += render_pairs(g["pairs"])
    return lines


def render_markdown(a):
    lines = [f"# Resumo da bateria `{a['battery']}`", ""]
    if a["paired"]:
        lines.append(f"Desenho pareado, ordem {a['order']}, controle A = `{a['control']}`, "
                     f"tratamento B = `{a['treat']}`.")
    lines.append("Sem aquecimento (decisão do usuário em 02/12): vazão, latência e contadores cobrem "
                 "a mesma medição.")
    for g in a["groups"]:
        lines += render_group(g, a["paired"])
    return "\n".join(lines) + "\n"


def csv_rows(a):
    rows = []
    for g in a["groups"]:
        for r in g["rounds"]:
            e = r["ext"]
            # caminho relativo à bateria (N3): o CSV não guarda caminho absoluto da máquina
            row = {"group": g["name"], "pos": r["pos"], "arm": r["arm"] or "",
                   "dir": os.path.relpath(r["dir"], a["path"]), **r["raw"]}
            row.update({f"req_{k}": v for k, v in r["req"].items()})
            row.update({"buffers_clean": e["buffers_clean"], "maxwritten_clean": e["maxwritten_clean"],
                        "pbm_invariants": e["pbm_invariants"]})
            row.update({f"io_{ctx}_{k}": v for ctx, d in e["io"].items() for k, v in d.items()})
            rows.append(row)
    return rows


# ----------------------------------------------------------------- painel: listas e grupos à mão

def list_batteries(experiments_root):
    """P1: uma linha por bateria, lida dos meta.json (não recalcula nada)."""
    out = []
    for dirpath, _dirs, files in os.walk(experiments_root):
        if "meta.json" not in files:
            continue
        try:
            with open(os.path.join(dirpath, "meta.json"), encoding="utf-8") as f:
                meta = json.load(f)
        except (OSError, ValueError):
            continue
        rel = os.path.relpath(dirpath, experiments_root)
        bench = meta.get("workload", {}).get("benchmark")
        out.append({
            "path": rel.replace(os.sep, "/"),
            "benchmark": bench,
            "scale_factor": meta.get("workload", {}).get("scale_factor"),
            "battery": meta.get("battery"),
            "experiment_id": meta.get("experiment_id"),
            "purpose": meta.get("purpose"),
            "decision": meta.get("decision"),
            "design": (meta.get("design") or {}).get("type"),
            "control": (meta.get("design") or {}).get("control"),
            "order": (meta.get("design") or {}).get("order"),
            "arms": {k: v.get("version") for k, v in meta.get("arms", {}).items()},
            "n_rounds": sum(1 for r in meta.get("rounds", []) if r.get("status", "ok") == "ok"),
            "start": min((r["start"] for r in meta.get("rounds", []) if r.get("start")), default=None),
        })
    out.sort(key=lambda b: (b["benchmark"] or "", b["scale_factor"] or 0, b["path"]))
    return out


def resolve_round(battery_dir, pos):
    """Uma rodada (bateria + posição) com o que o grupo precisa saber: benchmark, escala, braço e versão."""
    with open(os.path.join(battery_dir, "meta.json"), encoding="utf-8") as f:
        meta = json.load(f)
    for r in meta.get("rounds", []):
        if r["pos"] == pos and r.get("status", "ok") == "ok":
            arm = meta["arms"][r["arm"]]
            return {"battery": os.path.basename(battery_dir), "battery_path": battery_dir, "pos": pos,
                    "arm": r["arm"], "version": arm.get("version"), "dir": os.path.normpath(os.path.join(battery_dir, r["dir"])),
                    "benchmark": meta["workload"]["benchmark"], "scale_factor": meta["workload"]["scale_factor"],
                    "start": r.get("start")}
    raise ValueError(f"rodada {pos} não encontrada em {battery_dir}")


def flat_metrics(round_data):
    """Métricas de uma rodada com nomes únicos (inclui os contadores do PBM, se a rodada os tem)."""
    req, ext = round_data["req"], round_data["ext"]
    m = {"thr": req["thr"], "p95": req["p95"], "hit": req["hit"], "rel": req["rel"], "blk": req["blk"], "wb": req["wb"],
         "wa": req["wa"], "cpu": req["cpu"], "buffers_clean": ext["buffers_clean"],
         "maxwritten_clean": ext["maxwritten_clean"]}
    for k, v in (ext.get("pbm") or {}).items():
        m[f"pbm:{k}"] = v
    return m


def group_metrics(rounds_data):
    """Média, desvio, CV e IC95 % de cada métrica do grupo (uma lista de rodadas lidas por read_round)."""
    flats = [flat_metrics(x) for x in rounds_data]
    keys = [k for k in flats[0] if all(f.get(k) is not None for f in flats)] if flats else []
    metrics = []
    for k in keys:
        series = [f[k] for f in flats]
        metrics.append({"key": k, "label": dict(GROUP_METRICS).get(k, k), "values": series, **L.mean_ci(series)})
    return metrics


def compare_groups(spec):
    """P3: grupos à mão. spec = [{"name": str, "rounds": [{"battery": <pasta>, "pos": n}, ...]}, ...].

    Devolve, por grupo, média/desvio/CV/IC95 % e n; por par de grupos, a diferença de médias com
    IC de Welch (não pareado). Mesmo benchmark e escala em todas as rodadas (ycsb_a ≠ ycsb_b).
    """
    if len(spec) < 2:
        raise ValueError("são necessários 2 grupos ou mais")
    resolved = {}
    for g in spec:
        if not g.get("rounds"):
            raise ValueError(f"grupo '{g.get('name')}' sem rodadas")
        resolved[g["name"]] = [resolve_round(r["battery"], int(r["pos"])) for r in g["rounds"]]
    all_rounds = [r for rs in resolved.values() for r in rs]
    bench = {(r["benchmark"], r["scale_factor"]) for r in all_rounds}
    if len(bench) != 1:
        raise ValueError(f"grupos misturam benchmark/escala: {sorted(map(str, bench))}")
    data = {}
    for name, rs in resolved.items():
        data[name] = [{"round": r, **read_round(r["dir"])} for r in rs]

    warnings = []
    groups_out = []
    for name, items in data.items():
        comp = L.comparability([(x["round"]["arm"], x["identity"]) for x in items], paired=False)
        metrics = group_metrics(items)
        if comp["diff"]:
            warnings.append(f"grupo '{name}': rodadas não comparáveis, mudou entre elas: {', '.join(comp['diff'])}")
        groups_out.append({"name": name, "n": len(items), "comparable": comp["comparable"],
                           "diff": comp["diff"], "commits": comp["commits"], "identity": comp["first"],
                           "rounds": [{"battery": x["round"]["battery"], "pos": x["round"]["pos"],
                                       "arm": x["round"]["arm"], "version": x["round"]["version"],
                                       "start": x["round"]["start"]} for x in items],
                           "metrics": metrics})

    comparisons = []
    names = [g["name"] for g in groups_out]
    for i in range(len(groups_out)):
        for j in range(i + 1, len(groups_out)):
            ga, gb = groups_out[i], groups_out[j]
            ia, ib = data[ga["name"]][0]["identity"], data[gb["name"]][0]["identity"]
            cross = [k for k in ia if k in ("pacote", "sha256 do pacote", "XML da carga (md5)", "CPUs") and ia[k] != ib[k]]
            versions = [k for k in ("commit", "parâmetros") if ia[k] != ib[k]]
            if cross:
                warnings.append(f"'{ga['name']}' × '{gb['name']}': dados diferentes ({', '.join(cross)}): não comparar")
            if versions:
                warnings.append(f"'{ga['name']}' × '{gb['name']}': versões diferentes ({', '.join(versions)}), "
                                "a diferença é entre versões")
            fa = {m["key"]: m for m in ga["metrics"]}
            fb = {m["key"]: m for m in gb["metrics"]}
            rows = []
            for k in fa:
                if k not in fb:
                    continue
                if ga["n"] < 2 or gb["n"] < 2:
                    rows.append({"key": k, "label": fa[k]["label"], "diff": None, "lo": None, "hi": None,
                                 "df": None, "significant": None, "reason": "precisa de 2 rodadas em cada grupo"})
                    continue
                w = L.welch([float(x) for x in fa[k]["values"]], [float(x) for x in fb[k]["values"]])
                rel = (100.0 * w["diff"] / w["mean_a"]) if w["mean_a"] else None
                rows.append({"key": k, "label": fa[k]["label"], "diff": w["diff"], "lo": w["lo"], "hi": w["hi"],
                             "df": w["df"], "rel_pct": rel,
                             "significant": (w["lo"] > 0) or (w["hi"] < 0), "reason": None})
            comparable = not cross and ga["comparable"] and gb["comparable"]
            comparisons.append({"a": ga["name"], "b": gb["name"], "paired": False, "comparable": comparable,
                                "versoes": versions, "dados": cross,
                                "aviso": "não pareado: comparação grosseira", "metrics": rows})
    if any(not g["comparable"] for g in groups_out):
        warnings.append("há grupo com rodadas não comparáveis: a comparação não vale")
    return {"benchmark": all_rounds[0]["benchmark"], "scale_factor": all_rounds[0]["scale_factor"],
            "groups": groups_out, "comparisons": comparisons, "warnings": warnings,
            "names": names}


# ----------------------------------------------------------------- CLI (summary.md, rounds_metrics.csv)

def write_outputs(battery, out_dir=None):
    a = analyze_battery(battery)
    target = out_dir or battery
    os.makedirs(target, exist_ok=True)
    rows = csv_rows(a)
    with open(os.path.join(target, "rounds_metrics.csv"), "w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=list(rows[0].keys()))
        writer.writeheader()
        writer.writerows(rows)
    with open(os.path.join(target, "summary.md"), "w", encoding="utf-8") as f:
        f.write(render_markdown(a))
    return os.path.join(target, "summary.md")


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
    try:
        path = write_outputs(os.path.normpath(args[0]), out_dir)
    except (ValueError, KeyError) as e:
        sys.exit(f"Error: {e}")
    print("Summary written to", path)


if __name__ == "__main__":
    main()

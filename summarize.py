#!/usr/bin/env python3
"""Resume uma bateria: métricas por rodada, média, desvio-padrão e coeficiente de variação.

Uso: python3 summarize.py <pasta_da_bateria>   (gera summary.md e rounds_metrics.csv)
"""
import csv
import glob
import hashlib
import json
import os
import re
import statistics
import sys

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


def run_identity(result_dir):
    """O que precisa ser igual em todas as rodadas de um workload."""
    def text(name):
        with open(os.path.join(result_dir, name), encoding="utf-8") as f:
            return f.read().strip()

    version = json.loads(text("version.json"))
    snapshot = json.loads(text("snapshot.json"))
    settings = load(os.path.join(result_dir, "*.metrics.json")).get("psql_server_settings", {})
    config_file = glob.glob(os.path.join(result_dir, "*.config.xml"))[0]
    with open(config_file, encoding="utf-8") as f:
        config = re.sub(r"<!--.*?-->", "", f.read(), flags=re.S)
    config = re.sub(r"\s+", "", re.sub(r"localhost:\d+", "localhost:PORT", config))
    return {
        "commit": version.get("commit"),
        "pacote": snapshot["name"],
        "sha256 do pacote": snapshot["sha256"][:12],
        "XML da carga (md5)": hashlib.md5(config.encode()).hexdigest()[:8],
        "CPUs": text("cpu_affinity.txt").replace("\n", "; "),
        "parâmetros": json.dumps(settings, sort_keys=True),
    }


def fmt(value):
    # sem separador de milhar, para não confundir vírgula e ponto
    if abs(value) >= 1000 or value == int(value):
        return f"{value:.0f}"
    return f"{value:.3f}"


def main():
    if len(sys.argv) != 2:
        sys.exit(__doc__)
    battery = sys.argv[1]
    with open(os.path.join(battery, "rounds.tsv"), encoding="utf-8") as f:
        rounds = list(csv.DictReader(f, delimiter="\t"))
    if not rounds:
        sys.exit("Error: no rounds in rounds.tsv")

    lines = [f"# Resumo da bateria `{os.path.basename(os.path.normpath(battery))}`", "",
             "Aquecimento fora das contas. Os contadores de leitura e escrita incluem os 60 s de aquecimento"
             " interno do YCSB e do TPC-C; vazão e latência são só do período medido."]
    table_rows = []
    for workload in dict.fromkeys(r["workload"] for r in rounds):
        selected = [r for r in rounds if r["workload"] == workload]
        values = [round_metrics(r["result_dir"]) for r in selected]
        identities = [run_identity(r["result_dir"]) for r in selected]
        for r, v in zip(selected, values):
            table_rows.append({"workload": workload, "round": r["round"], "result_dir": r["result_dir"], **v})

        lines += ["", f"## {workload} ({len(selected)} rodadas)", ""]
        different = [k for k in identities[0] if any(i[k] != identities[0][k] for i in identities)]
        if different:
            lines.append(f"**ATENÇÃO: rodadas não comparáveis. Mudou entre elas: {', '.join(different)}.**")
        else:
            lines.append("Rodadas comparáveis: " + "; ".join(
                f"{k} `{v}`" for k, v in identities[0].items() if k != "parâmetros") + "; mesmos parâmetros.")
        lines += ["", "| Métrica | " + " | ".join(f"R{r['round'].replace('round', '')}" for r in selected)
                  + " | Média | Desvio | CV |",
                  "|---|" + "---|" * (len(selected) + 3)]
        for key, label in METRICS:
            series = [v[key] for v in values]
            mean = statistics.fmean(series)
            stdev = statistics.stdev(series) if len(series) > 1 else 0
            cv = f"{100 * stdev / mean:.2f}%" if mean else "-"
            lines.append(f"| {label} | " + " | ".join(fmt(x) for x in series)
                         + f" | {fmt(mean)} | {fmt(stdev)} | {cv} |")

    with open(os.path.join(battery, "rounds_metrics.csv"), "w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=list(table_rows[0].keys()))
        writer.writeheader()
        writer.writerows(table_rows)
    with open(os.path.join(battery, "summary.md"), "w", encoding="utf-8") as f:
        f.write("\n".join(lines) + "\n")
    print("Summary written to", os.path.join(battery, "summary.md"))


if __name__ == "__main__":
    main()

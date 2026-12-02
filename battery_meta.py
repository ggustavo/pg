#!/usr/bin/env python3
"""Grava o meta.json de uma bateria (esquema do §3 do ORG-01). Chamado por 5_battery.sh e 6_paired.sh.

  python3 -I battery_meta.py init <bateria> --experiment-id ID --benchmark B --scale SF
        --sample-config XML --postgres-cpus 0,1 --benchbase-cpus 2,3 --design single|paired
        [--order ABBAAB --control ARM] [--purpose TXT] [--plan CAMINHO] --arm ARM=ALVO [--arm ...]
  python3 -I battery_meta.py round <bateria> --pos N --arm ARM --dir PASTA --start ISO --end ISO
        --status ok|failed

'analysis' e 'decision' ficam vazios: o Pesquisador preenche depois da análise.
"""
import argparse
import json
import os
import re
import subprocess
import sys

PG_DIR = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, PG_DIR)
import summarize as S  # noqa: E402


def conf_values(path):
    values = {}
    if os.path.exists(path):
        with open(path, encoding="utf-8") as f:
            for line in f:
                line = line.split("#", 1)[0].strip()
                if "=" in line:
                    key, value = line.split("=", 1)
                    values[key.strip()] = value.strip()
    return values


def arm_info(target):
    if target == "base":
        commit = subprocess.run(["git", "-C", os.path.join(PG_DIR, "PG19_BASE"), "rev-parse", "HEAD"],
                                capture_output=True, text=True, check=True).stdout.strip()
        return {"version": "base", "commit": commit, "gucs": {}}
    vdir = os.path.join(PG_DIR, "versions", target)
    with open(os.path.join(vdir, "version.json"), encoding="utf-8") as f:
        version = json.load(f)
    return {"version": target, "commit": version.get("commit"),
            "gucs": conf_values(os.path.join(vdir, "version.conf"))}


def sample_values(path):
    with open(path, encoding="utf-8") as f:
        text = f.read()

    def first(tag):
        m = re.search(rf"<{tag}>\s*([^<\s]+)\s*</{tag}>", text)
        return int(m.group(1)) if m and m.group(1).isdigit() else None

    return {"terminals": first("terminals"), "time_s": first("time"), "warmup_s": first("warmup")}


def load(battery):
    with open(os.path.join(battery, "meta.json"), encoding="utf-8") as f:
        return json.load(f)


def save(battery, meta):
    with open(os.path.join(battery, "meta.json"), "w", encoding="utf-8") as f:
        json.dump(meta, f, indent=2, ensure_ascii=False)
        f.write("\n")


def cmd_init(a):
    battery = os.path.abspath(a.battery_dir)
    arms = {}
    for item in a.arm:
        name, _, target = item.partition("=")
        if not name or not target:
            sys.exit(f"Error: --arm deve ser NOME=ALVO, recebido '{item}'")
        arms[name] = arm_info(target)
    design = {"type": a.design}
    if a.design == "paired":
        if a.control not in arms or len(arms) != 2:
            sys.exit("Error: bateria pareada precisa de dois --arm e de --control entre eles.")
        design.update(order=a.order, control=a.control, method="§M do EXP-08-PBM-REVIEW-2.md")
    conf = conf_values(os.path.join(PG_DIR, "benchmark_pg.conf"))
    meta = {
        "experiment_id": a.experiment_id,
        "battery": os.path.basename(battery),
        "purpose": a.purpose,
        "plan": a.plan,
        "analysis": None,
        "decision": None,
        "design": design,
        "arms": arms,
        "workload": {"benchmark": a.benchmark,
                     "scale_factor": int(a.scale) if a.scale.isdigit() else a.scale,
                     "xml_md5": None, **sample_values(a.sample_config), "snapshot_sha256": None},
        "machine": {"postgres_cpus": a.postgres_cpus, "benchbase_cpus": a.benchbase_cpus,
                    "shared_buffers": conf.get("shared_buffers"), "debug_io_direct": conf.get("debug_io_direct")},
        "rounds": [],
        "related": [],
        "notes": [],
    }
    os.makedirs(battery, exist_ok=True)
    save(battery, meta)
    print("meta.json written:", os.path.join(battery, "meta.json"))


def cmd_round(a):
    battery = os.path.abspath(a.battery_dir)
    meta = load(battery)
    if a.arm not in meta["arms"]:
        sys.exit(f"Error: braço '{a.arm}' não está em arms.")
    rdir = os.path.abspath(a.dir)
    wl = meta["workload"]
    if a.status == "ok":
        if wl["xml_md5"] is None:
            wl["xml_md5"] = S.config_md5(rdir)
        if wl["snapshot_sha256"] is None:
            with open(os.path.join(rdir, "snapshot.json"), encoding="utf-8") as f:
                wl["snapshot_sha256"] = json.load(f)["sha256"]
    meta["rounds"].append({"pos": a.pos, "arm": a.arm, "start": a.start, "end": a.end,
                           "status": a.status, "dir": os.path.relpath(rdir, battery)})
    save(battery, meta)


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="cmd", required=True)

    init = sub.add_parser("init")
    init.add_argument("battery_dir")
    init.add_argument("--experiment-id", required=True)
    init.add_argument("--benchmark", required=True)
    init.add_argument("--scale", required=True)
    init.add_argument("--sample-config", required=True)
    init.add_argument("--postgres-cpus", required=True)
    init.add_argument("--benchbase-cpus", required=True)
    init.add_argument("--design", choices=["single", "paired"], required=True)
    init.add_argument("--order")
    init.add_argument("--control")
    init.add_argument("--purpose")
    init.add_argument("--plan")
    init.add_argument("--arm", action="append", default=[], required=True)
    init.set_defaults(func=cmd_init)

    rnd = sub.add_parser("round")
    rnd.add_argument("battery_dir")
    rnd.add_argument("--pos", type=int, required=True)
    rnd.add_argument("--arm", required=True)
    rnd.add_argument("--dir", required=True)
    rnd.add_argument("--start", required=True)
    rnd.add_argument("--end", required=True)
    rnd.add_argument("--status", choices=["ok", "failed"], required=True)
    rnd.set_defaults(func=cmd_round)

    args = parser.parse_args()
    args.func(args)


if __name__ == "__main__":
    main()

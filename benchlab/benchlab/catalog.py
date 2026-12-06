"""Catalog files: workloads, metric and setting docs, and compiled versions, and the list of scripts."""
import glob
import json
import os

from . import paths


class CatalogError(Exception):
    pass


def _load(name):
    with open(os.path.join(paths.CATALOG_DIR, name), encoding="utf-8") as f:
        return json.load(f)


def scripts():
    """[(file name, header comment)] of the shell scripts in scripts/ (their own documentation)."""
    out = []
    for path in sorted(glob.glob(os.path.join(paths.SCRIPTS_DIR, "*.sh"))):
        name = os.path.basename(path)
        if name == "lib.sh":
            continue
        doc = []
        with open(path, encoding="utf-8") as f:
            for line in f:
                if line.startswith("#!") or (not doc and (not line.strip() or line.startswith("set "))):
                    continue
                if not line.startswith("#"):
                    break
                doc.append(line[2:].rstrip())
        out.append((name, "\n".join(doc)))
    return out


def workloads():
    return {k: v for k, v in _load("workloads.json").items() if not k.startswith("_")}


def metrics_doc():
    return {k: v for k, v in _load("metrics.json").items() if not k.startswith("_")}


def settings_doc():
    return {k: v for k, v in _load("settings.json").items() if not k.startswith("_")}


def versions():
    """Compiled versions (versions/<name>/version.json), newest first, plus the baseline."""
    out = []
    for vj in glob.glob(os.path.join(paths.VERSIONS_DIR, "*", "version.json")):
        with open(vj, encoding="utf-8") as f:
            info = json.load(f)
        info["name"] = os.path.basename(os.path.dirname(vj))
        out.append(info)
    out.sort(key=lambda v: v.get("built_at", ""), reverse=True)
    return out

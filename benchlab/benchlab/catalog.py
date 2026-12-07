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


def _doc(name, section, lang):
    """Entries of a catalog file; lang="pt" replaces their texts with the ones in pt.json."""
    out = {k: v for k, v in _load(name).items() if not k.startswith("_")}
    if lang == "pt":
        for k, texts in _load("pt.json")[section].items():
            if k in out:
                out[k] = {**out[k], **texts}
    return out


def workloads(lang="en"):
    return _doc("workloads.json", "workloads", lang)


def metrics_doc(lang="en"):
    return _doc("metrics.json", "metrics", lang)


def settings_doc(lang="en"):
    return _doc("settings.json", "settings", lang)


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

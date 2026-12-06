"""Catalog files: actions, workloads, metric and setting docs, and compiled versions."""
import glob
import hashlib
import json
import os

from . import paths


class CatalogError(Exception):
    pass


def _load(name):
    with open(os.path.join(paths.CATALOG_DIR, name), encoding="utf-8") as f:
        return json.load(f)


def actions():
    """{name: {version(int): definition}}. Keys starting with '_' are comments."""
    raw = _load("actions.json")
    out = {}
    for name, versions in raw.items():
        if name.startswith("_"):
            continue
        out[name] = {int(v): d for v, d in versions.items()}
    return out


def resolve_action(ref):
    """'name' (latest version) or 'name@N' -> (name, version, definition)."""
    name, _, ver = ref.partition("@")
    acts = actions()
    if name not in acts:
        raise CatalogError(f"unknown action '{name}'. Known: {', '.join(sorted(acts))}")
    if ver:
        if not ver.isdigit() or int(ver) not in acts[name]:
            raise CatalogError(f"action '{name}' has no version {ver}. Versions: {sorted(acts[name])}")
        version = int(ver)
    else:
        version = max(acts[name])
    return name, version, acts[name][version]


def script_path(definition):
    return os.path.join(paths.ACTIONS_DIR, definition["script"])


def file_sha(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def workloads():
    return {k: v for k, v in _load("workloads.json").items() if not k.startswith("_")}


def workload(name):
    w = workloads()
    if name not in w:
        raise CatalogError(f"unknown workload '{name}'. Known: {', '.join(sorted(w))}")
    d = dict(w[name])
    d["name"] = name
    d["config_path"] = os.path.normpath(os.path.join(paths.PG_DIR, d["config"]))
    d["benchbase_path"] = os.path.normpath(os.path.join(paths.PG_DIR, d["benchbase"]))
    return d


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


def target_exists(target):
    if target == "base":
        return os.path.isdir(os.path.join(paths.PG_DIR, "PG19_BASE", "tmp_install", "bin"))
    return os.path.isfile(os.path.join(paths.VERSIONS_DIR, target, "version.json"))


def snapshot_files(name):
    base = os.path.join(paths.SNAPSHOT_DIR, name)
    return base + ".tar.zst", base + ".sha256", base + ".json"

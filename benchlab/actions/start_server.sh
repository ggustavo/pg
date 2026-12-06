#!/usr/bin/env bash
# Start the round's target with: config/benchmark_pg.conf (both ports) + version.conf (versions) + arm params (last wins).
source "$(dirname "$0")/common.sh"
round_target

EXTRA_PG_OPTS="${BL_PG_OPTS:-}" "$BL_PG_DIR/scripts/start.sh" "$BL_TARGET"

if [ -n "$VERSION_DIR" ]; then
    cp "$VERSION_DIR/version.json" "$BL_ROUND_DIR/version.json"
    COMMIT="$(py -c 'import json,sys;print(json.load(open(sys.argv[1])).get("commit",""))' "$VERSION_DIR/version.json")"
else
    COMMIT="$(git -C "$BL_PG_DIR/PG19_BASE" rev-parse HEAD)"
    printf '{"name": "base", "commit": "%s"}\n' "$COMMIT" > "$BL_ROUND_DIR/version.json"
fi
PM_PID="$(head -n 1 "$PGDATA_DIR/postmaster.pid")"
PG_AFF="$(taskset -pc "$PM_PID" | awk -F': ' '{print $2}')"
JAR_MD5="$(md5sum "$BL_BENCHBASE_DIR/benchbase.jar" | cut -c1-32)"

# Every setting as the server sees it (value with unit, source)
"${PSQL[@]}" -d postgres -At -F$'\t' -c "SELECT name, current_setting(name), source FROM pg_settings ORDER BY name" \
    > "$BL_ROUND_DIR/settings.tsv"

py - "$BL_ROUND_DIR" "$BL_TARGET" "$COMMIT" "$BL_PG_PARAMS" "$BL_PG_DIR/config/benchmark_pg.conf" "${VERSION_DIR:-}" \
     "$PG_AFF" "$BENCH_CPUS" "$JAR_MD5" "$PORT" "${BL_PG_OPTS:-}" <<'PYEOF'
import json, os, sys
rdir, target, commit, params, common_path, version_dir, pg_aff, bb_cpus, jar_md5, port, opts = sys.argv[1:]

def conf(path):
    out = {}
    if path and os.path.isfile(path):
        for line in open(path, encoding="utf-8"):
            line = line.split("#", 1)[0].strip()
            if "=" in line:
                k, v = line.split("=", 1)
                out[k.strip()] = v.strip()
    return out

params = json.loads(params)
settings = {}
for line in open(os.path.join(rdir, "settings.tsv"), encoding="utf-8"):
    p = line.rstrip("\n").split("\t")
    if len(p) == 3:
        settings[p[0]] = (p[1], p[2])
bad = [k for k in params if settings.get(k, (None, None))[1] != "command line"]
if bad:
    sys.exit(f"arm params not applied from the command line: {bad} (unknown parameter or typo?)")
info = {"target": target, "commit": commit, "port": int(port), "params": params, "pg_opts": opts,
        "common_conf": conf(common_path), "version_params": conf(os.path.join(version_dir, "version.conf")) if version_dir else {},
        "cpus": f"postgres {pg_aff}; benchbase {bb_cpus}", "benchbase_jar_md5": jar_md5}
with open(os.path.join(rdir, "start.json"), "w", encoding="utf-8") as f:
    json.dump(info, f, indent=1, sort_keys=True)
print("start.json:", json.dumps({k: info[k] for k in ("target", "params", "version_params", "cpus")}))
PYEOF

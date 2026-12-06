#!/usr/bin/env bash
# One BenchBase execution for the round. Output files go straight into the round folder.
source "$(dirname "$0")/common.sh"
round_target

XML="$BL_ROUND_DIR/workload.xml"
py - "$BL_XML_SRC" "$XML" "$PORT" "$BL_DB" "$BL_BB_OVERRIDES" <<'PYEOF'
import json, re, sys
src, dest, port, db, overrides = sys.argv[1:]
text = open(src, encoding="utf-8").read()
text = re.sub(r"<url>jdbc:postgresql://[^/]+/([^?<]+)(.*?)</url>",
              lambda m: f"<url>jdbc:postgresql://localhost:{port}/{db}{m.group(2)}</url>", text, count=1)
text = re.sub(r"<username>[^<]*</username>", "<username>postgres</username>", text, count=1)
text = re.sub(r"<password>[^<]*</password>", "<password>postgres</password>", text, count=1)
for tag, value in json.loads(overrides).items():
    pattern = re.compile(rf"<{tag}>[^<]*</{tag}>")
    if not pattern.search(text):
        sys.exit(f"override '{tag}': tag <{tag}> not found in {src}")
    text = pattern.sub(f"<{tag}>{value}</{tag}>", text, count=1)
    print(f"override {tag}={value}")
open(dest, "w", encoding="utf-8").write(text)
PYEOF

cpu_snapshot() {  # total CPU ticks of every postgres process (postmaster also counts finished backends)
    py - "$1" "$2" <<'PYEOF'
import json, os, sys, time
ticks = 0
for pid in os.listdir('/proc'):
    if not pid.isdigit():
        continue
    try:
        s = open(f'/proc/{pid}/stat').read()
    except OSError:
        continue
    if s[s.index('(') + 1:s.rindex(')')] != 'postgres':
        continue
    f = s[s.rindex(')') + 2:].split()
    cpu = int(f[11]) + int(f[12])
    if int(pid) == int(sys.argv[2]):
        cpu += int(f[13]) + int(f[14])
    ticks += cpu
json.dump({"ticks": ticks, "clk_tck": os.sysconf('SC_CLK_TCK'), "t": time.time()}, open(sys.argv[1], 'w'))
PYEOF
}

VMSTAT_PID=""
cleanup() { [ -n "$VMSTAT_PID" ] && kill "$VMSTAT_PID" 2>/dev/null || true; }
trap cleanup EXIT

PM_PID="$(head -n 1 "$PGDATA_DIR/postmaster.pid")"
vmstat 5 > "$BL_ROUND_DIR/vmstat.log" 2>&1 &
VMSTAT_PID=$!
cpu_snapshot "$BL_ROUND_DIR/pg_cpu_before.json" "$PM_PID"
echo "BenchBase: $BL_BENCHMARK in $BL_BENCHBASE_DIR on CPUs $BENCH_CPUS"
(cd "$BL_BENCHBASE_DIR" && LANG=en_US.UTF-8 taskset -c "$BENCH_CPUS" java -Duser.language=en -Duser.country=US \
    -jar benchbase.jar -b "$BL_BENCHMARK" -c "$XML" --execute=true -d "$BL_ROUND_DIR")
cpu_snapshot "$BL_ROUND_DIR/pg_cpu_after.json" "$PM_PID"

ls "$BL_ROUND_DIR"/*.summary.json >/dev/null 2>&1 || { echo "BenchBase wrote no summary.json" >&2; exit 1; }
py -c 'import json,glob,sys; s=json.load(open(glob.glob(sys.argv[1]+"/*.summary.json")[0])); print("throughput", s.get("Throughput (requests/second)"), "requests", s.get("Measured Requests"))' "$BL_ROUND_DIR"

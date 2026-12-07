#!/usr/bin/env python3
# Samples the CPU ticks of the PostgreSQL processes every N seconds, one JSON line per sample.
# Reads /proc only: no database connection and no query during the round.
# Usage: cpu_timeline.py <out.jsonl> <postmaster.pid> [interval_s]
# Same count as cpu_snapshot in benchmark.sh. Runs pinned to CPUs 2,3 (see benchmark.sh --sampler).
import json, os, signal, sys, time

out_path, pid_path = sys.argv[1:3]
interval = float(sys.argv[3]) if len(sys.argv) > 3 else 5.0
stop = False


def _stop(*_):
    global stop
    stop = True


signal.signal(signal.SIGTERM, _stop)
signal.signal(signal.SIGINT, _stop)


def pg_ticks(postmaster_pid):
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
        ticks += int(f[11]) + int(f[12]) + (int(f[13]) + int(f[14]) if pid == postmaster_pid else 0)
    return ticks


def main():
    postmaster_pid = open(pid_path).readline().strip()
    clk = os.sysconf('SC_CLK_TCK')
    next_t = time.time()
    with open(out_path, "w", encoding="utf-8") as out:
        while not stop:
            t = time.time()
            out.write(json.dumps({"t": t, "ticks": pg_ticks(postmaster_pid), "clk_tck": clk}) + "\n")
            out.flush()
            next_t += interval
            time.sleep(max(0.0, next_t - time.time()))


if __name__ == "__main__":
    main()

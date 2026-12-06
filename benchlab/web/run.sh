#!/usr/bin/env bash
# Start, stop or restart the benchlab web app (port 5050 by default), detached and off the PostgreSQL cores.
#   web/run.sh start|stop|restart|status
set -u
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ROOT="$(dirname "$HERE")"
DATA="${BENCHLAB_HOME:-$(cd "$ROOT/../.." && pwd)/benchlab-data}"
PORT="${BENCHLAB_PORT:-5050}"
PIDFILE="$DATA/web_$PORT.pid"
LOG="$DATA/web_$PORT.log"
PY="$ROOT/venv/bin/python"
mkdir -p "$DATA"

running() { [ -f "$PIDFILE" ] && kill -0 "$(cat "$PIDFILE")" 2>/dev/null; }

start() {
    if running; then echo "benchlab web already running (pid $(cat "$PIDFILE"), port $PORT)"; return 0; fi
    [ -x "$PY" ] || { echo "missing $PY: python3 -m venv venv && venv/bin/pip install -r web/requirements.txt"; exit 1; }
    BENCHLAB_PORT="$PORT" setsid nohup taskset -c 2,3 nice -n 10 "$PY" "$HERE/app.py" >> "$LOG" 2>&1 < /dev/null &
    echo $! > "$PIDFILE"
    for _ in $(seq 1 30); do
        if curl -s -o /dev/null "http://127.0.0.1:$PORT/login"; then echo "benchlab web on port $PORT (pid $(cat "$PIDFILE"))"; return 0; fi
        running || break
        sleep 0.5
    done
    echo "benchlab web did not start; last log lines:"; tail -n 20 "$LOG"; exit 1
}

stop() {
    if running; then kill "$(cat "$PIDFILE")"; for _ in $(seq 1 20); do running || break; sleep 0.25; done; fi
    rm -f "$PIDFILE"
    echo "benchlab web stopped (port $PORT)"
}

case "${1:-}" in
    start) start ;;
    stop) stop ;;
    restart) stop; start ;;
    status) if running; then echo "running (pid $(cat "$PIDFILE"), port $PORT)"; else echo "stopped"; fi ;;
    *) echo "Usage: $0 start|stop|restart|status"; exit 1 ;;
esac

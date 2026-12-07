"""benchlab web: read-only pages for runbooks, executions and result comparison (port 5050).

Login uses AUTH_EMAIL, AUTH_PASSWORD and SECRET_KEY from benchlab/.env (or pg/.env). There are no
default credentials: the app refuses to start without them.
"""
import datetime
import hmac
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
sys.dont_write_bytecode = True

from flask import Flask, abort, redirect, render_template, request, session, url_for, jsonify  # noqa: E402

from benchlab import catalog, charts, compare, paths, runbook, runner, store  # noqa: E402


def load_env(path):
    if not os.path.isfile(path):
        return
    with open(path, encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            k, v = line.split("=", 1)
            v = v.strip()
            if len(v) >= 2 and v[0] == v[-1] and v[0] in "\"'":
                v = v[1:-1]
            os.environ.setdefault(k.strip(), v)


load_env(os.path.join(paths.BENCHLAB_DIR, ".env"))
load_env(os.path.join(paths.PG_DIR, ".env"))
for var in ("AUTH_EMAIL", "AUTH_PASSWORD", "SECRET_KEY"):
    if not os.environ.get(var):
        sys.exit(f"benchlab web: {var} is not set (benchlab/.env). Refusing to start without login.")

app = Flask(__name__, template_folder=os.path.join(HERE, "templates"), static_folder=os.path.join(HERE, "static"))
app.secret_key = os.environ["SECRET_KEY"]
app.config.update(SESSION_COOKIE_HTTPONLY=True, SESSION_COOKIE_SAMESITE="Lax",
                  PERMANENT_SESSION_LIFETIME=datetime.timedelta(days=7))


@app.before_request
def require_login():
    if request.endpoint in ("login", "static"):
        return None
    if not session.get("authenticated"):
        if request.path.startswith("/api/"):
            return jsonify({"error": "unauthorized"}), 401
        return redirect(url_for("login", next=request.full_path if request.query_string else request.path))
    return None


@app.after_request
def no_cache(resp):
    resp.headers["Cache-Control"] = "no-store"
    return resp


@app.route("/login", methods=["GET", "POST"])
def login():
    nxt = request.values.get("next") or "/"
    if not nxt.startswith("/"):
        nxt = "/"
    if request.method == "GET":
        if session.get("authenticated"):
            return redirect(nxt)
        return render_template("login.html", next=nxt, error=request.args.get("error"))
    email = (request.form.get("email") or "").strip().lower()
    password = request.form.get("password") or ""
    if hmac.compare_digest(email, os.environ["AUTH_EMAIL"].strip().lower()) and \
            hmac.compare_digest(password, os.environ["AUTH_PASSWORD"]):
        session.clear()
        session["authenticated"] = True
        session.permanent = True
        return redirect(nxt)
    return redirect(url_for("login", error="1", next=nxt))


@app.route("/logout")
def logout():
    session.clear()
    return redirect(url_for("login"))


# ------------------------------------------------------------------ language
# Only the catalog descriptions are translated; the rest of the pages stays in English.

def lang():
    return "pt" if request.cookies.get("lang") == "pt" else "en"


@app.route("/lang/<code>")
def set_lang(code):
    nxt = request.args.get("next") or "/"
    if not nxt.startswith("/") or nxt.startswith("//") or "\\" in nxt:
        nxt = "/"
    resp = redirect(nxt)
    resp.set_cookie("lang", "pt" if code == "pt" else "en", max_age=365 * 24 * 3600, httponly=True, samesite="Lax")
    return resp


# ------------------------------------------------------------------ helpers

def db():
    return store.connect()


def exec_summary(con, ex):
    counts = {r["status"]: r["c"] for r in store.rows(
        con, "SELECT status, count(*) AS c FROM steps WHERE execution_id=? GROUP BY status", ex["id"])}
    total = sum(counts.values())
    cur = store.one(con, "SELECT seq, command FROM steps WHERE execution_id=? AND status='running'", ex["id"])
    status = ex["status"]
    if status in runner.ACTIVE and not runner.pid_alive(ex["pid"]):
        status = "stale"
    return {"ex": ex, "status": status, "done": counts.get("ok", 0), "failed": counts.get("failed", 0),
            "total": total, "current": cur}


def duration(a, b):
    if not a:
        return ""
    t0 = datetime.datetime.fromisoformat(a)
    t1 = datetime.datetime.fromisoformat(b) if b else datetime.datetime.now(datetime.timezone.utc)
    s = int((t1 - t0).total_seconds())
    return f"{s // 3600}h{(s % 3600) // 60:02d}m" if s >= 3600 else f"{s // 60}m{s % 60:02d}s"


@app.template_filter("when")
def when(t):
    if not t:
        return "—"
    return t[5:16].replace("T", " ")


@app.template_filter("num")
def num(v, digits=None):
    return compare.fmt(v, digits)


def url_with(**kw):
    args = request.args.to_dict(flat=False)
    for k, v in kw.items():
        args[k] = [v]
    return url_for(request.endpoint, **args)


def url_without_col(spec):
    args = request.args.to_dict(flat=False)
    args["c"] = [c for c in args.get("c", []) if c != spec]
    if args.get("ref") == [spec]:
        args.pop("ref")
    return url_for(request.endpoint, **args)


def delta_class(value, better, unit="%"):
    # Below 0.5 % (or 0.05 pp) the chip stays grey: not worth a colour
    if better not in ("higher", "lower") or abs(value) < (0.05 if unit == "pp" else 0.5):
        return "flat"
    good = (value > 0) == (better == "higher")
    return "good" if good else "bad"


# Detail groups start collapsed in the comparison table
COLLAPSED = {"pg_stat_io detail", "Database (pg_stat_database)", "Checkpointer", "WAL", "Background writer",
             "Table I/O (pg_statio)", "Machine (vmstat)", "Other"}

app.jinja_env.globals.update(duration=duration, url_with=url_with, url_without_col=url_without_col,
                             delta_class=delta_class, collapsed_groups=COLLAPSED, lang=lang)


# ------------------------------------------------------------------ pages

@app.route("/")
def index():
    con = db()
    active = [exec_summary(con, e) for e in store.rows(
        con, "SELECT * FROM executions WHERE status IN ('queued','running') ORDER BY id")]
    recent = [exec_summary(con, e) for e in store.rows(con, "SELECT * FROM executions ORDER BY id DESC LIMIT 12")]
    n_cond = len(compare.conditions(con))
    return render_template("index.html", active=active, recent=recent, n_cond=n_cond, page="home")


@app.route("/executions")
def executions():
    con = db()
    show_scratch = request.args.get("scratch", "1") == "1"
    sql = "SELECT * FROM executions" + ("" if show_scratch else " WHERE scratch=0") + " ORDER BY id DESC LIMIT 500"
    items = [exec_summary(con, e) for e in store.rows(con, sql)]
    return render_template("executions.html", items=items, show_scratch=show_scratch, page="executions")


@app.route("/executions/<int:eid>")
def execution(eid):
    con = db()
    ex = store.one(con, "SELECT * FROM executions WHERE id=?", eid)
    if ex is None:
        abort(404)
    steps = store.rows(con, "SELECT * FROM steps WHERE execution_id=? ORDER BY seq", eid)
    results = []
    for r in store.rows(con, "SELECT * FROM rounds WHERE execution_id=? ORDER BY seq", eid):
        m = {row["key"]: row["value"] for row in store.rows(
            con, "SELECT key, value FROM round_metrics WHERE round_id=? AND key IN"
                 " ('bb.throughput','bb.lat_p95_ms','db.hit_pct','req.blocks_read','req.cpu_us')", r["id"])}
        results.append({"r": r, "params": json.loads(r["params"]), "m": m,
                        "tables": compare.statio_tables([r["dir"]])})
    return render_template("execution.html", s=exec_summary(con, ex), ex=ex, steps=steps, results=results,
                           describe=compare.describe_params, page="executions")


@app.route("/executions/<int:eid>/steps/<int:seq>/log")
def step_log(eid, seq):
    con = db()
    st = store.one(con, "SELECT * FROM steps WHERE execution_id=? AND seq=?", eid, seq)
    if st is None:
        abort(404)
    which = "err" if request.args.get("err") else "out"
    path = st["log_err"] if which == "err" else st["log_out"]
    lines, truncated = [], False
    if os.path.exists(path):
        with open(path, encoding="utf-8", errors="replace") as f:
            lines = f.readlines()
        if len(lines) > 1000:
            lines, truncated = lines[-1000:], True
    return render_template("log.html", st=st, eid=eid, which=which, text="".join(lines), truncated=truncated,
                           path=path, page="executions")


@app.route("/runbooks")
def runbooks():
    items = []
    for name, path in runbook.names():
        try:
            rb = runbook.load(path)
            items.append({"name": name, "description": rb.get("description", ""), "scratch": rb.get("scratch")})
        except runbook.RunbookError as e:
            items.append({"name": name, "description": f"invalid: {e}", "scratch": None})
    return render_template("runbooks.html", items=items, page="runbooks")


@app.route("/runbooks/<name>")
def runbook_view(name):
    try:
        path = dict(runbook.names())[name]
    except KeyError:
        abort(404)
    with open(path, encoding="utf-8") as f:
        text = f.read()
    spec, error = None, None
    try:
        spec = runbook.expand(path)
        error = "; ".join(runbook.warnings(spec)) or None
    except Exception as e:  # noqa: BLE001
        error = str(e)
    con = db()
    past = [exec_summary(con, e) for e in store.rows(
        con, "SELECT * FROM executions WHERE runbook=? ORDER BY id DESC LIMIT 20", name)]
    return render_template("runbook.html", name=name, text=text, spec=spec, error=error, past=past, page="runbooks")


@app.route("/compare")
def compare_page():
    con = db()
    show_scratch = request.args.get("scratch") == "1"
    wl = request.args.get("workload") or None
    conds = compare.conditions(con, include_scratch=show_scratch, workload=wl)
    specs = [s for s in request.args.getlist("c") if s]
    ref = request.args.get("ref") or (specs[0] if specs else None)
    data = compare.build(con, specs, ref=ref, lang=lang()) if specs else None
    workloads = sorted({c["workload"] for c in compare.conditions(con, include_scratch=True)})
    groups = []
    if data:
        for k in data["metrics"]:
            g = data["docs"][k].get("group", "Other")
            if not groups or groups[-1]["name"] != g:
                groups.append({"name": g, "metrics": []})
            groups[-1]["metrics"].append(k)
    return render_template("compare.html", conds=conds, specs=specs, ref=ref, data=data, groups=groups,
                           show_scratch=show_scratch, workload=wl, workloads=workloads,
                           show_rounds=request.args.get("rounds") == "1", page="compare")


@app.route("/charts")
def charts_page():
    """Time series of rounds, overlaid. ?r=<round id> (repeat) and ?cond=<condition key or key@execution> (repeat)."""
    con = db()
    rounds = []
    for rid in request.args.getlist("r"):
        if rid.isdigit():
            row = store.one(con, "SELECT r.*, e.id AS exec_id FROM rounds r JOIN executions e ON e.id=r.execution_id WHERE r.id=?", int(rid))
            if row is not None:
                rounds.append(row)
    for spec in request.args.getlist("cond"):
        rounds.extend(compare._rounds_for(con, spec))
    seen, unique = set(), []
    for r in rounds:
        if r["id"] not in seen:
            seen.add(r["id"])
            unique.append(r)
    lines = []
    for i, r in enumerate(unique):
        ser = charts.series_for(r["dir"], r["workload"])
        lines.append({"label": f"exec #{r['execution_id']} · r{r['seq']} · {r['arm_label']}", "color": charts.COLORS[i % len(charts.COLORS)],
                      "series": ser, "dir": r["dir"]})
    panels = []
    for key, title, unit in charts.PANELS:
        ser = [(l["label"], l["series"][key], l["color"]) for l in lines if l["series"].get(key)]
        panels.append({"title": title, "unit": unit, "svg": charts.svg_panel(ser, unit) if ser else None,
                       "legend": [(l["label"], l["color"]) for l in lines if l["series"].get(key)]})
    return render_template("charts.html", lines=lines, panels=panels, page="compare")


@app.route("/catalog")
def catalog_page():
    return render_template("catalog.html", scripts=catalog.scripts(), workloads=catalog.workloads(lang()),
                           metrics=catalog.metrics_doc(lang()), settings=catalog.settings_doc(lang()), page="catalog")


@app.route("/versions")
def versions_page():
    return render_template("versions.html", versions=catalog.versions(), describe=compare.describe_params,
                           page="versions")


@app.route("/api/executions/<int:eid>")
def api_execution(eid):
    con = db()
    ex = store.one(con, "SELECT * FROM executions WHERE id=?", eid)
    if ex is None:
        abort(404)
    out = {k: ex[k] for k in ex.keys() if k != "spec"}
    out["steps"] = [{k: s[k] for k in ("seq", "command", "status", "exit_code", "started_at", "ended_at")}
                    for s in store.rows(con, "SELECT * FROM steps WHERE execution_id=? ORDER BY seq", eid)]
    return jsonify(out)


if __name__ == "__main__":
    app.run(host=os.environ.get("BENCHLAB_HOST", "0.0.0.0"), port=int(os.environ.get("BENCHLAB_PORT", "5050")),
            debug=False, threaded=True)

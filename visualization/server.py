import os
import json
import csv
import xml.etree.ElementTree as ET
import subprocess
import threading
import uuid
import queue
import socket
import datetime
import hmac
import re
import sys
from flask import Flask, jsonify, send_from_directory, make_response, request, Response, session, redirect, url_for

script_dir = os.path.dirname(os.path.abspath(__file__))
project_root = os.path.dirname(script_dir)

def load_env_file(filepath):
    if not os.path.isfile(filepath):
        return
    with open(filepath, 'r', encoding='utf-8') as f:
        for line in f:
            line = line.strip()
            if not line or line.startswith('#'):
                continue
            if '=' in line:
                k, v = line.split('=', 1)
                k = k.strip()
                v = v.strip()
                if (v.startswith('"') and v.endswith('"')) or (v.startswith("'") and v.endswith("'")):
                    v = v[1:-1]
                os.environ[k] = v

load_env_file(os.path.join(script_dir, '.env'))
load_env_file(os.path.join(project_root, '.env'))

AUTH_EMAIL = os.environ.get("AUTH_EMAIL", "gustavomoraes94@gmail.com")
AUTH_PASSWORD = os.environ.get("AUTH_PASSWORD", "@Database123")
SECRET_KEY = os.environ.get("SECRET_KEY", "pg-dashboard-fallback-secret-key-2026")

app = Flask(__name__, static_folder=script_dir)
app.secret_key = SECRET_KEY
app.config.update(
    SESSION_COOKIE_HTTPONLY=True,
    SESSION_COOKIE_SAMESITE='Lax',
    PERMANENT_SESSION_LIFETIME=datetime.timedelta(days=7)
)

@app.before_request
def check_authentication():
    # Allow login, static files, favicon
    if request.path in ('/login', '/favicon.ico') or request.path.startswith('/static/'):
        return None

    if not session.get('authenticated'):
        if request.path.startswith('/api/'):
            return jsonify({"error": "Unauthorized", "login_required": True}), 401
        
        target = request.full_path if request.query_string else request.path
        return redirect(url_for('login', next=target))

class TaskManager:
    def __init__(self):
        self.tasks = {}

    def run_task(self, command_args, cwd):
        task_id = str(uuid.uuid4())
        q = queue.Queue()
        
        try:
            process = subprocess.Popen(
                command_args,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                cwd=cwd,
                text=True,
                bufsize=1,
                env={**os.environ, "PYTHONUNBUFFERED": "1"}
            )
        except Exception as e:
            self.tasks[task_id] = {
                "status": "failed",
                "output": [f"Error starting process: {e}\n"],
                "name": " ".join(command_args)
            }
            return task_id

        self.tasks[task_id] = {
            "process": process,
            "queue": q,
            "status": "running",
            "name": " ".join(command_args),
            "output": []
        }

        def reader_thread(proc, q, tid):
            for line in iter(proc.stdout.readline, ''):
                q.put(line)
                self.tasks[tid]["output"].append(line)
            proc.stdout.close()
            return_code = proc.wait()
            self.tasks[tid]["status"] = "completed" if return_code == 0 else "failed"
            q.put(None)

        t = threading.Thread(target=reader_thread, args=(process, q, task_id))
        t.daemon = True
        t.start()
        return task_id

task_manager = TaskManager()

def is_db_running(port):
    s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    s.settimeout(0.2)
    try:
        s.connect(('127.0.0.1', int(port)))
        s.close()
        return "running"
    except Exception:
        return "stopped"

def safe_int(val):
    if val is None or val == "" or val == "null":
        return 0
    try:
        return int(val)
    except (ValueError, TypeError):
        return 0

def parse_csv_row_robust(row):
    if len(row) > 15:
        # Comma decimal format (e.g. 23 columns instead of 12)
        columns = [row[0]]
        for i in range(1, len(row), 2):
            if i + 1 < len(row):
                columns.append(row[i] + "." + row[i+1])
            else:
                columns.append(row[i])
        return columns
    else:
        # Standard dot decimal format
        return row

def parse_csv(csv_path):
    time_series = []
    if not os.path.exists(csv_path):
        return time_series
        
    with open(csv_path, 'r') as f:
        reader = csv.reader(f)
        try:
            header = next(reader)
        except StopIteration:
            return time_series
            
        actual_header = parse_csv_row_robust(header)
        
        time_idx = -1
        throughput_idx = -1
        latency_idx = -1
        for i, col in enumerate(actual_header):
            col_lower = col.lower()
            if "time" in col_lower:
                time_idx = i
            elif "throughput" in col_lower:
                throughput_idx = i
            elif "latency" in col_lower and "average" in col_lower:
                latency_idx = i
        
        if time_idx == -1: time_idx = 0
        if throughput_idx == -1: throughput_idx = 1
        if latency_idx == -1: latency_idx = 2
 
        for row in reader:
            if not row: continue
            columns = parse_csv_row_robust(row)
            if len(columns) > max(time_idx, throughput_idx, latency_idx):
                try:
                    time_series.append({
                        "time": float(columns[time_idx]),
                        "throughput": float(columns[throughput_idx]),
                        "latency": float(columns[latency_idx])
                    })
                except ValueError:
                    continue
    return time_series
 
def parse_metrics(metrics_json_path):
    db_metrics = []
    table_metrics = []
    bgwriter_metrics = {}
    pg_stat_io_metrics = []
    
    if not os.path.exists(metrics_json_path):
        return db_metrics, table_metrics, bgwriter_metrics, pg_stat_io_metrics
        
    with open(metrics_json_path, 'r') as f:
        try:
            metrics_data = json.load(f)
            
            # pg_stat_database
            if "pg_stat_database" in metrics_data:
                for db in metrics_data["pg_stat_database"]:
                    name = db.get("datname")
                    read = safe_int(db.get("blks_read", 0))
                    hit = safe_int(db.get("blks_hit", 0))
                    total = read + hit
                    ratio = (hit / total * 100) if total > 0 else 0
                    
                    db_entry = {
                        "name": name if name else "System/Other",
                        "read": read,
                        "hit": hit,
                        "ratio": round(ratio, 2)
                    }
                    
                    # Copy all other columns dynamically
                    for k, v in db.items():
                        if k not in db_entry:
                            if v is None:
                                db_entry[k] = None
                            else:
                                try:
                                    if '.' in str(v):
                                        db_entry[k] = float(v)
                                    else:
                                        db_entry[k] = int(v)
                                except ValueError:
                                    db_entry[k] = v
                                    
                    db_metrics.append(db_entry)
 
            # pg_statio_user_tables
            if "pg_statio_user_tables" in metrics_data:
                for tbl in metrics_data["pg_statio_user_tables"]:
                    name = tbl.get("relname")
                    h_read = safe_int(tbl.get("heap_blks_read", 0))
                    h_hit = safe_int(tbl.get("heap_blks_hit", 0))
                    h_total = h_read + h_hit
                    h_ratio = (h_hit / h_total * 100) if h_total > 0 else 0
 
                    i_read = safe_int(tbl.get("idx_blks_read", 0))
                    i_hit = safe_int(tbl.get("idx_blks_hit", 0))
                    i_total = i_read + i_hit
                    i_ratio = (i_hit / i_total * 100) if i_total > 0 else 0
 
                    table_metrics.append({
                        "name": name,
                        "heap_read": h_read,
                        "heap_hit": h_hit,
                        "heap_ratio": round(h_ratio, 2),
                        "idx_read": i_read,
                        "idx_hit": i_hit,
                        "idx_ratio": round(i_ratio, 2)
                    })
 
            # pg_stat_bgwriter
            if "pg_stat_bgwriter" in metrics_data and len(metrics_data["pg_stat_bgwriter"]) > 0:
                bg = metrics_data["pg_stat_bgwriter"][0]
                bgwriter_metrics = {
                    "buffers_alloc": safe_int(bg.get("buffers_alloc", 0)),
                    "buffers_clean": safe_int(bg.get("buffers_clean", 0)),
                    "maxwritten_clean": safe_int(bg.get("maxwritten_clean", 0))
                }
 
            # pg_stat_io
            if "pg_stat_io" in metrics_data:
                for row in metrics_data["pg_stat_io"]:
                    pg_stat_io_metrics.append({
                        "backend_type": row.get("backend_type"),
                        "object": row.get("object"),
                        "context": row.get("context"),
                        "reads": safe_int(row.get("reads")),
                        "read_bytes": safe_int(row.get("read_bytes")),
                        "read_time": float(row.get("read_time") or 0),
                        "writes": safe_int(row.get("writes")),
                        "write_bytes": safe_int(row.get("write_bytes")),
                        "write_time": float(row.get("write_time") or 0),
                        "hits": safe_int(row.get("hits")),
                        "evictions": safe_int(row.get("evictions")),
                        "reuses": safe_int(row.get("reuses")),
                        "extends": safe_int(row.get("extends")),
                        "extend_bytes": safe_int(row.get("extend_bytes")),
                        "extend_time": float(row.get("extend_time") or 0),
                        "writebacks": safe_int(row.get("writebacks")),
                        "writeback_time": float(row.get("writeback_time") or 0),
                        "fsyncs": safe_int(row.get("fsyncs")),
                        "fsync_time": float(row.get("fsync_time") or 0),
                    })
        except Exception as e:
            print(f"Warning parsing metrics JSON {metrics_json_path}: {e}")
            
    return db_metrics, table_metrics, bgwriter_metrics, pg_stat_io_metrics
 
def parse_config_xml(xml_path):
    config_data = {
        "isolation": "N/A",
        "batchsize": "N/A",
        "scalefactor": "N/A",
        "terminals": "N/A",
        "works": []
    }
    if not os.path.exists(xml_path):
        return config_data
        
    try:
        tree = ET.parse(xml_path)
        root = tree.getroot()
        
        isolation_node = root.find("isolation")
        if isolation_node is not None:
            config_data["isolation"] = isolation_node.text
            
        batch_node = root.find("batchsize")
        if batch_node is not None:
            config_data["batchsize"] = batch_node.text
            
        scale_node = root.find("scalefactor")
        if scale_node is not None:
            config_data["scalefactor"] = scale_node.text
            
        terminals_node = root.find("terminals")
        if terminals_node is not None:
            config_data["terminals"] = terminals_node.text
            
        works_node = root.find("works")
        if works_node is not None:
            for work_node in works_node.findall("work"):
                work_info = {}
                serial_node = work_node.find("serial")
                if serial_node is not None and serial_node.text:
                    work_info["serial"] = serial_node.text
                
                rate_node = work_node.find("rate")
                if rate_node is not None and rate_node.text:
                    work_info["rate"] = rate_node.text
                    
                time_node = work_node.find("time")
                if time_node is not None and time_node.text:
                    work_info["time"] = time_node.text
                
                if work_info:
                    config_data["works"].append(work_info)
    except Exception as e:
        print(f"Warning parsing config XML {xml_path}: {e}")
        
    return config_data
 
def parse_params_json(params_path):
    param_keys = [
        "bgwriter_delay",
        "bgwriter_flush_after",
        "bgwriter_lru_maxpages",
        "bgwriter_lru_multiplier",
        "block_size",
        "shared_buffers",
        "vacuum_buffer_usage_limit",
        "work_mem",
        "hash_mem_multiplier",
        "maintenance_work_mem",
        "wal_buffers",
        "plan_cache_mode",
        "effective_cache_size",
        "checkpoint_timeout",
        "checkpoint_warning",
        "max_wal_size",
        "autovacuum",
        "autovacuum_naptime"
    ]
    params_data = {k: "N/A" for k in param_keys}
    if not os.path.exists(params_path):
        return params_data
        
    try:
        with open(params_path, 'r') as f:
            data = json.load(f)
            for k in param_keys:
                if k in data:
                    val = data[k]
                    if k == "autovacuum":
                        params_data[k] = "on" if str(val).lower() in ["on", "true", "yes", "1"] else "off"
                    else:
                        params_data[k] = str(val)
    except Exception as e:
        print(f"Warning parsing params JSON {params_path}: {e}")
        
    return params_data
 
VERSION_RE = re.compile(r'^[a-z][a-z0-9_-]*_\d{4}(_\d{2}){4}$')
APPROACH_RE = re.compile(r'^(?!(?:new|all)$|base)(?!.*(?:pgsql|postgres))[a-z][a-z0-9_-]{0,29}$')

def read_json(path):
    try:
        with open(path, 'r', encoding='utf-8') as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}

def list_versions():
    """Compiled versions in versions/, newest first."""
    root = os.path.join(project_root, "versions")
    if not os.path.isdir(root):
        return []
    found = []
    for name in os.listdir(root):
        info_path = os.path.join(root, name, "version.json")
        if VERSION_RE.match(name) and os.path.isfile(info_path):
            found.append({**read_json(info_path), "name": name})
    return sorted(found, key=lambda v: v["name"][-16:], reverse=True)

def running_version():
    if is_db_running(5433) != "running":
        return None
    try:
        with open(os.path.join(project_root, "data", ".running_target"), 'r') as f:
            name = f.read().strip()
        return name if name and name != "base" else None
    except OSError:
        return None

# Resultados oficiais: Shared/experiments/<benchmark>/scale_factor_<x>/ex_<...>/ (ORG-01).
# Cada bateria tem meta.json; cada rodada está em raw/<pos>_<braço>/ e entra como
# workload (sem _a/_b) -> versão do braço -> timestamp de início da rodada.
EXPERIMENTS_ROOT = os.path.join(os.path.dirname(project_root), "experiments")

# Contas do projeto (ORG-02): o painel importa summarize, que importa stats_lib (uma conta só).
sys.path.insert(0, project_root)
import summarize as S  # noqa: E402


def load_round(root):
    csv_files = [f for f in os.listdir(root) if f.endswith(".results.csv")]
    if len(csv_files) != 1:
        return None
    csv_path = os.path.join(root, csv_files[0])
    prefix = csv_path[:-12]
    summary_path = prefix + ".summary.json"
    metrics_path = prefix + ".metrics.json"
    config_path = prefix + ".config.xml"
    params_path = prefix + ".params.json"

    overall_time_series = parse_csv(csv_path)

    tx_time_series = {}
    prefix_basename = os.path.basename(prefix)
    for f in os.listdir(root):
        if f.startswith(prefix_basename + ".results.") and f.endswith(".csv") and not f.endswith(".results.csv"):
            tx_name = f[len(prefix_basename) + 9 : -4]
            tx_time_series[tx_name] = parse_csv(os.path.join(root, f))

    db_metrics, table_metrics, bgwriter, pg_stat_io = parse_metrics(metrics_path)

    summary = {}
    if os.path.exists(summary_path):
        with open(summary_path, 'r') as f:
            try:
                summary = json.load(f)
            except:
                pass

    return {
        "summary": summary,
        "time_series": {
            "overall": overall_time_series,
            "transactions": tx_time_series
        },
        "db_metrics": db_metrics,
        "table_metrics": table_metrics,
        "bgwriter": bgwriter,
        "pg_stat_io": pg_stat_io,
        "config": parse_config_xml(config_path),
        "db_params": parse_params_json(params_path),
        "version": read_json(os.path.join(root, "version.json"))
    }


def compile_experiments_dict():
    experiments = {}
    if not os.path.isdir(EXPERIMENTS_ROOT):
        return experiments

    for battery in sorted(os.walk(EXPERIMENTS_ROOT), key=lambda t: t[0]):
        battery_dir, _dirs, files = battery
        if "meta.json" not in files:
            continue
        try:
            with open(os.path.join(battery_dir, "meta.json"), 'r', encoding='utf-8') as f:
                meta = json.load(f)
        except (OSError, ValueError):
            continue
        # ycsb_a e ycsb_b são cargas diferentes (N2 do ORG-02): não se junta o sufixo
        workload = meta.get("workload", {}).get("benchmark", "")
        for rnd in meta.get("rounds", []):
            if rnd.get("status") != "ok" or not rnd.get("start"):
                continue
            arm = meta.get("arms", {}).get(rnd["arm"], {})
            db_name = arm.get("version") or rnd["arm"]
            timestamp = datetime.datetime.fromisoformat(rnd["start"]).strftime("%Y-%m-%d_%H-%M-%S")
            entry = load_round(os.path.normpath(os.path.join(battery_dir, rnd["dir"])))
            if entry is None:
                continue
            experiments.setdefault(workload, {}).setdefault(db_name, {})[timestamp] = entry
    return experiments

@app.route('/login', methods=['GET', 'POST'])
def login():
    if request.method == 'GET':
        if session.get('authenticated'):
            next_url = request.args.get('next') or '/'
            return redirect(next_url)
        response = make_response(send_from_directory(script_dir, 'login.html'))
        response.headers['Cache-Control'] = 'no-store, no-cache, must-revalidate, max-age=0'
        return response

    email = ""
    password = ""
    next_url = "/"

    if request.is_json and request.json:
        email = request.json.get("email", "")
        password = request.json.get("password", "")
        next_url = request.json.get("next") or "/"
    else:
        email = request.form.get("email", "")
        password = request.form.get("password", "")
        next_url = request.form.get("next") or "/"

    email = (email or "").strip()
    password = password or ""

    valid_email = hmac.compare_digest(email.lower(), AUTH_EMAIL.strip().lower())
    valid_password = hmac.compare_digest(password, AUTH_PASSWORD)

    if valid_email and valid_password:
        session['authenticated'] = True
        session['user'] = AUTH_EMAIL
        session.permanent = True
        if request.is_json:
            return jsonify({"success": True, "redirect": next_url})
        return redirect(next_url)

    if request.is_json:
        return jsonify({"error": "Credenciais inválidas"}), 401

    return redirect(url_for('login', error='invalid', next=next_url))

@app.route('/logout')
def logout():
    session.clear()
    return redirect(url_for('login'))

@app.route('/')
def index():
    response = make_response(send_from_directory(script_dir, 'dashboard.html'))
    response.headers['Cache-Control'] = 'no-store, no-cache, must-revalidate, max-age=0'
    return response

@app.route('/control')
def control():
    response = make_response(send_from_directory(script_dir, 'control.html'))
    response.headers['Cache-Control'] = 'no-store, no-cache, must-revalidate, max-age=0'
    return response

@app.route('/api/experiments')
def get_experiments():
    data = compile_experiments_dict()
    response = jsonify(data)
    response.headers['Cache-Control'] = 'no-store, no-cache, must-revalidate, max-age=0'
    return response

# ORG-02: grupos, médias e incerteza. As contas estão em Shared/pg/summarize.py e stats_lib.py.
@app.route('/groups')
def groups_page():
    response = make_response(send_from_directory(script_dir, 'groups.html'))
    response.headers['Cache-Control'] = 'no-store, no-cache, must-revalidate, max-age=0'
    return response

def battery_dir_from(caminho):
    """Pasta da bateria dentro de EXPERIMENTS_ROOT, ou None (fora da raiz ou sem meta.json)."""
    root = os.path.realpath(EXPERIMENTS_ROOT)
    target = os.path.realpath(os.path.join(root, caminho or ""))
    if not target.startswith(root + os.sep) or not os.path.isfile(os.path.join(target, 'meta.json')):
        return None
    return target

@app.route('/api/batteries')
def api_batteries():
    response = jsonify(S.list_batteries(EXPERIMENTS_ROOT))
    response.headers['Cache-Control'] = 'no-store, no-cache, must-revalidate, max-age=0'
    return response

@app.route('/api/battery/<path:caminho>')
def api_battery(caminho):
    target = battery_dir_from(caminho)
    if target is None:
        return jsonify({"error": "bateria não encontrada"}), 404
    try:
        analysis = S.analyze_battery(target)
    except (ValueError, KeyError, OSError) as e:
        return jsonify({"error": str(e)}), 422
    response = jsonify({"path": caminho, "analysis": analysis, "markdown": S.render_markdown(analysis)})
    response.headers['Cache-Control'] = 'no-store, no-cache, must-revalidate, max-age=0'
    return response

@app.route('/api/groups', methods=['POST'])
def api_groups():
    body = request.get_json(silent=True)
    if not isinstance(body, dict):
        return jsonify({"error": "envie um objeto JSON com 'groups'"}), 400
    spec = body.get('groups')
    if not isinstance(spec, list) or not spec:
        return jsonify({"error": "envie 'groups': lista de {name, rounds: [{battery, pos}]}"}), 400
    for g in spec:
        if not isinstance(g, dict) or not isinstance(g.get('rounds'), list):
            return jsonify({"error": "cada grupo precisa de 'name' e de 'rounds' (lista)"}), 400
        for r in g['rounds']:
            if not isinstance(r, dict):
                return jsonify({"error": "cada rodada precisa de 'battery' e 'pos'"}), 400
            resolved = battery_dir_from(r.get('battery', ''))
            if resolved is None:
                return jsonify({"error": f"bateria fora de Shared/experiments: {r.get('battery')}"}), 400
            r['battery'] = resolved
    try:
        result = S.compare_groups(spec)
    except (ValueError, KeyError, OSError, TypeError) as e:
        return jsonify({"error": str(e)}), 422
    response = jsonify(result)
    response.headers['Cache-Control'] = 'no-store, no-cache, must-revalidate, max-age=0'
    return response

@app.route('/api/db-status')
def get_db_status():
    response = jsonify({
        "base": is_db_running(5432),
        "new": is_db_running(5433),
        "new_version": running_version()
    })
    response.headers['Cache-Control'] = 'no-store, no-cache, must-revalidate, max-age=0'
    return response

@app.route('/api/versions')
def get_versions():
    response = jsonify({"versions": list_versions(), "running": running_version()})
    response.headers['Cache-Control'] = 'no-store, no-cache, must-revalidate, max-age=0'
    return response

@app.route('/api/tasks')
def list_tasks():
    res = []
    for tid, task in task_manager.tasks.items():
        res.append({
            "task_id": tid,
            "name": task["name"],
            "status": task["status"]
        })
    return jsonify(res)

@app.route('/api/tasks/<task_id>/kill', methods=['POST'])
def kill_task(task_id):
    task = task_manager.tasks.get(task_id)
    if not task:
        return jsonify({"error": "Task not found"}), 404
    if task["status"] == "running":
        try:
            task["process"].terminate()
            task["status"] = "killed"
            return jsonify({"status": "killed"})
        except Exception as e:
            return jsonify({"error": str(e)}), 500
    return jsonify({"status": task["status"]})

@app.route('/api/run', methods=['POST'])
def run_command_api():
    req_data = request.json or {}
    action = req_data.get("action")
    
    names = [v["name"] for v in list_versions()]
    cmd = []
    if action == "compile_base":
        cmd = ["./2_compile.sh", "base"]
    elif action == "compile_new":
        name = str(req_data.get("name") or "").strip()
        if not APPROACH_RE.match(name):
            return jsonify({"error": "Nome inválido: use letras minúsculas, números, '-' ou '_' (até 30), começando por letra. 'new', 'all' e 'base' são reservados."}), 400
        cmd = ["./2_compile.sh", name]
    elif action == "start_base":
        cmd = ["./start.sh", "base"]
    elif action == "stop_base":
        cmd = ["./stop.sh", "base"]
    elif action == "start_new":
        version = req_data.get("version")
        if version not in names:
            return jsonify({"error": "Selecione uma versão compilada"}), 400
        cmd = ["./start.sh", version]
    elif action == "stop_new":
        cmd = ["./stop.sh", "5433"]
    elif action == "status_base":
        cmd = ["./status.sh", "5432"]
    elif action == "status_new":
        cmd = ["./status.sh", "5433"]
    elif action in ("load_bench", "run_bench"):
        workload = req_data.get("workload")
        target = req_data.get("target")
        allowed = ["tpcc", "tpch", "ycsb"] + (["all"] if action == "load_bench" else [])
        if workload not in allowed or target not in ["base"] + names:
            return jsonify({"error": "Invalid arguments"}), 400
        if action == "run_bench":
            cmd = ["./4_benchbase_test.sh", workload, target]
        else:
            # Pacotes congelados são gerados uma única vez e servem para todos os alvos
            cmd = ["./3_create_snapshot.sh", workload]
    else:
        return jsonify({"error": "Unknown action"}), 400
        
    task_id = task_manager.run_task(cmd, project_root)
    return jsonify({"task_id": task_id, "name": " ".join(cmd)})


@app.route('/api/stream/<task_id>')
def stream_task(task_id):
    task = task_manager.tasks.get(task_id)
    if not task:
        return "Task not found", 404
        
    def event_generator():
        # Yield existing output lines
        for line in task["output"]:
            yield f"data: {json.dumps(line)}\n\n"
            
        if task["status"] == "running":
            q = task["queue"]
            while True:
                try:
                    line = q.get(timeout=15)
                    if line is None:
                        break
                    yield f"data: {json.dumps(line)}\n\n"
                except queue.Empty:
                    yield "event: ping\ndata: keep-alive\n\n"
        
        # Yield final task state
        yield f"event: status\ndata: {task['status']}\n\n"
        
    return Response(
        event_generator(),
        mimetype='text/event-stream',
        headers={
            'Cache-Control': 'no-cache',
            'Connection': 'keep-alive',
            'X-Accel-Buffering': 'no'  # Prevents Nginx/proxy buffering
        }
    )

if __name__ == '__main__':
    print("=== Starting Flask Dashboard Server ===")
    print("Open http://localhost:5050/ in your browser to view the side-by-side comparison.")
    print("Press Ctrl+C to stop.")
    app.run(host='0.0.0.0', port=5050, debug=True)

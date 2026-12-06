"""SQLite state: executions, rounds, steps, per-round metrics and settings.

Definitions (actions, workloads, runbooks, metric docs) are JSON files in Git.
This database only holds what happened. It can be rebuilt from the execution
folders for metrics (bl reingest), not for step history.
"""
import datetime
import json
import os
import sqlite3

from . import paths

SCHEMA = """
CREATE TABLE IF NOT EXISTS executions (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    runbook     TEXT NOT NULL,
    source      TEXT,
    description TEXT,
    scratch     INTEGER NOT NULL DEFAULT 0,
    owner       TEXT,
    spec        TEXT NOT NULL,
    status      TEXT NOT NULL,
    dir         TEXT NOT NULL,
    created_at  TEXT NOT NULL,
    started_at  TEXT,
    ended_at    TEXT,
    pid         INTEGER,
    cancel      INTEGER NOT NULL DEFAULT 0,
    message     TEXT
);
CREATE TABLE IF NOT EXISTS rounds (
    id             INTEGER PRIMARY KEY AUTOINCREMENT,
    execution_id   INTEGER NOT NULL REFERENCES executions(id) ON DELETE CASCADE,
    seq            INTEGER NOT NULL,
    workload       TEXT NOT NULL,
    arm            TEXT NOT NULL,
    arm_label      TEXT NOT NULL,
    target         TEXT NOT NULL,
    params         TEXT NOT NULL,
    dir            TEXT NOT NULL,
    status         TEXT NOT NULL,
    invalid        INTEGER NOT NULL DEFAULT 0,
    invalid_reason TEXT,
    condition_key  TEXT,
    condition      TEXT,
    started_at     TEXT,
    ended_at       TEXT
);
CREATE TABLE IF NOT EXISTS steps (
    id             INTEGER PRIMARY KEY AUTOINCREMENT,
    execution_id   INTEGER NOT NULL REFERENCES executions(id) ON DELETE CASCADE,
    seq            INTEGER NOT NULL,
    phase          TEXT NOT NULL,
    round_id       INTEGER REFERENCES rounds(id) ON DELETE CASCADE,
    name           TEXT NOT NULL,
    action         TEXT NOT NULL,
    action_version INTEGER NOT NULL,
    script         TEXT NOT NULL,
    script_sha     TEXT,
    params         TEXT NOT NULL,
    safe_point     INTEGER NOT NULL DEFAULT 0,
    on_failure     TEXT NOT NULL DEFAULT 'stop',
    retries        INTEGER NOT NULL DEFAULT 0,
    timeout_s      INTEGER NOT NULL,
    status         TEXT NOT NULL,
    attempts       INTEGER NOT NULL DEFAULT 0,
    exit_code      INTEGER,
    pid            INTEGER,
    started_at     TEXT,
    ended_at       TEXT,
    log_out        TEXT NOT NULL,
    log_err        TEXT NOT NULL,
    note           TEXT
);
CREATE TABLE IF NOT EXISTS round_metrics (
    round_id INTEGER NOT NULL REFERENCES rounds(id) ON DELETE CASCADE,
    key      TEXT NOT NULL,
    value    REAL,
    PRIMARY KEY (round_id, key)
);
CREATE TABLE IF NOT EXISTS round_settings (
    round_id INTEGER NOT NULL REFERENCES rounds(id) ON DELETE CASCADE,
    name     TEXT NOT NULL,
    value    TEXT,
    source   TEXT,
    PRIMARY KEY (round_id, name)
);
CREATE INDEX IF NOT EXISTS steps_exec ON steps(execution_id, seq);
CREATE INDEX IF NOT EXISTS rounds_exec ON rounds(execution_id, seq);
CREATE INDEX IF NOT EXISTS rounds_cond ON rounds(condition_key);
"""


def now():
    return datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds")


def connect():
    os.makedirs(paths.DATA_ROOT, exist_ok=True)
    con = sqlite3.connect(paths.DB_PATH, timeout=30, isolation_level=None)
    con.row_factory = sqlite3.Row
    con.execute("PRAGMA journal_mode=WAL")
    con.execute("PRAGMA foreign_keys=ON")
    con.execute("PRAGMA busy_timeout=30000")
    con.executescript(SCHEMA)
    return con


def one(con, sql, *args):
    return con.execute(sql, args).fetchone()


def rows(con, sql, *args):
    return con.execute(sql, args).fetchall()


def jload(text, default=None):
    if text is None:
        return default
    return json.loads(text)

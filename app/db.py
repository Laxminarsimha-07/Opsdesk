"""Persistence: one SQLite file holds workflow state, memory, knowledge and the audit log.

SQLite is a deliberate choice (see docs/DECISION_LOG.md): zero-ops, transactional,
and enough for a single-instance deployment. Every agent step is committed before
the next one starts, so a crash mid-conversation can be resumed.
"""
import json
import os
import sqlite3
import threading
import time
from contextlib import contextmanager

DB_PATH = os.environ.get("DB_PATH", os.path.join(os.path.dirname(__file__), "..", "data", "opsdesk.db"))
_lock = threading.RLock()
_conn = None

SCHEMA = """
CREATE TABLE IF NOT EXISTS users(id TEXT PRIMARY KEY, name TEXT, role TEXT, team TEXT);
CREATE TABLE IF NOT EXISTS cases(
  id INTEGER PRIMARY KEY AUTOINCREMENT, title TEXT, requester_id TEXT,
  status TEXT DEFAULT 'gathering', type TEXT, type_confidence REAL, type_rationale TEXT,
  facts_json TEXT DEFAULT '{}', open_questions_json TEXT DEFAULT '[]', duplicate_of INTEGER,
  fix_attempts INTEGER DEFAULT 0, created_at REAL, updated_at REAL,
  tokens_in INTEGER DEFAULT 0, tokens_out INTEGER DEFAULT 0, cost_usd REAL DEFAULT 0, llm_calls INTEGER DEFAULT 0);
CREATE TABLE IF NOT EXISTS participants(case_id INTEGER, user_id TEXT, PRIMARY KEY(case_id, user_id));
CREATE TABLE IF NOT EXISTS messages(
  id INTEGER PRIMARY KEY AUTOINCREMENT, case_id INTEGER, role TEXT, author_id TEXT,
  content TEXT, tool_calls_json TEXT, tool_call_id TEXT, name TEXT, created_at REAL);
CREATE TABLE IF NOT EXISTS classifications(
  id INTEGER PRIMARY KEY AUTOINCREMENT, case_id INTEGER, type TEXT, confidence REAL,
  rationale TEXT, actor TEXT, created_at REAL);
CREATE TABLE IF NOT EXISTS tickets(
  id INTEGER PRIMARY KEY AUTOINCREMENT, case_id INTEGER, kind TEXT, title TEXT, description TEXT,
  assignee_role TEXT, status TEXT DEFAULT 'open', priority TEXT DEFAULT 'medium',
  blocker TEXT, depends_on TEXT, last_followup_at REAL, created_at REAL, updated_at REAL);
CREATE TABLE IF NOT EXISTS prds(
  id INTEGER PRIMARY KEY AUTOINCREMENT, case_id INTEGER, title TEXT, version INTEGER DEFAULT 1,
  body_json TEXT, status TEXT DEFAULT 'draft', created_at REAL, updated_at REAL);
CREATE TABLE IF NOT EXISTS prd_versions(
  id INTEGER PRIMARY KEY AUTOINCREMENT, prd_id INTEGER, version INTEGER, body_json TEXT,
  changed_by TEXT, reason TEXT, created_at REAL);
CREATE TABLE IF NOT EXISTS requirements(
  id INTEGER PRIMARY KEY AUTOINCREMENT, prd_id INTEGER, topic TEXT, text TEXT, source_user_id TEXT,
  status TEXT DEFAULT 'proposed', conflicts_with INTEGER, decided_by TEXT, decision_note TEXT,
  created_at REAL);
CREATE TABLE IF NOT EXISTS approvals(
  id INTEGER PRIMARY KEY AUTOINCREMENT, case_id INTEGER, artifact_type TEXT, artifact_id INTEGER,
  approver_role TEXT, summary TEXT, status TEXT DEFAULT 'pending', decided_by TEXT, note TEXT,
  requested_at REAL, decided_at REAL, last_followup_at REAL);
CREATE TABLE IF NOT EXISTS pull_requests(
  id INTEGER PRIMARY KEY AUTOINCREMENT, case_id INTEGER, title TEXT, description TEXT, root_cause TEXT,
  diff TEXT, test_report TEXT, status TEXT DEFAULT 'open', workspace TEXT, created_at REAL);
CREATE TABLE IF NOT EXISTS knowledge(
  id INTEGER PRIMARY KEY AUTOINCREMENT, kind TEXT, title TEXT, body TEXT, tags TEXT, source TEXT,
  updated_at REAL, superseded_by INTEGER);
CREATE TABLE IF NOT EXISTS feedback(
  id INTEGER PRIMARY KEY AUTOINCREMENT, case_id INTEGER, user_id TEXT, target TEXT, verdict TEXT,
  correction TEXT, created_at REAL);
CREATE TABLE IF NOT EXISTS notifications(
  id INTEGER PRIMARY KEY AUTOINCREMENT, user_id TEXT, role TEXT, case_id INTEGER, message TEXT,
  created_at REAL, read INTEGER DEFAULT 0);
CREATE TABLE IF NOT EXISTS audit(
  id INTEGER PRIMARY KEY AUTOINCREMENT, ts REAL, case_id INTEGER, actor TEXT, action TEXT,
  detail_json TEXT, latency_ms INTEGER, tokens_in INTEGER, tokens_out INTEGER, cost_usd REAL, ok INTEGER DEFAULT 1);
"""


def connect(path: str | None = None):
    global _conn, DB_PATH
    if path:
        DB_PATH = path
    os.makedirs(os.path.dirname(os.path.abspath(DB_PATH)), exist_ok=True)
    _conn = sqlite3.connect(DB_PATH, check_same_thread=False)
    _conn.row_factory = sqlite3.Row
    _conn.execute("PRAGMA journal_mode=WAL")
    _conn.executescript(SCHEMA)
    _conn.commit()
    return _conn


def conn():
    if _conn is None:
        connect()
    return _conn


def q(sql, args=()):
    with _lock:
        return [dict(r) for r in conn().execute(sql, args).fetchall()]


def one(sql, args=()):
    rows = q(sql, args)
    return rows[0] if rows else None


def x(sql, args=()):
    with _lock:
        cur = conn().execute(sql, args)
        conn().commit()
        return cur.lastrowid


def now():
    return time.time()


def audit(case_id, actor, action, detail=None, latency_ms=None, tokens_in=None,
          tokens_out=None, cost_usd=None, ok=True):
    return x("INSERT INTO audit(ts,case_id,actor,action,detail_json,latency_ms,tokens_in,tokens_out,cost_usd,ok)"
             " VALUES (?,?,?,?,?,?,?,?,?,?)",
             (now(), case_id, actor, action, json.dumps(detail, default=str)[:20000] if detail is not None else None,
              latency_ms, tokens_in, tokens_out, cost_usd, 1 if ok else 0))


def notify(case_id, message, user_id=None, role=None):
    x("INSERT INTO notifications(user_id,role,case_id,message,created_at) VALUES (?,?,?,?,?)",
      (user_id, role, case_id, message, now()))


def get_case(case_id):
    c = one("SELECT * FROM cases WHERE id=?", (case_id,))
    if c:
        c["facts"] = json.loads(c.pop("facts_json") or "{}")
        c["open_questions"] = json.loads(c.pop("open_questions_json") or "[]")
    return c

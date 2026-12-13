"""Tools the agent can call. Every call is permission-checked, guard-railed and audited.

Guardrails enforced in code (not just in the prompt):
- File writes only inside the case's private workspace copy of the sandbox - never the original.
- SQL is read-only (SELECT only) against the workspace DB.
- A pull request can only be opened if the latest test run in that workspace PASSED.
- After MAX_FIX_ATTEMPTS failing test runs the agent must escalate.
- The agent cannot approve anything; approvals are human-only API actions.
- Requirements are append-only: a conflicting requirement never overwrites an agreed one.
"""
import difflib
import json
import os
import re
import shutil
import sqlite3
import subprocess
import sys

from . import db, knowledge

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SANDBOX = os.path.join(ROOT, "sandbox", "collectpro")
WORKSPACES = os.path.join(ROOT, "data", "workspaces")
MAX_FIX_ATTEMPTS = 3
CASE_TYPES = ["bug", "feature", "enhancement", "config_or_operational", "duplicate", "unclear"]


class ToolError(Exception):
    pass


# ---------- workspace ----------
def workspace(case_id):
    path = os.path.join(WORKSPACES, f"case_{case_id}")
    if not os.path.exists(path):
        shutil.copytree(SANDBOX, path, ignore=shutil.ignore_patterns("__pycache__", ".pytest_cache"))
        sys.path.insert(0, path)
        import importlib
        seed = importlib.import_module("seed")
        seed.build(os.path.join(path, "collectpro.db"))
        sys.path.remove(path)
    return path


def _safe(case_id, rel):
    base = os.path.realpath(workspace(case_id))
    full = os.path.realpath(os.path.join(base, rel))
    if not full.startswith(base + os.sep):
        raise ToolError("path escapes the sandbox workspace - denied")
    return full


# ---------- tool implementations ----------
def t_ask_user(case, question, why=""):
    q = case["open_questions"] + [question]
    db.x("UPDATE cases SET open_questions_json=?, status='gathering' WHERE id=?", (json.dumps(q[-5:]), case["id"]))
    return {"asked": question, "_end_turn": True, "_reply": question}


def t_reply(case, message):
    return {"_end_turn": True, "_reply": message}


def t_record_facts(case, facts):
    f = dict(case["facts"])
    for item in facts:
        f[item["key"]] = item["value"]
    db.x("UPDATE cases SET facts_json=?, open_questions_json='[]' WHERE id=?", (json.dumps(f), case["id"]))
    case["facts"] = f
    return {"facts": f}


def t_classify(case, type, confidence, rationale):
    if type not in CASE_TYPES:
        raise ToolError(f"type must be one of {CASE_TYPES}")
    prev = case.get("type")
    db.x("UPDATE cases SET type=?, type_confidence=?, type_rationale=? WHERE id=?",
         (type, confidence, rationale, case["id"]))
    db.x("INSERT INTO classifications(case_id,type,confidence,rationale,actor,created_at) VALUES (?,?,?,?,?,?)",
         (case["id"], type, confidence, rationale, "agent", db.now()))
    case["type"] = type
    return {"type": type, "previous_type": prev, "revised": bool(prev and prev != type)}


def t_search_knowledge(case, query, kinds=None):
    return {"hits": knowledge.search(query, kinds), "similar_cases": knowledge.similar_cases(query, case["id"])}


def t_mark_duplicate(case, duplicate_of, reason):
    if not db.one("SELECT id FROM cases WHERE id=?", (duplicate_of,)):
        raise ToolError("no such case")
    db.x("UPDATE cases SET duplicate_of=?, type='duplicate', status='resolved' WHERE id=?", (duplicate_of, case["id"]))
    return {"linked_to": duplicate_of, "reason": reason}


def t_list_files(case):
    ws = workspace(case["id"])
    out = []
    for d, _, files in os.walk(ws):
        for f in files:
            if f.endswith((".py", ".yaml", ".log", ".md")):
                out.append(os.path.relpath(os.path.join(d, f), ws))
    return {"files": sorted(out), "db_tables": ["payments", "agents", "finance_reconciliation"]}


def t_read_file(case, path):
    with open(_safe(case["id"], path)) as f:
        return {"path": path, "content": f.read()[:12000]}


def t_read_logs(case, pattern="", limit=40):
    with open(_safe(case["id"], "logs/app.log")) as f:
        lines = [l.rstrip() for l in f if not pattern or re.search(pattern, l, re.I)]
    return {"lines": lines[-int(limit):]}


def t_query_db(case, sql):
    if not re.match(r"^\s*select\b", sql, re.I) or ";" in sql.strip().rstrip(";"):
        raise ToolError("read-only: a single SELECT statement only")
    c = sqlite3.connect(f"file:{_safe(case['id'], 'collectpro.db')}?mode=ro", uri=True)
    cur = c.execute(sql)
    cols = [d[0] for d in cur.description]
    rows = cur.fetchmany(50)
    return {"columns": cols, "rows": rows}


def t_call_api(case, endpoint, day=None, utc_time=None):
    """Simulated CollectPro API, served from the workspace code."""
    ws = workspace(case["id"])
    code = ("import sys,json,sqlite3;sys.path.insert(0,'.');"
            "from datetime import datetime,timezone;import dashboard,dialer;"
            f"ep={endpoint!r};day={day!r};t={utc_time!r};c=sqlite3.connect('collectpro.db');"
            "r=dashboard.daily_collection_summary(c,day) if ep=='/dashboard/summary' else "
            "(dashboard.agent_leaderboard(c,day) if ep=='/dashboard/leaderboard' else "
            "(dict(zip(['allowed','reason'],dialer.can_call(datetime.fromisoformat(t).replace(tzinfo=timezone.utc)))) "
            "if ep=='/dialer/can_call' else {'error':'unknown endpoint'}));print(json.dumps(r))")
    p = subprocess.run([sys.executable, "-c", code], cwd=ws, capture_output=True, text=True, timeout=20)
    if p.returncode:
        raise ToolError(p.stderr[-800:])
    return json.loads(p.stdout)


def t_write_file(case, path, content, reason):
    full = _safe(case["id"], path)
    if not path.endswith(".py") or path.startswith("tests"):
        raise ToolError("agent may only modify application .py files, not tests or config (config needs human approval)")
    with open(full, "w") as f:
        f.write(content)
    return {"written": path, "reason": reason}


def t_run_tests(case):
    ws = workspace(case["id"])
    p = subprocess.run([sys.executable, "-m", "pytest", "-q", "tests"], cwd=ws,
                       capture_output=True, text=True, timeout=120)
    passed = p.returncode == 0
    fa = case.get("fix_attempts", 0)
    changed = _diff(case["id"]) != ""
    if changed and not passed:
        fa += 1
        db.x("UPDATE cases SET fix_attempts=? WHERE id=?", (fa, case["id"]))
        case["fix_attempts"] = fa
    with open(os.path.join(ws, ".last_test"), "w") as f:
        f.write("pass" if passed else "fail")
    res = {"passed": passed, "output": p.stdout[-3000:], "failed_fix_attempts": fa}
    if fa >= MAX_FIX_ATTEMPTS and not passed:
        res["instruction"] = "Max fix attempts reached. You must escalate now with full evidence."
    return res


def _diff(case_id):
    ws = workspace(case_id)
    out = []
    for f in ("dashboard.py", "dialer.py"):
        a = open(os.path.join(SANDBOX, f)).read().splitlines(1)
        b = open(os.path.join(ws, f)).read().splitlines(1)
        out += difflib.unified_diff(a, b, f"a/{f}", f"b/{f}")
    return "".join(out)


def t_create_pull_request(case, title, root_cause, description):
    ws = workspace(case["id"])
    last = open(os.path.join(ws, ".last_test")).read() if os.path.exists(os.path.join(ws, ".last_test")) else ""
    if last != "pass":
        raise ToolError("guardrail: tests must pass in the workspace before opening a PR")
    diff = _diff(case["id"])
    if not diff:
        raise ToolError("no code change to propose")
    pr = db.x("INSERT INTO pull_requests(case_id,title,description,root_cause,diff,test_report,workspace,created_at)"
              " VALUES (?,?,?,?,?,?,?,?)", (case["id"], title, description, root_cause, diff, "all tests passed", ws, db.now()))
    db.x("INSERT INTO approvals(case_id,artifact_type,artifact_id,approver_role,summary,requested_at) VALUES (?,?,?,?,?,?)",
         (case["id"], "pr", pr, "engineer", title, db.now()))
    db.x("UPDATE cases SET status='awaiting_approval' WHERE id=?", (case["id"],))
    db.notify(case["id"], f"PR #{pr} '{title}' needs engineering review", role="engineer")
    return {"pull_request": pr, "status": "awaiting human review - not merged, not deployed"}


def t_create_ticket(case, kind, title, description, assignee_role, priority="medium", depends_on=""):
    tid = db.x("INSERT INTO tickets(case_id,kind,title,description,assignee_role,priority,depends_on,created_at,updated_at)"
               " VALUES (?,?,?,?,?,?,?,?,?)", (case["id"], kind, title, description, assignee_role, priority,
                                               depends_on, db.now(), db.now()))
    db.notify(case["id"], f"New {kind} ticket #{tid}: {title}", role=assignee_role)
    if case.get("status") in ("gathering", "investigating"):
        db.x("UPDATE cases SET status='in_progress' WHERE id=?", (case["id"],))
    return {"ticket": tid}


def t_escalate(case, summary, evidence, hypotheses, attempts):
    body = json.dumps({"summary": summary, "evidence": evidence, "hypotheses": hypotheses,
                       "attempts": attempts, "diff_tried": _diff(case["id"])[:4000]}, indent=1)
    tid = db.x("INSERT INTO tickets(case_id,kind,title,description,assignee_role,priority,created_at,updated_at)"
               " VALUES (?,?,?,?,?,?,?,?)", (case["id"], "escalation", summary[:120], body, "engineer", "high",
                                             db.now(), db.now()))
    db.x("UPDATE cases SET status='escalated' WHERE id=?", (case["id"],))
    db.notify(case["id"], f"Escalation #{tid}: {summary[:100]}", role="engineer")
    return {"ticket": tid, "status": "escalated to engineering with full investigation"}


def _prd(case):
    p = db.one("SELECT * FROM prds WHERE case_id=?", (case["id"],))
    if not p:
        body = {k: "" for k in ["problem", "affected_users", "business_impact", "current_capabilities",
                                "proposed_solution", "alternatives_considered", "edge_cases", "open_questions",
                                "acceptance_criteria", "success_metrics", "dependencies", "out_of_scope"]}
        pid = db.x("INSERT INTO prds(case_id,title,body_json,created_at,updated_at) VALUES (?,?,?,?,?)",
                   (case["id"], case.get("title") or "PRD", json.dumps(body), db.now(), db.now()))
        p = db.one("SELECT * FROM prds WHERE id=?", (pid,))
    return p


def t_update_prd(case, sections, reason):
    p = _prd(case)
    body = json.loads(p["body_json"])
    for s in sections:
        body[s["name"]] = s["content"]
    v = p["version"] + 1
    db.x("UPDATE prds SET body_json=?, version=?, updated_at=? WHERE id=?", (json.dumps(body), v, db.now(), p["id"]))
    db.x("INSERT INTO prd_versions(prd_id,version,body_json,changed_by,reason,created_at) VALUES (?,?,?,?,?,?)",
         (p["id"], v, json.dumps(body), "agent", reason, db.now()))
    return {"prd": p["id"], "version": v}


def t_add_requirement(case, topic, text, stakeholder_id):
    """Append-only. If an existing non-superseded requirement on the same topic says something different,
    the new one is stored as 'conflict' and a human must decide - nothing is overwritten."""
    p = _prd(case)
    existing = db.q("SELECT * FROM requirements WHERE prd_id=? AND lower(topic)=lower(?) AND status IN ('agreed','proposed')",
                    (p["id"], topic))
    rid = db.x("INSERT INTO requirements(prd_id,topic,text,source_user_id,status,created_at) VALUES (?,?,?,?,?,?)",
               (p["id"], topic, text, stakeholder_id, "proposed", db.now()))
    clash = [e for e in existing if e["text"].strip().lower() != text.strip().lower()]
    if clash:
        db.x("UPDATE requirements SET status='conflict', conflicts_with=? WHERE id=?", (clash[0]["id"], rid))
        db.x("INSERT INTO approvals(case_id,artifact_type,artifact_id,approver_role,summary,requested_at) VALUES (?,?,?,?,?,?)",
             (case["id"], "conflict", rid, "pm",
              f"Conflict on '{topic}': #{clash[0]['id']} ({clash[0]['source_user_id']}: {clash[0]['text']}) vs "
              f"#{rid} ({stakeholder_id}: {text})", db.now()))
        db.notify(case["id"], f"Requirement conflict on '{topic}' needs a decision", role="pm")
        return {"requirement": rid, "status": "conflict", "conflicts_with": clash[0],
                "note": "Existing requirement kept unchanged. Escalated to PM for a decision."}
    return {"requirement": rid, "status": "proposed"}


def t_request_approval(case, artifact_type, approver_role, summary):
    aid = None
    if artifact_type == "prd":
        aid = _prd(case)["id"]
        db.x("UPDATE prds SET status='pending_approval' WHERE id=?", (aid,))
    ap = db.x("INSERT INTO approvals(case_id,artifact_type,artifact_id,approver_role,summary,requested_at) VALUES (?,?,?,?,?,?)",
              (case["id"], artifact_type, aid, approver_role, summary, db.now()))
    db.x("UPDATE cases SET status='awaiting_approval' WHERE id=?", (case["id"],))
    db.notify(case["id"], f"Approval needed: {summary}", role=approver_role)
    return {"approval": ap, "status": "pending"}


def _obj(props, req):
    return {"type": "object", "properties": props, "required": req}


S = {"type": "string"}
REGISTRY = {
    "ask_user": (t_ask_user, "Ask the requester ONE focused follow-up question. Ends your turn.",
                 _obj({"question": S, "why": S}, ["question"])),
    "reply": (t_reply, "Send a message to the requester (status, explanation, outcome). Ends your turn.",
              _obj({"message": S}, ["message"])),
    "record_facts": (t_record_facts, "Persist facts learned so far (case memory). Use before asking more questions.",
                     _obj({"facts": {"type": "array", "items": _obj({"key": S, "value": S}, ["key", "value"])}}, ["facts"])),
    "classify": (t_classify, f"Set/revise classification. type in {CASE_TYPES}.",
                 _obj({"type": S, "confidence": {"type": "number"}, "rationale": S}, ["type", "confidence", "rationale"])),
    "search_knowledge": (t_search_knowledge, "Search past bugs, docs, PRDs, business/compliance rules, lessons; also similar cases.",
                         _obj({"query": S, "kinds": {"type": "array", "items": S}}, ["query"])),
    "mark_duplicate": (t_mark_duplicate, "Link this case to an existing case it duplicates.",
                       _obj({"duplicate_of": {"type": "integer"}, "reason": S}, ["duplicate_of", "reason"])),
    "list_files": (t_list_files, "List CollectPro source/config/log files and DB tables.", _obj({}, [])),
    "read_file": (t_read_file, "Read a CollectPro file (relative path).", _obj({"path": S}, ["path"])),
    "read_logs": (t_read_logs, "Grep CollectPro application logs.", _obj({"pattern": S, "limit": {"type": "integer"}}, [])),
    "query_db": (t_query_db, "Run one read-only SELECT on CollectPro DB (payments, agents, finance_reconciliation).",
                 _obj({"sql": S}, ["sql"])),
    "call_api": (t_call_api, "Call CollectPro API: /dashboard/summary (day), /dashboard/leaderboard (day), /dialer/can_call (utc_time ISO).",
                 _obj({"endpoint": S, "day": S, "utc_time": S}, ["endpoint"])),
    "write_file": (t_write_file, "Overwrite an application .py file in YOUR PRIVATE WORKSPACE with full new content.",
                   _obj({"path": S, "content": S, "reason": S}, ["path", "content", "reason"])),
    "run_tests": (t_run_tests, "Run CollectPro test suite in your workspace.", _obj({}, [])),
    "create_pull_request": (t_create_pull_request, "Open a PR for human review. Only allowed after tests pass.",
                            _obj({"title": S, "root_cause": S, "description": S}, ["title", "root_cause", "description"])),
    "create_ticket": (t_create_ticket, "Create an engineering/ops ticket. kind: bug|feature|enhancement|config|task.",
                      _obj({"kind": S, "title": S, "description": S, "assignee_role": S, "priority": S, "depends_on": S},
                           ["kind", "title", "description", "assignee_role"])),
    "escalate": (t_escalate, "Escalate to an engineer with complete investigation details.",
                 _obj({"summary": S, "evidence": S, "hypotheses": S, "attempts": S}, ["summary", "evidence", "hypotheses", "attempts"])),
    "update_prd": (t_update_prd, "Update PRD sections (versioned). Section names: problem, affected_users, business_impact, "
                                 "current_capabilities, proposed_solution, alternatives_considered, edge_cases, open_questions, "
                                 "acceptance_criteria, success_metrics, dependencies, out_of_scope.",
                   _obj({"sections": {"type": "array", "items": _obj({"name": S, "content": S}, ["name", "content"])},
                         "reason": S}, ["sections", "reason"])),
    "add_requirement": (t_add_requirement, "Record a stakeholder requirement under a short topic key. Append-only; conflicts are flagged, never overwritten.",
                        _obj({"topic": S, "text": S, "stakeholder_id": S}, ["topic", "text", "stakeholder_id"])),
    "request_approval": (t_request_approval, "Request human approval. artifact_type: prd|config_change.",
                         _obj({"artifact_type": S, "approver_role": S, "summary": S}, ["artifact_type", "approver_role", "summary"])),
}


def schemas():
    return [{"type": "function", "function": {"name": n, "description": d, "parameters": p}}
            for n, (_, d, p) in REGISTRY.items()]


def run(case, name, args):
    if name not in REGISTRY:
        raise ToolError(f"unknown tool {name}")
    fn = REGISTRY[name][0]
    return fn(case, **args)

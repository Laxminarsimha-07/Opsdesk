"""The agent loop. No hardcoded workflow: the model chooses tools each step; code enforces guardrails.

Context management: the model sees (1) the system prompt, (2) a compact CASE STATE block rebuilt
from the DB every turn (facts, classification, open questions, artifacts, prior decisions), and
(3) only the last N messages. Long conversations therefore stay cheap, and memory survives restarts.
"""
import json
import time

from . import db, tools
from .llm import LLM, LLMError

MAX_STEPS = 14
HISTORY_WINDOW = 24
CASE_BUDGET_USD = float(__import__("os").environ.get("CASE_BUDGET_USD", "0.50"))

SYSTEM = """You are Opsdesk, an autonomous product & engineering agent for CollectPro (a debt-collection platform).
Business users describe problems in plain language. You own each case until it is closed.

How you work:
1. Understand intent. Check CASE STATE first - never ask for something already known. Record new facts with record_facts.
2. Search knowledge (past bugs, docs, compliance rules, lessons, similar cases) early.
3. Ask ONE sharp follow-up question at a time only when the answer changes what you do next. Challenge vague or
   assumed statements ("incorrect" compared to what? which day? which source of truth?). Stop asking once you can act.
4. Classify (bug | feature | enhancement | config_or_operational | duplicate) with a rationale. Revisit when evidence changes;
   say explicitly when you change your mind and why.
5. BUG: gather expected vs actual, reproduce via call_api/query_db, read logs and code, find root cause. Fix in your
   workspace with write_file, run_tests. Open a PR only when tests pass. If tests fail: read the failure, question your
   assumption, try again. After repeated failure, escalate with evidence, hypotheses and what you tried.
   A ticket is NOT the default - resolve it yourself when you can. Never change production; config changes need approval.
6. REQUIREMENT: act as a PM. Find the underlying business problem, affected users, impact, existing capabilities,
   alternatives, edge cases. Do not invent numbers or assume the solution. Build the PRD with update_prd, record stakeholder
   asks with add_requirement (conflicts are never overwritten - surface them), define acceptance criteria and measurable
   metrics, request_approval from pm, then create engineering tickets.
7. If behaviour is intentional (e.g. a compliance rule), explain it with evidence instead of "fixing" it, and offer the
   legitimate path (e.g. a policy-change request with approval).
8. End every turn with ask_user or reply. Be concise; cite evidence (file, log line, query result).
"""


def _state_block(case):
    prs = db.q("SELECT id,title,status FROM pull_requests WHERE case_id=?", (case["id"],))
    tks = db.q("SELECT id,kind,title,status FROM tickets WHERE case_id=?", (case["id"],))
    prd = db.one("SELECT id,version,status,body_json FROM prds WHERE case_id=?", (case["id"],))
    reqs = db.q("SELECT r.id,r.topic,r.text,r.source_user_id,r.status,r.conflicts_with FROM requirements r "
                "JOIN prds p ON p.id=r.prd_id WHERE p.case_id=?", (case["id"],))
    aps = db.q("SELECT id,artifact_type,status,decided_by,note FROM approvals WHERE case_id=?", (case["id"],))
    hist = db.q("SELECT type,confidence,rationale FROM classifications WHERE case_id=? ORDER BY id", (case["id"],))
    fb = db.q("SELECT target,verdict,correction FROM feedback WHERE case_id=?", (case["id"],))
    parts = db.q("SELECT u.id,u.name,u.role,u.team FROM participants p JOIN users u ON u.id=p.user_id WHERE case_id=?", (case["id"],))
    st = {"case_id": case["id"], "status": case["status"], "requester": case["requester_id"], "participants": parts,
          "facts": case["facts"], "classification_history": hist, "open_questions_already_asked": case["open_questions"],
          "fix_attempts": case["fix_attempts"], "pull_requests": prs, "tickets": tks, "approvals": aps,
          "requirements": reqs, "human_feedback": fb,
          "prd": {"id": prd["id"], "version": prd["version"], "status": prd["status"],
                  "body": json.loads(prd["body_json"])} if prd else None}
    return "CASE STATE (authoritative memory):\n" + json.dumps(st, default=str)


def _history(case_id):
    rows = db.q("SELECT * FROM messages WHERE case_id=? ORDER BY id", (case_id,))[-HISTORY_WINDOW:]
    # never start the window on an orphan tool message
    while rows and rows[0]["role"] == "tool":
        rows.pop(0)
    out = []
    for r in rows:
        m = {"role": r["role"], "content": r["content"] or ""}
        if r["tool_calls_json"]:
            m["tool_calls"] = json.loads(r["tool_calls_json"])
        if r["role"] == "tool":
            m["tool_call_id"] = r["tool_call_id"]
            m["name"] = r["name"]
        if r["role"] == "user" and r["author_id"]:
            m["content"] = f"[{r['author_id']}] {m['content']}"
        out.append(m)
    return out


def _save(case_id, role, content, author=None, tool_calls=None, tool_call_id=None, name=None):
    db.x("INSERT INTO messages(case_id,role,author_id,content,tool_calls_json,tool_call_id,name,created_at) VALUES (?,?,?,?,?,?,?,?)",
         (case_id, role, author, content, json.dumps(tool_calls) if tool_calls else None, tool_call_id, name, db.now()))


def handle_message(case_id, user, text, llm=None):
    llm = llm or LLM()
    db.x("INSERT OR IGNORE INTO participants(case_id,user_id) VALUES (?,?)", (case_id, user["id"]))
    _save(case_id, "user", text, author=user["id"])
    db.audit(case_id, user["id"], "user_message", {"text": text})
    return run_turn(case_id, llm)


def run_turn(case_id, llm):
    for step in range(MAX_STEPS):
        case = db.get_case(case_id)
        if case["cost_usd"] > CASE_BUDGET_USD:
            return _finish(case_id, "This case has hit its AI cost budget. I've escalated it to a human.", escalate=True)
        msgs = [{"role": "system", "content": SYSTEM}, {"role": "system", "content": _state_block(case)}] + _history(case_id)
        try:
            msg, usage = llm.chat(msgs, tools.schemas())
        except LLMError as e:
            db.audit(case_id, "agent", "llm_error", {"error": str(e)}, ok=False)
            db.x("UPDATE cases SET status='awaiting_ai' WHERE id=?", (case_id,))
            return {"reply": f"The AI service is unavailable right now ({e}). Your message is saved; retry later.", "error": True}
        db.x("UPDATE cases SET tokens_in=tokens_in+?, tokens_out=tokens_out+?, cost_usd=cost_usd+?, llm_calls=llm_calls+1,"
             " updated_at=? WHERE id=?", (usage["tokens_in"], usage["tokens_out"], usage["cost_usd"], db.now(), case_id))
        db.audit(case_id, "agent", "llm_call", {"step": step}, **usage)
        calls = msg.get("tool_calls") or []
        if not calls:  # plain text answer - treat as reply
            return _finish(case_id, msg.get("content") or "(no response)")
        _save(case_id, "assistant", msg.get("content") or "", tool_calls=calls)
        end_reply = None
        for call in calls:
            name = call["function"]["name"]
            t0 = time.time()
            try:
                args = json.loads(call["function"].get("arguments") or "{}")
                result = tools.run(db.get_case(case_id), name, args)
                ok = True
            except Exception as e:  # tool errors go back to the model so it can recover
                args = locals().get("args", {})
                result, ok = {"error": str(e)}, False
            db.audit(case_id, "agent", f"tool:{name}", {"args": args, "result": result},
                     latency_ms=int((time.time() - t0) * 1000), ok=ok)
            if isinstance(result, dict) and result.pop("_end_turn", False):
                end_reply = result.pop("_reply")
            _save(case_id, "tool", json.dumps(result, default=str)[:6000], tool_call_id=call["id"], name=name)
        if end_reply is not None:
            return _finish(case_id, end_reply, saved_tool=True)
    return _finish(case_id, "I couldn't reach a conclusion within my step limit, so I've escalated this to an engineer.",
                   escalate=True)


def _finish(case_id, text, escalate=False, saved_tool=False):
    if escalate:
        tools.t_escalate(db.get_case(case_id), "Agent step/budget limit reached", "see audit log", "n/a", "n/a")
    _save(case_id, "assistant", text)
    db.audit(case_id, "agent", "reply", {"text": text})
    return {"reply": text}

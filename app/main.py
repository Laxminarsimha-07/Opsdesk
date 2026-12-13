"""HTTP API + follow-up engine. Run: uvicorn app.main:app"""
import asyncio
import json
import os

from fastapi import Depends, FastAPI, HTTPException
from fastapi.responses import FileResponse
from pydantic import BaseModel

from . import agent, db, knowledge, seed
from .rbac import APPROVAL_PERMISSION, can_view_case, current_user, require

app = FastAPI(title="Opsdesk")
STATIC = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "static")
FOLLOWUP_AFTER_S = int(os.environ.get("FOLLOWUP_AFTER_S", "3600"))


@app.on_event("startup")
async def startup():
    db.connect()
    seed.run()
    asyncio.create_task(_followup_loop())


class Msg(BaseModel):
    text: str


class Decision(BaseModel):
    approve: bool
    note: str = ""
    keep_requirement_id: int | None = None


class TicketUpdate(BaseModel):
    status: str
    blocker: str = ""


class Feedback(BaseModel):
    target: str
    verdict: str
    correction: str = ""


@app.get("/")
def index():
    return FileResponse(os.path.join(STATIC, "index.html"))


@app.get("/api/users")
def users():
    return db.q("SELECT * FROM users")


@app.get("/api/me")
def me(u=Depends(current_user)):
    return u


@app.post("/api/cases")
def create_case(m: Msg, u=Depends(current_user)):
    require(u, "create_case")
    cid = db.x("INSERT INTO cases(title,requester_id,created_at,updated_at) VALUES (?,?,?,?)",
               (m.text[:80], u["id"], db.now(), db.now()))
    db.audit(cid, u["id"], "case_created", {"text": m.text})
    out = agent.handle_message(cid, u, m.text)
    return {"case_id": cid, **out}


@app.get("/api/cases")
def list_cases(u=Depends(current_user)):
    rows = db.q("SELECT id,title,status,type,requester_id,cost_usd,updated_at FROM cases ORDER BY id DESC")
    return [r for r in rows if can_view_case(u, {**r, "id": r["id"]})]


def _case_or_403(cid, u):
    c = db.get_case(cid)
    if not c:
        raise HTTPException(404)
    if not can_view_case(u, c):
        raise HTTPException(403)
    return c


@app.get("/api/cases/{cid}")
def get_case(cid: int, u=Depends(current_user)):
    c = _case_or_403(cid, u)
    msgs = db.q("SELECT role,author_id,content,name,created_at FROM messages WHERE case_id=? AND role IN ('user','assistant') "
                "AND content!='' ORDER BY id", (cid,))
    steps = db.q("SELECT name,content FROM messages WHERE case_id=? AND role='tool' ORDER BY id", (cid,))
    prd = db.one("SELECT * FROM prds WHERE case_id=?", (cid,))
    if prd:
        prd["body"] = json.loads(prd.pop("body_json"))
        prd["requirements"] = db.q("SELECT * FROM requirements WHERE prd_id=?", (prd["id"],))
    return {"case": c, "messages": msgs, "tool_steps": steps[-30:],
            "classifications": db.q("SELECT * FROM classifications WHERE case_id=?", (cid,)),
            "tickets": db.q("SELECT * FROM tickets WHERE case_id=?", (cid,)),
            "pull_requests": db.q("SELECT * FROM pull_requests WHERE case_id=?", (cid,)),
            "approvals": db.q("SELECT * FROM approvals WHERE case_id=?", (cid,)), "prd": prd}


@app.post("/api/cases/{cid}/messages")
def post_message(cid: int, m: Msg, u=Depends(current_user)):
    c = db.get_case(cid)
    if not c:
        raise HTTPException(404)
    return agent.handle_message(cid, u, m.text)


@app.post("/api/approvals/{aid}")
def decide(aid: int, d: Decision, u=Depends(current_user)):
    a = db.one("SELECT * FROM approvals WHERE id=?", (aid,))
    if not a or a["status"] != "pending":
        raise HTTPException(400, "not pending")
    require(u, APPROVAL_PERMISSION[a["artifact_type"]])
    st = "approved" if d.approve else "rejected"
    db.x("UPDATE approvals SET status=?, decided_by=?, note=?, decided_at=? WHERE id=?", (st, u["id"], d.note, db.now(), aid))
    if a["artifact_type"] == "pr":
        db.x("UPDATE pull_requests SET status=? WHERE id=?", ("merged" if d.approve else "rejected", a["artifact_id"]))
        db.x("UPDATE cases SET status=? WHERE id=?", ("awaiting_validation" if d.approve else "investigating", a["case_id"]))
    elif a["artifact_type"] == "prd":
        db.x("UPDATE prds SET status=? WHERE id=?", ("approved" if d.approve else "draft", a["artifact_id"]))
        db.x("UPDATE requirements SET status='agreed' WHERE prd_id=? AND status='proposed'", (a["artifact_id"],))
    elif a["artifact_type"] == "conflict":
        r = db.one("SELECT * FROM requirements WHERE id=?", (a["artifact_id"],))
        keep = d.keep_requirement_id or (r["id"] if d.approve else r["conflicts_with"])
        drop = r["conflicts_with"] if keep == r["id"] else r["id"]
        db.x("UPDATE requirements SET status='agreed', decided_by=?, decision_note=? WHERE id=?", (u["id"], d.note, keep))
        db.x("UPDATE requirements SET status='superseded', decided_by=?, decision_note=? WHERE id=?", (u["id"], d.note, drop))
    db.audit(a["case_id"], u["id"], f"approval_{st}", {"approval": a, "note": d.note})
    db.notify(a["case_id"], f"{a['artifact_type']} #{a['artifact_id']} {st} by {u['name']}", user_id=_requester(a["case_id"]))
    c = db.get_case(a["case_id"])
    agent._save(c["id"], "user", f"[system] Human decision: {a['artifact_type']} #{a['artifact_id']} {st} by {u['id']}. "
                f"Note: {d.note}. Continue owning the case.", author="system")
    return {"status": st}


def _requester(cid):
    return (db.one("SELECT requester_id FROM cases WHERE id=?", (cid,)) or {}).get("requester_id")


@app.get("/api/tickets")
def tickets(u=Depends(current_user)):
    return db.q("SELECT * FROM tickets ORDER BY id DESC")


@app.post("/api/tickets/{tid}")
def update_ticket(tid: int, t: TicketUpdate, u=Depends(current_user)):
    require(u, "update_ticket")
    tk = db.one("SELECT * FROM tickets WHERE id=?", (tid,))
    db.x("UPDATE tickets SET status=?, blocker=?, updated_at=? WHERE id=?", (t.status, t.blocker, db.now(), tid))
    db.audit(tk["case_id"], u["id"], "ticket_update", {"ticket": tid, "status": t.status, "blocker": t.blocker})
    if t.status == "done":
        db.x("UPDATE cases SET status='awaiting_validation' WHERE id=?", (tk["case_id"],))
        db.notify(tk["case_id"], f"Ticket #{tid} is done. Does this solve your original problem? (validate in the case)",
                  user_id=_requester(tk["case_id"]))
    return {"ok": True}


@app.post("/api/cases/{cid}/validate")
def validate(cid: int, f: Feedback, u=Depends(current_user)):
    """Requester confirms the delivered solution works, or reopens."""
    _case_or_403(cid, u)
    solved = f.verdict == "solved"
    db.x("UPDATE cases SET status=? WHERE id=?", ("closed" if solved else "reopened", cid))
    db.audit(cid, u["id"], "validated" if solved else "reopened", {"comment": f.correction})
    if not solved:
        db.x("UPDATE tickets SET status='reopened' WHERE case_id=? AND status='done'", (cid,))
        return agent.handle_message(cid, u, f"[reopen] The delivered fix did not solve my problem: {f.correction}")
    return {"status": "closed"}


@app.post("/api/cases/{cid}/feedback")
def feedback(cid: int, f: Feedback, u=Depends(current_user)):
    """Human correction of an AI decision. Stored on the case and turned into a reusable lesson."""
    require(u, "give_feedback")
    db.x("INSERT INTO feedback(case_id,user_id,target,verdict,correction,created_at) VALUES (?,?,?,?,?,?)",
         (cid, u["id"], f.target, f.verdict, f.correction, db.now()))
    c = db.get_case(cid)
    knowledge.add("lesson", f"Correction on case #{cid} ({f.target})",
                  f"Original request: {c['title']}. AI said {c['type']}. Human ({u['role']}) said: {f.verdict}. {f.correction}",
                  tags=f"feedback {f.target}", source=f"case:{cid}")
    db.audit(cid, u["id"], "feedback", f.model_dump())
    return {"ok": True}


@app.get("/api/notifications")
def notifications(u=Depends(current_user)):
    return db.q("SELECT * FROM notifications WHERE user_id=? OR role=? ORDER BY id DESC LIMIT 50", (u["id"], u["role"]))


@app.get("/api/approvals")
def approvals(u=Depends(current_user)):
    return db.q("SELECT * FROM approvals WHERE status='pending' ORDER BY id DESC")


@app.get("/api/audit")
def audit(case_id: int | None = None, u=Depends(current_user)):
    require(u, "view_audit")
    if case_id:
        return db.q("SELECT * FROM audit WHERE case_id=? ORDER BY id", (case_id,))
    return db.q("SELECT * FROM audit ORDER BY id DESC LIMIT 200")


@app.get("/api/metrics")
def metrics(u=Depends(current_user)):
    return {
        "cases_by_status": db.q("SELECT status, count(*) n FROM cases GROUP BY status"),
        "cases_by_type": db.q("SELECT type, count(*) n FROM cases GROUP BY type"),
        "llm": db.one("SELECT count(*) calls, sum(tokens_in) tin, sum(tokens_out) tout, round(sum(cost_usd),4) cost, "
                      "avg(latency_ms) avg_latency_ms FROM audit WHERE action='llm_call'"),
        "tool_error_rate": db.one("SELECT round(1.0*sum(1-ok)/max(count(*),1),3) r FROM audit WHERE action LIKE 'tool:%'"),
        "reclassifications": db.one("SELECT count(*) n FROM (SELECT case_id FROM classifications GROUP BY case_id HAVING count(DISTINCT type)>1)"),
        "human_corrections": db.one("SELECT count(*) n FROM feedback"),
    }


@app.post("/api/followups/run")
def followups(u=Depends(current_user)):
    return run_followups(force=True)


def run_followups(force=False):
    """Ownership engine: chase pending approvals, stale tickets, blockers, and unvalidated resolutions."""
    t, cutoff, sent = db.now(), db.now() - (0 if force else FOLLOWUP_AFTER_S), []
    for a in db.q("SELECT * FROM approvals WHERE status='pending' AND coalesce(last_followup_at,requested_at)<?", (cutoff,)):
        db.notify(a["case_id"], f"Reminder: approval pending for {a['artifact_type']} - {a['summary']}", role=a["approver_role"])
        db.x("UPDATE approvals SET last_followup_at=? WHERE id=?", (t, a["id"]))
        sent.append(("approval", a["id"]))
    for tk in db.q("SELECT * FROM tickets WHERE status IN ('open','in_progress','blocked','reopened') AND coalesce(last_followup_at,updated_at)<?", (cutoff,)):
        msg = f"Ticket #{tk['id']} is {tk['status']}" + (f" - blocker: {tk['blocker']}" if tk["blocker"] else "") + ". Update?"
        db.notify(tk["case_id"], msg, role=tk["assignee_role"])
        db.notify(tk["case_id"], f"Progress on your request: ticket #{tk['id']} is {tk['status']}.", user_id=_requester(tk["case_id"]))
        db.x("UPDATE tickets SET last_followup_at=? WHERE id=?", (t, tk["id"]))
        sent.append(("ticket", tk["id"]))
    for c in db.q("SELECT id, requester_id FROM cases WHERE status='awaiting_validation' AND updated_at<?", (cutoff,)):
        db.notify(c["id"], "Please confirm whether the delivered fix solved your problem.", user_id=c["requester_id"])
        sent.append(("validation", c["id"]))
    if sent:
        db.audit(None, "followup_engine", "followups_sent", {"items": sent})
    return {"sent": sent}


async def _followup_loop():
    while True:
        await asyncio.sleep(300)
        try:
            run_followups()
        except Exception as e:  # never let the loop die
            db.audit(None, "followup_engine", "error", {"error": str(e)}, ok=False)

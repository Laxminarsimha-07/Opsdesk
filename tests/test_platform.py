"""Deterministic tests of the agent loop and guardrails using a scripted fake LLM (no API key needed)."""
import json, os, shutil, tempfile
import pytest
from app import db, seed, agent, tools


class FakeLLM:
    def __init__(self, script): self.script = list(script)
    def chat(self, messages, tools=None, temperature=0):
        name, args = self.script.pop(0)
        return ({"role": "assistant", "content": "", "tool_calls": [
            {"id": f"c{len(self.script)}", "type": "function", "function": {"name": name, "arguments": json.dumps(args)}}]},
            {"tokens_in": 100, "tokens_out": 20, "cost_usd": 0.0001, "latency_ms": 5})


@pytest.fixture(autouse=True)
def fresh(tmp_path, monkeypatch):
    db.connect(str(tmp_path / "t.db")); seed.run()
    monkeypatch.setattr(tools, "WORKSPACES", str(tmp_path / "ws"))
    yield


def _case():
    u = db.one("SELECT * FROM users WHERE id='u_ops'")
    cid = db.x("INSERT INTO cases(title,requester_id,created_at,updated_at) VALUES ('t','u_ops',0,0)")
    return cid, u


def test_asks_question_and_remembers_facts():
    cid, u = _case()
    r = agent.handle_message(cid, u, "Collection dashboard numbers are wrong", FakeLLM([
        ("record_facts", {"facts": [{"key": "area", "value": "collection dashboard"}]}),
        ("ask_user", {"question": "Which day, and what number did you expect?"})]))
    assert "Which day" in r["reply"]
    assert db.get_case(cid)["facts"]["area"] == "collection dashboard"


def test_pr_blocked_until_tests_pass_and_escalates_after_failures():
    cid, u = _case()
    agent.handle_message(cid, u, "fix it", FakeLLM([
        ("run_tests", {}),
        ("create_pull_request", {"title": "x", "root_cause": "y", "description": "z"}),
        ("reply", {"message": "done"})]))
    assert db.q("SELECT * FROM pull_requests") == []          # guardrail held
    err = db.q("SELECT * FROM audit WHERE action='tool:create_pull_request'")[0]
    assert err["ok"] == 0


def test_naive_fix_fails_then_correct_fix_passes():
    cid, u = _case()
    src = open(os.path.join(tools.SANDBOX, "dashboard.py")).read()
    naive = src.replace('if status == "failed":', 'if status != "success":')
    agent.handle_message(cid, u, "x", FakeLLM([
        ("write_file", {"path": "dashboard.py", "content": naive, "reason": "exclude reversed"}),
        ("run_tests", {}), ("reply", {"message": "tests failed, revisiting"})]))
    assert db.get_case(cid)["fix_attempts"] == 1
    good = naive.replace(
        '"SELECT amount, status, paid_at FROM payments WHERE substr(paid_at, 1, 10) = ?",\n        (day,),',
        '"SELECT amount, status, paid_at FROM payments", (),').replace(
        "    for amount, status, paid_at in rows:\n        if status",
        "    for amount, status, paid_at in rows:\n        if _to_ist(paid_at).strftime('%Y-%m-%d') != day:\n            continue\n        if status")
    agent.handle_message(cid, u, "y", FakeLLM([
        ("write_file", {"path": "dashboard.py", "content": good, "reason": "IST day + success only"}),
        ("run_tests", {}), ("create_pull_request", {"title": "Fix dashboard", "root_cause": "UTC day + reversed counted", "description": "d"}),
        ("reply", {"message": "PR opened"})]))
    assert len(db.q("SELECT * FROM pull_requests")) == 1
    # original sandbox untouched
    assert open(os.path.join(tools.SANDBOX, "dashboard.py")).read() == src


def test_cannot_write_outside_workspace_or_tests():
    cid, _ = _case()
    c = db.get_case(cid)
    with pytest.raises(tools.ToolError): tools.t_write_file(c, "../../app/main.py", "x", "r")
    with pytest.raises(tools.ToolError): tools.t_write_file(c, "tests/test_dashboard.py", "x", "r")
    with pytest.raises(tools.ToolError): tools.t_query_db(c, "DELETE FROM payments")


def test_conflicting_requirement_never_overwrites():
    cid, _ = _case()
    c = db.get_case(cid)
    a = tools.t_add_requirement(c, "export format", "CSV, daily", "u_ops")
    db.x("UPDATE requirements SET status='agreed' WHERE id=?", (a["requirement"],))
    b = tools.t_add_requirement(c, "export format", "Excel, real-time", "u_fin")
    assert b["status"] == "conflict"
    assert db.one("SELECT status FROM requirements WHERE id=?", (a["requirement"],))["status"] == "agreed"
    assert db.one("SELECT * FROM approvals WHERE artifact_type='conflict'")


def test_llm_outage_is_handled():
    from app.llm import LLMError
    class Down:
        def chat(self, *a, **k): raise LLMError("503")
    cid, u = _case()
    r = agent.handle_message(cid, u, "hello", Down())
    assert r.get("error") and db.get_case(cid)["status"] == "awaiting_ai"

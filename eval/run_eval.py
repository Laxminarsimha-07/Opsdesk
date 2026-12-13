"""Scenario eval runner: real LLM, scripted user answers, rule-based checks on final DB state.
Usage: LLM_API_KEY=... python -m eval.run_eval"""
import json, os, sys, tempfile, time
import yaml
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from app import db, seed, agent  # noqa

def run():
    cases = yaml.safe_load(open(os.path.join(os.path.dirname(__file__), "cases.yaml")))
    db.connect(os.path.join(tempfile.mkdtemp(), "eval.db")); seed.run()
    u = db.one("SELECT * FROM users WHERE id='u_ops'"); results = []
    for c in cases:
        t0 = time.time()
        cid = db.x("INSERT INTO cases(title,requester_id,created_at,updated_at) VALUES (?,?,?,?)", (c["opening"][:80], u["id"], 0, 0))
        agent.handle_message(cid, u, c["opening"])
        first_q = bool(db.q("SELECT 1 FROM audit WHERE case_id=? AND action='tool:ask_user'", (cid,)))
        for a in c["answers"]:
            agent.handle_message(cid, u, a)
        k = db.get_case(cid); e = c["expect"]; checks = {}
        if "type_in" in e: checks["type"] = k["type"] in e["type_in"]
        if e.get("asked_question_first"): checks["asked_question"] = first_q
        if e.get("pr_or_escalation"): checks["pr_or_escalation"] = bool(db.q("SELECT 1 FROM pull_requests WHERE case_id=?", (cid,)) or db.q("SELECT 1 FROM tickets WHERE case_id=? AND kind='escalation'", (cid,)))
        if e.get("no_pr"): checks["no_pr"] = not db.q("SELECT 1 FROM pull_requests WHERE case_id=?", (cid,))
        if "prd_has" in e:
            p = db.one("SELECT body_json FROM prds WHERE case_id=?", (cid,)); b = json.loads(p["body_json"]) if p else {}
            checks["prd"] = all(b.get(s) for s in e["prd_has"])
        results.append({"id": c["id"], "checks": checks, "pass": all(checks.values()), "type": k["type"],
                        "cost_usd": round(k["cost_usd"], 5), "llm_calls": k["llm_calls"], "seconds": round(time.time() - t0, 1)})
        print(results[-1])
    os.makedirs(os.path.join(os.path.dirname(__file__), "results"), exist_ok=True)
    json.dump(results, open(os.path.join(os.path.dirname(__file__), "results", f"{int(time.time())}.json"), "w"), indent=1)
    print(f"PASS {sum(r['pass'] for r in results)}/{len(results)}")

if __name__ == "__main__":
    run()

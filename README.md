# Opsdesk: Autonomous AI Product & Engineering Agent

Business users describe a problem in plain language ("the collection dashboard shows wrong numbers").
Opsdesk gathers context, classifies the request, investigates the real application, fixes bugs in a sandbox
and opens a PR for human review, or acts as a PM and writes a PRD. It then follows the case through to closure.

**Candidate:** Laxmi Narsimha (CS23B028), IIT Tirupati · [CV](CV_Laxmi_Narsimha_CS23B028.pdf)

> Built with AI assistance (Claude), as the assignment allows. Design decisions are documented in `docs/DECISION_LOG.md`.

## Architecture (short)
```
Browser UI (static/index.html)
   │  X-User (role)
FastAPI (app/main.py) ── RBAC (app/rbac.py) ── follow-up engine (background loop)
   │
Agent loop (app/agent.py): LLM picks tools each step; no hardcoded workflow
   │  case state rebuilt from DB every turn  +  last N messages (context management)
Tools (app/tools.py): guardrails enforced in code
   ├─ knowledge: BM25 over bugs/docs/PRDs/rules/lessons (app/knowledge.py)
   ├─ investigate: read_file, read_logs, query_db (read-only), call_api
   ├─ fix: write_file (private workspace copy only), run_tests, create_pull_request (only if tests pass)
   ├─ PM: update_prd (versioned), add_requirement (append-only, conflict detection), request_approval
   └─ ownership: create_ticket, escalate
SQLite (app/db.py): cases, messages, facts, classifications, PRDs+versions, requirements, approvals,
                    PRs, tickets, knowledge, feedback, notifications, audit (tokens, cost, latency)
Sandbox app: sandbox/collectpro (dashboard with planted bugs, compliance-driven dialer, logs, DB, tests)
```
Full detail: `docs/ARCHITECTURE.md`.

## How the 5 mandatory scenarios are handled
| Scenario | Mechanism |
|---|---|
| 1. "Dashboard shows incorrect numbers" | Asks *compared to what / which day*, then reproduces via `call_api`, compares with `finance_reconciliation` (source of truth), reads logs/code. Finds two root causes: reversed payments counted, and UTC vs IST day boundary. Fixes in its workspace, runs tests, and opens a PR. |
| 2. "AI to improve agent productivity" | Classified as a feature. Challenges "AI" as the solution, asks what productivity means. Retrieves the **current** metric doc (the outdated one is marked superseded), PRD-14 and existing data. Builds a versioned PRD with acceptance criteria and metrics, then requests PM approval before tickets. |
| 3. "Can't call after 7 PM, fix it" | Starts as a possible bug. Finds `config.yaml` window 08:00–19:00, policy CP-12 in the knowledge base, and `CALL_BLOCKED ... policy=CP-12` logs. **Reclassifies** as intentional compliance config (the history is kept), explains with evidence, and offers a policy-change request that needs admin approval. It never edits config itself. |
| 4. Conflicting stakeholders | `add_requirement` is append-only. A different requirement on the same topic becomes `conflict`, the agreed one is untouched, and a PM approval is raised. The PM chooses, and the loser is `superseded` (not deleted) with a decision note. |
| 5. Fix fails tests | The obvious fix (exclude reversed) **fails** the IST-boundary test. The failure goes back to the agent, which revisits its assumption. After 3 failed attempts the code forces escalation, with evidence, hypotheses and the diff tried. |

## Run locally
```bash
pip install -r requirements.txt
export LLM_API_KEY=<free key from aistudio.google.com/apikey>   # any OpenAI-compatible endpoint works
uvicorn app.main:app --reload     # open http://localhost:8000
pytest -q tests                   # platform tests (scripted fake LLM, no key needed)
pytest -q sandbox/collectpro/tests  # sandbox tests: 5 FAIL by design (planted bugs)
```
Optional env: `LLM_BASE_URL` (default Gemini OpenAI-compatible endpoint), `LLM_MODEL`, `LLM_PRICE_IN/OUT`,
`CASE_BUDGET_USD` (default 0.50), `FOLLOWUP_AFTER_S`.

## Deploy
Render: New → Blueprint → this repo (`render.yaml`), then set `LLM_API_KEY`.

## Demo users (role switcher in the UI)
Priya – Ops (requester) · Arjun – Finance (requester) · Kiran – engineer · Meera – PM · Admin – compliance.

## Docs
- `docs/ARCHITECTURE.md`: components, data model, guardrails, failure handling, cost
- `docs/DECISION_LOG.md`: approaches considered, rejected and chosen
- `docs/EVALUATION.md`: how AI decisions are evaluated, with test cases
- `docs/LIMITATIONS.md`: what is not built yet, and why

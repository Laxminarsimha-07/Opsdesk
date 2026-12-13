# Architecture

## Core idea
**The LLM decides, code enforces.** The model picks the next action from a tool list each step (dynamic, not a
questionnaire or state machine). Safety-critical rules live in code, so a wrong model output cannot bypass them.

## Agent turn
1. A user message is saved, and the requester is added as a participant.
2. The prompt is built: system rules, then a **CASE STATE** block rebuilt from the DB (facts, questions already asked,
   classification history, PRD, requirements, approvals, PRs, tickets, human feedback), then the last 24 messages.
3. The LLM returns tool calls, which are executed one by one. Each call is audited (args, result, latency, ok).
   Tool errors go back to the model as data, so it can recover.
4. The loop repeats until `ask_user` or `reply` ends the turn (max 14 steps, per-case $ budget). Hitting the limit escalates.

## Memory & context
- Long-term memory is structured case state in SQLite, written by `record_facts` and by artifacts. It survives restarts and is cheap to resend.
- Short-term memory is a sliding window of recent messages. The full history stays in the DB and the audit log.
- Organisational memory is the knowledge table: rules, docs, past bugs, PRDs and lessons from human corrections. Superseded entries are flagged.

## Guardrails (code-level)
| Rule | Where |
|---|---|
| Writes only in the per-case workspace copy; path-escape blocked | `tools._safe` |
| Agent can't edit tests or config | `t_write_file` |
| Read-only SQL (SELECT, `mode=ro`) | `t_query_db` |
| PR requires a passing test run | `t_create_pull_request` |
| Forced escalation after 3 failed fix attempts | `t_run_tests` |
| No self-approval: approvals are human API calls checked by RBAC | `main.decide` |
| Requirements are append-only; conflicts go to PM | `t_add_requirement` |

## RBAC
requester, engineer, pm and admin (compliance). See the `rbac.PERMISSIONS` matrix. Requesters see only their own or joined cases.

## Ownership
The follow-up engine (every 5 minutes, or "Run follow-ups") reminds approvers, chases stale or blocked tickets, sends
progress to requesters, and asks for validation after delivery. "Reopen" puts the case back to the agent with the reason.

## Observability, failure handling and cost
- The audit table records every LLM call (tokens, cost, latency) and every tool call (args, result, ok). `/api/metrics` aggregates them.
- The LLM client retries with backoff on 429 and 5xx. On outage the case moves to `awaiting_ai`, the message is saved and the user is told.
- Cost controls: a small default model (Gemini Flash), a compact state block instead of full history, top-k=4 retrieval, a step cap and a per-case budget.

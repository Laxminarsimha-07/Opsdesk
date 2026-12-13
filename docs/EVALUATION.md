# AI evaluation

## Layer 1: deterministic guardrail tests (`tests/test_platform.py`, run in CI without an API key)
A scripted fake LLM drives the real agent loop. Current result: **6/6 passing**.
- Asks a question and persists facts (memory)
- PR blocked until tests pass
- Naive fix fails, attempt counted; the correct fix passes and the PR opens; the original sandbox is untouched
- Path escape, test edits and write SQL are denied
- Conflicting requirement never overwrites an agreed one
- LLM outage is handled gracefully

## Layer 2: scenario evals with a real model (`eval/cases.yaml`, `eval/run_eval.py`)
Each case gives an opening message, scripted answers from a simulated user, and **checkable expectations** on the final DB state,
for example: final type ∈ {...}, a question was asked before acting, a PR exists only if tests passed, an escalation exists, a conflict was raised, and no config write was made.
Metrics: pass rate per expectation, reclassification correctness, questions asked, steps, tokens, cost and latency per case.
Status: the runner is written but has **not been run** at submission time (no API key in the build environment). Results go to `eval/results/`.

## Layer 3: production signals
Human corrections (`/feedback`), reopen rate, PR rejection rate, escalation rate and tool error rate, all from `/api/metrics`.
Corrections become "lesson" knowledge entries that are retrieved on similar future cases.

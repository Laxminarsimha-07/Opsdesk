# Decision log

| # | Decision | Considered | Rejected because | Chosen because |
|---|---|---|---|---|
| 1 | Single tool-calling agent loop | Multi-agent (classifier → investigator → PM); LangGraph state machine | More latency and cost; hardcoded graph = "predefined workflow" | One loop, model chooses next step, easy to explain and change live |
| 2 | Guardrails in code, not prompt | Prompt-only rules | LLM can ignore prompts | Tests prove PR-without-tests and path escape are impossible |
| 3 | Structured case state + sliding window | Full transcript every turn; summarisation | Cost grows unbounded; summaries lose facts | Facts persist exactly, prompt stays bounded |
| 4 | SQLite | Postgres, Redis | Ops overhead for a 7-day build | Transactional, zero-ops; swap later |
| 5 | BM25 retrieval | Embeddings + vector DB | Extra cost/infra; domain keywords dominate | Free, explainable; same interface for later swap |
| 6 | OpenAI-compatible client, Gemini Flash default | Vendor SDKs | Lock-in | Free tier, switch provider via env |
| 7 | Sandbox = small real app with tests | Mocked tool responses | Fake investigation | Agent really reads code, queries data, runs pytest |
| 8 | Whole-file writes for fixes | Unified-diff patches | LLMs produce malformed diffs | Reliable; diff generated server-side for PR |
| 9 | Append-only requirements | Overwrite latest | Silent loss of agreed decisions | Conflicts visible and decided by humans |
| 10 | Forced escalation after 3 failures | Unlimited retries | Cost and looping | Bounded, with evidence handed to humans |
| 11 | Header-based demo auth | Full SSO | Out of time scope | RBAC logic is real; identity source is swappable |

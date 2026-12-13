# Known limitations & not yet built (honest status)

- **Real-model scenario evals not yet run.** Guardrail tests pass with a scripted LLM. LLM quality on the 5 scenarios needs a key run.
- **Auth is demo-grade** (X-User header). RBAC checks are real, but identity is not verified. Needs SSO/JWT.
- **PRs are internal records**, not GitHub PRs. "Merge" marks approved; nothing is deployed (by design: no production changes).
- **Single instance** SQLite. Workspaces are on local disk (ephemeral on Render free tier).
- Follow-ups are in-app notifications only (no email/Slack).
- Duplicate detection is BM25 similarity, so paraphrased duplicates may be missed.
- Conflict detection relies on the model choosing the same `topic` key for related requirements.
- No streaming responses; a long turn can take 20–60 s.
- Demo video not included yet.

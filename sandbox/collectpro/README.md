# CollectPro (sandbox application)

A small debt-collection app the Opsdesk agent is allowed to investigate. It is the
"authorised integration" target: the agent can read its source, config, logs and a
read-only copy of its database, call its API, and change code **only in a private
workspace copy**, never here.

| Piece | What it is |
|---|---|
| `dashboard.py` | Collection dashboard numbers. **Has planted defects.** |
| `dialer.py` + `config.yaml` | Calling-window check driven by compliance policy CP-12 (08:00–19:00 IST). Working as designed. |
| `seed.py` | Deterministic data: payments (UTC timestamps), agents, Finance reconciliation (truth). |
| `logs/app.log` | Application logs. |
| `tests/` | Regression tests. Several fail today, on purpose. |

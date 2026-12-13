"""CollectPro - Collection Dashboard service (sandbox application).

This is the *sample application* the Opsdesk agent investigates. It is a small,
realistic stand-in for a debt-collection product: payments are recorded in UTC,
the business operates in IST, and Finance reconciles settled money every day.

It ships with real defects on purpose so the agent has something to find.
Do not "fix" this file by hand - the demo depends on it.
"""
from datetime import datetime, timedelta, timezone

IST = timezone(timedelta(hours=5, minutes=30))


def daily_collection_summary(conn, day: str) -> dict:
    """Total amount collected on a business day (YYYY-MM-DD).

    This is the number shown on the "Collected Today" tile of the dashboard.
    """
    rows = conn.execute(
        "SELECT amount, status, paid_at FROM payments WHERE substr(paid_at, 1, 10) = ?",
        (day,),
    ).fetchall()

    total = 0.0
    count = 0
    for amount, status, paid_at in rows:
        if status == "failed":
            continue
        total += amount
        count += 1

    return {"day": day, "total_collected": round(total, 2), "payment_count": count}


def agent_leaderboard(conn, day: str) -> list:
    """Per-agent collected amount for a day (used by the leaderboard widget)."""
    summary = {}
    rows = conn.execute(
        "SELECT agent_id, amount, status, paid_at FROM payments", ()
    ).fetchall()
    for agent_id, amount, status, paid_at in rows:
        local_day = _to_ist(paid_at).strftime("%Y-%m-%d")
        if local_day != day or status != "success":
            continue
        summary[agent_id] = summary.get(agent_id, 0.0) + amount
    return sorted(
        [{"agent_id": a, "collected": round(v, 2)} for a, v in summary.items()],
        key=lambda r: -r["collected"],
    )


def _to_ist(iso_utc: str) -> datetime:
    dt = datetime.strptime(iso_utc.replace("Z", ""), "%Y-%m-%dT%H:%M:%S")
    return dt.replace(tzinfo=timezone.utc).astimezone(IST)

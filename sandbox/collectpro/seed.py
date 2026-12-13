"""Builds the CollectPro sandbox database with deterministic data.

Tables
  payments(id, account_id, agent_id, amount, status, paid_at)   paid_at is UTC ISO-8601
  agents(agent_id, name, team)
  finance_reconciliation(day, settled_amount, settled_count)  day is an IST business day,
      produced by Finance from bank settlement files (the source of truth for money)
"""
import random
import sqlite3
from datetime import datetime, timedelta, timezone

IST = timezone(timedelta(hours=5, minutes=30))
AGENTS = [("AG-11", "Ravi", "North"), ("AG-14", "Sneha", "North"),
          ("AG-17", "Imran", "South"), ("AG-21", "Divya", "South")]


def build(path: str) -> None:
    rnd = random.Random(42)
    conn = sqlite3.connect(path)
    c = conn.cursor()
    c.executescript(
        """
        DROP TABLE IF EXISTS payments; DROP TABLE IF EXISTS agents;
        DROP TABLE IF EXISTS finance_reconciliation;
        CREATE TABLE agents(agent_id TEXT PRIMARY KEY, name TEXT, team TEXT);
        CREATE TABLE payments(id TEXT PRIMARY KEY, account_id TEXT, agent_id TEXT,
                              amount REAL, status TEXT, paid_at TEXT);
        CREATE TABLE finance_reconciliation(day TEXT PRIMARY KEY, settled_amount REAL,
                                            settled_count INTEGER);
        """
    )
    c.executemany("INSERT INTO agents VALUES (?,?,?)", AGENTS)

    pid = 1000
    payments = []
    for day_offset in range(5):  # IST business days 2026-12-08 .. 2026-12-12
        ist_day = datetime(2026, 12, 8, tzinfo=IST) + timedelta(days=day_offset)
        for _ in range(24):
            # Most payments in business hours; some early morning (00:00-05:30 IST),
            # which is the *previous* calendar day in UTC.
            if rnd.random() < 0.2:
                minute = rnd.randint(0, 5 * 60 + 29)
            else:
                minute = rnd.randint(9 * 60, 21 * 60)
            ts_ist = ist_day + timedelta(minutes=minute)
            ts_utc = ts_ist.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
            r = rnd.random()
            status = "success" if r < 0.8 else ("failed" if r < 0.9 else "reversed")
            amount = float(rnd.choice([500, 750, 1000, 1500, 2000, 2500, 5000]))
            pid += 1
            payments.append((f"pay_{pid}", f"ACC-{rnd.randint(100, 999)}",
                             rnd.choice(AGENTS)[0], amount, status, ts_utc))
    c.executemany("INSERT INTO payments VALUES (?,?,?,?,?,?)", payments)

    # Finance truth: successful payments grouped by IST day.
    recon = {}
    for _id, _acc, _ag, amount, status, ts in payments:
        if status != "success":
            continue
        d = datetime.strptime(ts, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
        day = d.astimezone(IST).strftime("%Y-%m-%d")
        amt, cnt = recon.get(day, (0.0, 0))
        recon[day] = (amt + amount, cnt + 1)
    c.executemany("INSERT INTO finance_reconciliation VALUES (?,?,?)",
                  [(d, round(a, 2), n) for d, (a, n) in sorted(recon.items())])
    conn.commit()
    conn.close()


if __name__ == "__main__":
    import sys
    build(sys.argv[1] if len(sys.argv) > 1 else "collectpro.db")

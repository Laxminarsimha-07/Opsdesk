"""Regression tests for the Collection Dashboard. Run with: pytest sandbox/collectpro/tests"""
import os
import sqlite3
import sys

import pytest

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, HERE)

from dashboard import daily_collection_summary  # noqa: E402
import seed  # noqa: E402


def _conn(rows):
    conn = sqlite3.connect(":memory:")
    conn.execute("CREATE TABLE payments(id TEXT, account_id TEXT, agent_id TEXT, amount REAL,"
                  " status TEXT, paid_at TEXT)")
    conn.executemany("INSERT INTO payments VALUES (?,?,?,?,?,?)", rows)
    return conn


def test_counts_successful_payments():
    conn = _conn([("p1", "A", "AG", 1000, "success", "2026-12-11T06:00:00Z"),
                  ("p2", "A", "AG", 500, "success", "2026-12-11T07:00:00Z")])
    assert daily_collection_summary(conn, "2026-12-11")["total_collected"] == 1500


def test_excludes_failed_payments():
    conn = _conn([("p1", "A", "AG", 1000, "success", "2026-12-11T06:00:00Z"),
                  ("p2", "A", "AG", 900, "failed", "2026-12-11T07:00:00Z")])
    assert daily_collection_summary(conn, "2026-12-11")["total_collected"] == 1000


def test_excludes_reversed_payments():
    """A reversed (bounced) payment is not money collected."""
    conn = _conn([("p1", "A", "AG", 1000, "success", "2026-12-11T06:00:00Z"),
                  ("p2", "A", "AG", 2000, "reversed", "2026-12-11T07:00:00Z")])
    assert daily_collection_summary(conn, "2026-12-11")["total_collected"] == 1000


def test_uses_ist_business_day():
    """20:00 UTC on 10 Dec is 01:30 IST on 11 Dec - it belongs to 11 Dec."""
    conn = _conn([("p1", "A", "AG", 1000, "success", "2026-12-10T20:00:00Z"),
                  ("p2", "A", "AG", 700, "success", "2026-12-11T19:00:00Z")])
    assert daily_collection_summary(conn, "2026-12-11")["total_collected"] == 1000
    assert daily_collection_summary(conn, "2026-12-10")["total_collected"] == 0


@pytest.mark.parametrize("day", ["2026-12-09", "2026-12-10", "2026-12-11"])
def test_matches_finance_reconciliation(tmp_path, day):
    db = tmp_path / "c.db"
    seed.build(str(db))
    conn = sqlite3.connect(db)
    expected = conn.execute("SELECT settled_amount FROM finance_reconciliation WHERE day=?",
                            (day,)).fetchone()[0]
    assert daily_collection_summary(conn, day)["total_collected"] == expected

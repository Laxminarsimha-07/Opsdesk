import os
import sys
from datetime import datetime, timezone

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, HERE)

from dialer import can_call, load_config  # noqa: E402


def test_allows_call_in_window():
    # 10:30 UTC = 16:00 IST
    ok, _ = can_call(datetime(2026, 12, 11, 10, 30, tzinfo=timezone.utc), load_config())
    assert ok


def test_blocks_call_after_7pm_ist():
    # 13:45 UTC = 19:15 IST -> blocked by policy CP-12
    ok, reason = can_call(datetime(2026, 12, 11, 13, 45, tzinfo=timezone.utc), load_config())
    assert not ok and "CP-12" in reason

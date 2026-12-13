"""CollectPro - Dialer service (sandbox application).

Decides whether an agent may place a call to a borrower right now.
The calling window is *configuration*, driven by compliance policy CP-12,
not a hard-coded value.
"""
from datetime import datetime, time
from zoneinfo import ZoneInfo
import os

import yaml

CONFIG_PATH = os.path.join(os.path.dirname(__file__), "config.yaml")


def load_config(path: str = CONFIG_PATH) -> dict:
    with open(path) as f:
        return yaml.safe_load(f)


def can_call(now_utc: datetime, cfg: dict | None = None) -> tuple[bool, str]:
    cfg = cfg or load_config()
    window = cfg["dialer"]["calling_window"]
    tz = ZoneInfo(window["timezone"])
    local = now_utc.astimezone(tz)
    start = time.fromisoformat(window["start"])
    end = time.fromisoformat(window["end"])
    if start <= local.time() < end:
        return True, "within_window"
    return False, (
        f"outside_window local_time={local.strftime('%H:%M')} "
        f"window={window['start']}-{window['end']} policy={cfg['dialer']['policy_ref']}"
    )

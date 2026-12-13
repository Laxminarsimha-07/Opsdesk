"""Role-based access control.

Two separate concerns:
1. What a *human* role may do through the API (PERMISSIONS).
2. What the *agent* may do (AGENT_TOOL_SCOPE + guardrails in tools.py). The agent runs as a
   service identity with sandbox-only scope; it can never approve its own work or touch production.
"""
from fastapi import Header, HTTPException

from . import db

ROLES = ["requester", "engineer", "pm", "admin"]

PERMISSIONS = {
    "create_case":        {"requester", "engineer", "pm", "admin"},
    "view_all_cases":     {"engineer", "pm", "admin"},
    "approve_pr":         {"engineer", "admin"},
    "approve_prd":        {"pm", "admin"},
    "approve_config":     {"admin"},          # compliance-sensitive configuration
    "resolve_conflict":   {"pm", "admin"},
    "update_ticket":      {"engineer", "pm", "admin"},
    "view_audit":         {"engineer", "pm", "admin"},
    "give_feedback":      {"requester", "engineer", "pm", "admin"},
    "run_eval":           {"engineer", "admin"},
    "admin":              {"admin"},
}

# Which approval types each role may decide.
APPROVAL_PERMISSION = {"pr": "approve_pr", "prd": "approve_prd", "config_change": "approve_config",
                       "conflict": "resolve_conflict"}


def can(user: dict, perm: str) -> bool:
    return user is not None and user["role"] in PERMISSIONS.get(perm, set())


def require(user: dict, perm: str):
    if not can(user, perm):
        raise HTTPException(403, f"role '{user['role'] if user else None}' lacks permission '{perm}'")


def current_user(x_user: str = Header(default="u_ops")) -> dict:
    """Demo authentication: the UI sends X-User. Real deployment: replace with SSO/JWT (see LIMITATIONS)."""
    u = db.one("SELECT * FROM users WHERE id=?", (x_user,))
    if not u:
        raise HTTPException(401, "unknown user")
    return u


def can_view_case(user: dict, case: dict) -> bool:
    if can(user, "view_all_cases") or case["requester_id"] == user["id"]:
        return True
    return db.one("SELECT 1 FROM participants WHERE case_id=? AND user_id=?", (case["id"], user["id"])) is not None

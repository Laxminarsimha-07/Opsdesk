"""Seed users and organisational knowledge (docs, rules, past bugs, past PRDs)."""
from . import db, knowledge

USERS = [("u_ops", "Priya (Ops Head)", "requester", "Operations"),
         ("u_fin", "Arjun (Finance)", "requester", "Finance"),
         ("u_eng", "Kiran (Engineer)", "engineer", "Engineering"),
         ("u_pm", "Meera (Product)", "pm", "Product"),
         ("u_admin", "Admin (Compliance)", "admin", "Compliance")]

KB = [
    ("rule", "CP-12 Borrower contact hours (compliance)",
     "Agents may call borrowers only between 08:00 and 19:00 borrower local time (Asia/Kolkata), per RBI Fair Practices "
     "Code for recovery agents. Enforced by dialer.calling_window in config.yaml. Changes need Compliance (admin) approval. "
     "Calls after 19:00 being blocked is intended behaviour.", "dialer calling window 7pm compliance", "Compliance policy v3"),
    ("rule", "Definition of 'Collected' amount",
     "Collected = sum of payments with status 'success' only. 'failed' and 'reversed' (bounced NACH/UPI reversal) are NOT "
     "collected. Business day is IST (Asia/Kolkata); payments are stored in UTC. Finance reconciliation table is the source of truth.",
     "dashboard collection numbers finance reconciliation", "Finance handbook"),
    ("doc", "Collection dashboard overview",
     "Collection dashboard shows Collected Today, payment count and agent leaderboard. Refreshes every 15 minutes. "
     "Data from payments table. Code: dashboard.py.", "dashboard", "Product docs"),
    ("doc", "Reports export (existing capability)",
     "Reports > Export currently supports CSV export of the payments list for a date range, max 31 days. No scheduled exports.",
     "reports download export csv", "Product docs"),
    ("doc", "WhatsApp messaging",
     "WhatsApp reminders go via Gupshup with pre-approved templates. Error 470 = 24-hour session window expired; only "
     "approved templates can be sent outside it.", "whatsapp messages not received", "Product docs"),
    ("bug", "BUG-231 (resolved): leaderboard used UTC day",
     "Agent leaderboard showed early-morning payments on the previous day. Root cause: UTC date used instead of IST. "
     "Fix: convert paid_at to IST before grouping. Fixed in agent_leaderboard().", "timezone ist utc dashboard", "Jira BUG-231"),
    ("prd", "PRD-14 (approved): Agent call-disposition notes",
     "Agents record disposition codes after each call. Metric: % calls with disposition > 95%. Existing data: call logs, "
     "dispositions, promise-to-pay (PTP) records, payment outcomes per agent.", "agent productivity calls disposition", "Confluence"),
    ("doc", "Agent productivity metrics (outdated)",
     "Agent productivity measured by calls per day only.", "agent productivity metrics", "Old wiki 2023"),
]


def run():
    if db.one("SELECT 1 FROM users"):
        return
    for u in USERS:
        db.x("INSERT INTO users VALUES (?,?,?,?)", u)
    ids = {}
    for kind, title, body, tags, src in KB:
        ids[title] = knowledge.add(kind, title, body, tags, src)
    knowledge.add("doc", "Agent productivity metrics (current)",
                  "Agent productivity = right-party contacts per hour, promise-to-pay conversion and kept-PTP rate. "
                  "Calls per day alone is no longer used.", "agent productivity metrics", "Ops wiki 2026",
                  supersedes=ids["Agent productivity metrics (outdated)"])

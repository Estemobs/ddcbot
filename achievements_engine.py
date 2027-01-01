"""Rules of the achievements and automations, without discord.py.

Like casino_engine: the computing and the decisions live here and can be
tested on their own, and the cog only listens to Discord events and applies the
rewards.

An achievement is "reach N on a counter". The counters come from tables that
are already filled elsewhere (invites, economy, casino) or from member_activity,
which the achievements cog keeps up to date itself.
"""

import json
import re
import time

# Each counter can be read in SQL. The query returns a single value.
METRICS = {
    "messages": (
        "Messages sent",
        "SELECT COALESCE(messages, 0) AS v FROM member_activity "
        "WHERE guild_id = ? AND user_id = ?",
    ),
    "voice_minutes": (
        "Minutes in voice",
        "SELECT COALESCE(voice_seconds, 0) / 60 AS v FROM member_activity "
        "WHERE guild_id = ? AND user_id = ?",
    ),
    "reactions": (
        "Reactions added",
        "SELECT COALESCE(reactions, 0) AS v FROM member_activity "
        "WHERE guild_id = ? AND user_id = ?",
    ),
    "seniority_days": (
        "Days on the server",
        "SELECT CAST((unixepoch() - first_seen) / 86400 AS INTEGER) AS v "
        "FROM member_activity WHERE guild_id = ? AND user_id = ?",
    ),
    "invites": (
        "Invites",
        "SELECT COALESCE(invited, 0) AS v FROM invites WHERE guild_id = ? AND user_id = ?",
    ),
    "casino_plays": (
        "Casino plays",
        "SELECT COUNT(*) AS v FROM casino_plays WHERE guild_id = ? AND user_id = ?",
    ),
    # `balances` and `levels` are not scoped per server: the guild_id is accepted
    # then ignored, to keep a single signature.
    "balance": (
        "Balance",
        "SELECT CAST(COALESCE(amount, 0) AS INTEGER) AS v FROM balances "
        "WHERE ? IS NOT NULL AND user_id = ?",
    ),
    "level": (
        "Experience",
        "SELECT COALESCE(xp, 0) AS v FROM levels WHERE ? IS NOT NULL AND user_id = ?",
    ),
}

REWARD_KINDS = ("none", "money", "role")

EVENTS = ("member_join", "member_leave", "message", "reaction_add", "boost", "achievement")
MATCH_TYPES = ("any", "contains", "equals", "regex", "role", "channel")
ACTION_KINDS = ("send_message", "send_dm", "add_role", "remove_role", "add_money", "react")


class AutomationError(Exception):
    """Invalid rule, the message is meant for the user."""


def metric_label(metric: str) -> str:
    spec = METRICS.get(metric)
    return spec[0] if spec else metric


def read_metric(db, metric: str, guild_id: int, user_id: int) -> int:
    """Value of a counter for a member. 0 if unknown or missing."""
    spec = METRICS.get(metric)
    if spec is None:
        return 0
    row = db.fetchone(spec[1], (guild_id, user_id))
    if row is None:
        return 0
    try:
        return int(row["v"] or 0)
    except (TypeError, ValueError):
        return 0


def progress(db, achievement: dict, guild_id: int, user_id: int) -> tuple:
    """(current value, goal, reached?)."""
    value = read_metric(db, achievement["metric"], guild_id, user_id)
    goal = max(1, int(achievement["goal"] or 1))
    return value, goal, value >= goal


def parse_actions(raw) -> list:
    """Actions of an automation: [{kind, ...}]. Ignores what is invalid."""
    if isinstance(raw, list):
        candidate = raw
    else:
        try:
            candidate = json.loads(raw or "[]")
        except (TypeError, ValueError):
            return []
    if not isinstance(candidate, list):
        return []
    actions = []
    for entry in candidate:
        if not isinstance(entry, dict):
            continue
        kind = str(entry.get("kind") or "").strip()
        if kind not in ACTION_KINDS:
            continue
        actions.append({
            "kind": kind,
            "value": str(entry.get("value") or ""),
            "target": str(entry.get("target") or ""),
        })
    return actions


def validate_automation(rule: dict) -> list:
    """Blocking problems of a rule. Empty if it can be used."""
    problems = []
    if rule.get("event") not in EVENTS:
        problems.append(f"Unknown event: {rule.get('event')}")
    if rule.get("match_type") not in MATCH_TYPES:
        problems.append(f"Unknown condition: {rule.get('match_type')}")
    if rule.get("match_type") == "regex":
        try:
            re.compile(rule.get("match_value") or "")
        except re.error as exc:
            problems.append(f"Invalid regular expression: {exc}")
    if not parse_actions(rule.get("actions_json")):
        problems.append("The rule has no valid action.")
    return problems


def matches(rule: dict, *, text: str = "", role_ids=None, channel_id=None) -> bool:
    """Is the condition of the rule met by this context?"""
    match_type = rule.get("match_type") or "any"
    value = (rule.get("match_value") or "").strip()

    if match_type == "any" or not value:
        return True
    if match_type == "contains":
        return value.lower() in (text or "").lower()
    if match_type == "equals":
        return (text or "").strip().lower() == value.lower()
    if match_type == "regex":
        try:
            return re.search(value, text or "", re.IGNORECASE) is not None
        except re.error:
            return False
    if match_type == "role":
        try:
            return int(value) in set(role_ids or [])
        except (TypeError, ValueError):
            return False
    if match_type == "channel":
        try:
            return int(value) == channel_id
        except (TypeError, ValueError):
            return False
    return False


def on_cooldown(rule: dict, now: float = None) -> bool:
    """A rule with a cooldown does not fire again before the delay ends."""
    cooldown = rule.get("cooldown_seconds") or 0
    if cooldown <= 0:
        return False
    now = time.time() if now is None else now
    return (now - (rule.get("last_run") or 0)) < cooldown


def render(template: str, context: dict) -> str:
    """Replace {user}, {server}, {count}, {value}, {name} in an action text."""
    text = template or ""
    for key, value in (context or {}).items():
        text = text.replace("{" + key + "}", str(value))
    return text

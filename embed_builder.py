"""Builds Embed messages from the stored data.

Without discord.py: the rules and the limits of Discord are here, can be tested
on their own, and the dashboard uses them to validate an embed before saving it.

The limits come from the Discord API: beyond them, the message is refused with an
error that is hard to read, hence the validation beforehand.
"""

import json
import re

LIMITS = {
    "title": 256,
    "description": 4096,
    "author_name": 256,
    "footer_text": 2048,
    "field_name": 256,
    "field_value": 1024,
    "fields": 25,
    "content": 2000,
    "total": 6000,
}

HEX_COLOR_RE = re.compile(r"^#?([0-9a-fA-F]{6})$")
DEFAULT_COLOR = 0x5865F2


def parse_color(value) -> int:
    """Colour as an integer. Falls back to the Discord blue if the value is invalid."""
    if isinstance(value, int):
        return value & 0xFFFFFF
    match = HEX_COLOR_RE.match(str(value or "").strip())
    return int(match.group(1), 16) if match else DEFAULT_COLOR


def parse_fields(raw) -> list:
    """Fields of the embed: [{name, value, inline}]. Tolerates broken JSON."""
    if isinstance(raw, list):
        candidate = raw
    else:
        try:
            candidate = json.loads(raw or "[]")
        except (TypeError, ValueError):
            return []
    if not isinstance(candidate, list):
        return []
    fields = []
    for entry in candidate:
        if not isinstance(entry, dict):
            continue
        name = str(entry.get("name") or "").strip()
        value = str(entry.get("value") or "").strip()
        if not name or not value:
            continue  # Discord refuses a field with one empty side
        fields.append({
            "name": name[:LIMITS["field_name"]],
            "value": value[:LIMITS["field_value"]],
            "inline": bool(entry.get("inline")),
        })
    return fields[:LIMITS["fields"]]


def total_length(embed: dict) -> int:
    """Total length, as Discord counts it for its limit of 6000."""
    total = sum(len(str(embed.get(key) or "")) for key in
                ("title", "description", "author_name", "footer_text"))
    for field in parse_fields(embed.get("fields_json")):
        total += len(field["name"]) + len(field["value"])
    return total


def is_empty(embed: dict) -> bool:
    """An embed with no title, description, field nor image is refused by Discord."""
    if any(str(embed.get(key) or "").strip() for key in
           ("title", "description", "author_name", "footer_text",
            "image_url", "thumbnail_url")):
        return False
    return not parse_fields(embed.get("fields_json"))


def validate(embed: dict) -> list:
    """List of the blocking problems. Empty if the embed can be sent."""
    problems = []
    if is_empty(embed) and not str(embed.get("content") or "").strip():
        problems.append("The embed is empty: give at least a title or a description.")
    for key in ("title", "description", "author_name", "footer_text", "content"):
        limit = LIMITS.get(key)
        if limit and len(str(embed.get(key) or "")) > limit:
            problems.append(f"The \"{key}\" field is longer than {limit} characters.")
    if total_length(embed) > LIMITS["total"]:
        problems.append(f"The whole embed is longer than {LIMITS['total']} characters.")
    return problems


def to_payload(embed: dict) -> dict:
    """Data ready to become a discord.Embed, cut to the limits."""
    return {
        "title": str(embed.get("title") or "")[:LIMITS["title"]] or None,
        "description": str(embed.get("description") or "")[:LIMITS["description"]] or None,
        "url": str(embed.get("url") or "") or None,
        "color": parse_color(embed.get("color")),
        "author_name": str(embed.get("author_name") or "")[:LIMITS["author_name"]] or None,
        "author_icon": str(embed.get("author_icon") or "") or None,
        "footer_text": str(embed.get("footer_text") or "")[:LIMITS["footer_text"]] or None,
        "image_url": str(embed.get("image_url") or "") or None,
        "thumbnail_url": str(embed.get("thumbnail_url") or "") or None,
        "fields": parse_fields(embed.get("fields_json")),
        "content": str(embed.get("content") or "")[:LIMITS["content"]] or None,
    }


def render_variables(text: str, guild=None, member=None) -> str:
    """Replace {server}, {count}, {user}: same variables as the welcome messages."""
    if not text:
        return ""
    if guild is not None:
        text = text.replace("{server}", getattr(guild, "name", ""))
        text = text.replace("{count}", str(getattr(guild, "member_count", "") or ""))
    if member is not None:
        text = text.replace("{user}", getattr(member, "mention", ""))
        text = text.replace("{name}", getattr(member, "display_name", ""))
    return text

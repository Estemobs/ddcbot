"""Settings that can be changed by command, as `,<command> <field> <value>`.

The dashboard has forms with ten or fifteen fields. Turning them into
positional arguments would give commands nobody can type, so each module
declares its fields here, and a single mechanism reads, validates and
describes them. This is also what makes the web and the commands accept the same
values.

No dependency on discord.py: can be tested on its own.
"""

import re

HEX_COLOR_RE = re.compile(r"^#?([0-9a-fA-F]{6})$")
# <#123>, <@&123> or 123: whatever a user pastes from Discord is accepted.
MENTION_RE = re.compile(r"^<[#@][&!]?(\d+)>$|^(\d+)$")

TRUE_WORDS = {"1", "on", "oui", "yes", "true", "actif", "active", "activer"}
FALSE_WORDS = {"0", "off", "non", "no", "false", "inactif", "desactive", "desactiver"}


class FieldError(Exception):
    """Rejected value, the message is meant for the user."""


class Field:
    """A setting: its type, its description, and what it takes to validate it."""

    __slots__ = ("kind", "label", "choices", "minimum", "maximum")

    def __init__(self, kind: str, label: str, choices=None, minimum=None, maximum=None):
        self.kind = kind
        self.label = label
        self.choices = tuple(choices) if choices else None
        self.minimum = minimum
        self.maximum = maximum

    def hint(self) -> str:
        if self.choices:
            return " | ".join(self.choices)
        if self.kind == "bool":
            return "on | off"
        if self.kind in ("int", "float"):
            bounds = []
            if self.minimum is not None:
                bounds.append(f"≥ {self.minimum:g}")
            if self.maximum is not None:
                bounds.append(f"≤ {self.maximum:g}")
            return ", ".join(bounds) or "number"
        if self.kind == "color":
            return "#RRGGBB"
        if self.kind == "id":
            return "mention or id"
        return "text"


def parse_bool(raw: str) -> int:
    value = (raw or "").strip().lower()
    if value in TRUE_WORDS:
        return 1
    if value in FALSE_WORDS:
        return 0
    raise FieldError("Answer with `on` or `off`.")


def parse_id(raw: str):
    """Discord id from a mention, an id, or nothing."""
    value = (raw or "").strip()
    if value in ("", "-", "aucun", "none"):
        return None
    match = MENTION_RE.match(value)
    if match is None:
        raise FieldError("Give a mention or a numeric id.")
    return int(match.group(1) or match.group(2))


def parse_color(raw: str) -> str:
    match = HEX_COLOR_RE.match((raw or "").strip())
    if match is None:
        raise FieldError("Give a colour in the `#RRGGBB` format.")
    return "#" + match.group(1).upper()


def parse_value(field: Field, raw: str):
    """Converted and validated value, ready to be stored."""
    raw = "" if raw is None else str(raw)
    if field.kind == "bool":
        return parse_bool(raw)
    if field.kind == "id":
        return parse_id(raw)
    if field.kind == "color":
        return parse_color(raw)
    if field.kind in ("int", "float"):
        try:
            number = float(raw.replace(",", ".").strip())
        except ValueError:
            raise FieldError("Give a number.") from None
        if field.minimum is not None and number < field.minimum:
            raise FieldError(f"The value must be ≥ {field.minimum:g}.")
        if field.maximum is not None and number > field.maximum:
            raise FieldError(f"The value must be ≤ {field.maximum:g}.")
        return int(number) if field.kind == "int" else number
    if field.choices:
        value = raw.strip().lower()
        if value not in field.choices:
            raise FieldError("Possible values: " + ", ".join(f"`{c}`" for c in field.choices))
        return value
    return raw.strip()


def apply_field(fields: dict, name: str, raw: str):
    """(field, value) ready for the database. Raises FieldError if the field is unknown."""
    key = (name or "").strip().lower()
    field = fields.get(key)
    if field is None:
        raise FieldError(
            "Unknown field. Available fields: " + ", ".join(f"`{k}`" for k in fields)
        )
    return key, parse_value(field, raw)


def describe_fields(fields: dict, current: dict = None) -> str:
    """List of the fields, with their current value if it is given."""
    current = current or {}
    lines = []
    for key, field in fields.items():
        line = f"`{key}` — {field.label} ({field.hint()})"
        if key in current:
            value = current[key]
            shown = "—" if value in (None, "") else value
            line += f"\n　current: **{shown}**"
        lines.append(line)
    return "\n".join(lines)

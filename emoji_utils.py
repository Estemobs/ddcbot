"""Comparing emojis. No discord.py here."""
import re

_CUSTOM = re.compile(r"<a?:[^:>]*:(\d+)>")


def emoji_key(emoji) -> str:
    """What identifies an emoji, whatever the way it is written.

    A server can rename a custom emoji: only its id is stable. A standard one
    may or may not carry the variation selector (« ❤ » and « ❤️ »).
    """
    text = str(emoji).strip()
    custom = _CUSTOM.fullmatch(text)
    return custom.group(1) if custom else text.replace("\ufe0f", "")

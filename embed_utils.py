"""Embed formatting, with no dependency on discord.py."""

FIELD_LIMIT = 1024  # Discord refuses the whole message beyond this
NAME_LIMIT = 100  # names given by users: an embed title or field name holds 256 with the text around


def chunk_lines(lines, limit: int = FIELD_LIMIT) -> list:
    """Group lines into blocks of at most *limit* characters."""
    chunks = []
    for line in lines:
        line = line[:limit]
        if chunks and len(chunks[-1]) + 1 + len(line) <= limit:
            chunks[-1] += "\n" + line
        else:
            chunks.append(line)
    return chunks


def add_list(embed, name: str, lines):
    """Add a list to the embed, over several fields if it is too long."""
    for index, chunk in enumerate(chunk_lines(lines)):
        embed.add_field(name=name if index == 0 else f"{name} (suite)", value=chunk, inline=False)

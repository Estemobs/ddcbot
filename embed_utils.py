"""Mise en forme des embeds, sans dependance a discord.py."""

FIELD_LIMIT = 1024  # Discord refuses the whole message beyond this


def chunk_lines(lines, limit: int = FIELD_LIMIT) -> list:
    """Regroupe des lignes en blocs d'au plus *limit* caracteres."""
    chunks = []
    for line in lines:
        line = line[:limit]
        if chunks and len(chunks[-1]) + 1 + len(line) <= limit:
            chunks[-1] += "\n" + line
        else:
            chunks.append(line)
    return chunks


def add_list(embed, name: str, lines):
    """Ajoute une liste a l'embed, sur plusieurs champs si elle est trop longue."""
    for index, chunk in enumerate(chunk_lines(lines)):
        embed.add_field(name=name if index == 0 else f"{name} (suite)", value=chunk, inline=False)

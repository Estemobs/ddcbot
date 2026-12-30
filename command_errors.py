"""Answers given to the user when a command fails. No discord.py here."""
import asyncio

import aiohttp

REFUSALS = {
    400: "❌ Discord refuse cette demande : une valeur est trop longue ou hors limites.",
    403: "❌ Discord me refuse cette action : il me manque une permission, "
         "ou mon rôle est placé trop bas dans la liste des rôles.",
    404: "❌ Introuvable sur Discord : identifiant erroné, ou élément déjà supprimé.",
}
RETRY_WINDOW_SECONDS = 86400  # past a day, a late message is no longer worth sending
UNEXPECTED = "❌ Une erreur inattendue est survenue. L'incident a ete journalise."


def is_outage(error: Exception) -> bool:
    """True when Discord could not be reached: the same request may work later.

    A refusal (4xx) is final, except 429 (too many requests).
    """
    status = getattr(error, "status", None)
    if isinstance(status, int):
        return status >= 500 or status == 429
    return isinstance(error, (aiohttp.ClientError, asyncio.TimeoutError, OSError))


def failure_answer(error: Exception, http_error: type) -> str:
    """Tell the user what to fix when the cause is known.

    *http_error* is discord.HTTPException: other libraries also have a `status`.
    """
    if isinstance(error, OverflowError):  # beyond what SQLite or a date can hold
        return "❌ Ce nombre est trop grand."
    if isinstance(error, http_error):
        return REFUSALS.get(error.status, UNEXPECTED)
    return UNEXPECTED

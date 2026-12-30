"""Answers given to the user when a command fails. No discord.py here."""
import asyncio

import aiohttp

REFUSALS = {
    400: "❌ Discord refuses this request: a value is too long or out of range.",
    403: "❌ Discord refuses this action: I am missing a permission, "
         "or my role is too low in the role list.",
    404: "❌ Not found on Discord: wrong id, or already deleted.",
}
RETRY_WINDOW_SECONDS = 86400  # past a day, a late message is no longer worth sending
UNEXPECTED = "❌ An unexpected error occurred. The incident has been logged."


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
        return "❌ This number is too large."
    if isinstance(error, http_error):
        return REFUSALS.get(error.status, UNEXPECTED)
    return UNEXPECTED

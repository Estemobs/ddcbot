"""Answers given to the user when a command fails. No discord.py here."""

REFUSALS = {
    400: "❌ Discord refuse cette demande : une valeur est trop longue ou hors limites.",
    403: "❌ Discord me refuse cette action : il me manque une permission, "
         "ou mon rôle est placé trop bas dans la liste des rôles.",
    404: "❌ Introuvable sur Discord : identifiant erroné, ou élément déjà supprimé.",
}
UNEXPECTED = "❌ Une erreur inattendue est survenue. L'incident a ete journalise."


def failure_answer(error: Exception, http_error: type) -> str:
    """Tell the user what to fix when the cause is known.

    *http_error* is discord.HTTPException: other libraries also have a `status`.
    """
    if isinstance(error, OverflowError):  # beyond what SQLite or a date can hold
        return "❌ Ce nombre est trop grand."
    if isinstance(error, http_error):
        return REFUSALS.get(error.status, UNEXPECTED)
    return UNEXPECTED

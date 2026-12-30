"""Qui le bot a le droit de notifier.

By default the bot pings members only: it repeats what members write (reminders,
AI answers, error messages…), which must not notify everyone. A text written by an
admin asks for more by containing the mention itself.
"""

import discord

MEMBERS_ONLY = discord.AllowedMentions(everyone=False, roles=False)


def asked_by(template: str):
    """Mentions voulues par un texte d'admin, lu avant remplacement de {name} et consorts."""
    template = template or ""
    return discord.AllowedMentions(
        everyone="@everyone" in template or "@here" in template,
        roles="<@&" in template,
    )

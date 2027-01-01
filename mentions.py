"""Who the bot is allowed to notify.

By default the bot pings members only: it repeats what members write (reminders,
AI answers, error messages…), which must not notify everyone. A text written by an
admin asks for more by containing the mention itself.
"""

import discord

MEMBERS_ONLY = discord.AllowedMentions(everyone=False, roles=False)


def asked_by(template: str):
    """Mentions an admin text asks for, read before {name} and the like are replaced."""
    template = template or ""
    return discord.AllowedMentions(
        everyone="@everyone" in template or "@here" in template,
        roles="<@&" in template,
    )

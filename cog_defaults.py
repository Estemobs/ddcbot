"""Values shared by the cogs and the dashboard.

No discord.py here: the dashboard image does not ship it.
"""

# Each kind computes itself from the guild, without any network call.
STATS_KINDS = {
    "members": ("Membres", lambda g, role: g.member_count or len(g.members)),
    "humans": ("Humains", lambda g, role: sum(1 for m in g.members if not m.bot)),
    "bots": ("Bots", lambda g, role: sum(1 for m in g.members if m.bot)),
    "online": ("En ligne", lambda g, role: sum(
        1 for m in g.members if str(getattr(m, "status", "offline")) != "offline")),
    "boosts": ("Boosts", lambda g, role: g.premium_subscription_count or 0),
    "roles": ("Roles", lambda g, role: len(g.roles)),
    "channels": ("Salons", lambda g, role: len(g.channels)),
    "role": ("Role", lambda g, role: len(role.members) if role is not None else 0),
}

DEFAULT_WEBHOOK_EVENTS = {
    "member_join": True,
    "member_leave": True,
    "member_ban": True,
    "member_unban": True,
    "member_warn": True,
    "member_kick": True,
    "message_delete": False,
    "message_edit": False,
    "channel_create": False,
    "channel_delete": False,
    "role_create": False,
    "role_delete": False,
}

DEFAULT_TICKET_CONFIG = {
    "enabled": False,
    "category_id": None,
    "log_channel_id": None,
    "welcome_message": "Bienvenue dans votre ticket. Decrivez votre probleme.",
    "close_message": "Ticket ferme. Merci.",
    "max_open_tickets": 5,
}

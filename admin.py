"""Single source for the list of administration commands.

Used by main.py (global admin gate) and by the permission panel
(cogs/moderation.py) to stay consistent.
"""

ADMIN_COMMANDS = frozenset({
    "modpanel", "warnconfig", "permpanel", "warn", "warns", "clearwarns", "ban", "kick", "clear", "unban",
    "timeout", "untimeout", "slowmode", "lock", "unlock", "addmoney", "removemoney", "reset_money",
    "reset_economy", "clean_leaderboard", "ecopanel", "incomepanel", "gamepanel", "config_work",
    "role_income_add", "role_income_remove", "role_income_edit", "addgame", "deletegame", "addquest",
    "questdel", "questconfig", "clearinventory", "gstart", "gend", "gcancel", "selftest", "logspanel",
    "guildlang", "xpconfig", "xpset", "xptoggle", "reactrole", "reactroles", "reactrolerm", "setwelcome", "setleave",
    "welcomeconfig", "automod", "automodconfig", "badword",
    "mcenable", "mcdisable", "mcconfig", "mcsay", "mcstatus",
    "invleft", "steamconfig",
    "aimod", "aimodconfig", "aimodaction", "aimodthreshold", "aimodignore", "aimodlog",
    "ticketpanel", "ticketconfig", "ticketcategory", "ticketwelcome", "ticketmax", "ticketlog",
    "webhookset", "webhooktoggle", "webhookevent", "webhookconfig", "webhooksend",
    "lockdown", "unlockdown", "lockdownchannel", "unlockdownchannel", "lockdownconfig",
    "lockdownrole", "lockdownlog", "lockdownmassjoin", "lockdownauto",
    "starboard", "starboardclear",
    "plugins", "plugins list", "plugins enable", "plugins disable", "plugins reload",
    # Commands that relied on @commands.has_permissions(manage_guild=True):
    # the decorator bypassed the per-role delegation of the permission panel.
    "setlog", "unsetlog",
    "cmdadd", "cmdedit", "cmdrm", "cmdlist",
    "poll", "pollclose", "pollresults",
    "twitch", "twitchconfig",
    # Writing the server notes: nothing protected it.
    "addtag", "removetag", "tagedit", "tagrename",
    # Casino: creating/editing games, prizes, quests and statistics.
    "addlot", "rmlot", "gamelots", "gameaccess", "casinostats", "inviterewards",
    "shopadd", "shopdel", "shopstats", "shopedit",
    "gameedit", "lotedit", "casinostyle", "achievementconfig", "autoadd", "autodel",
    # Added server modules: configuration reserved for admins.
    "birthdayconfig", "tempvoice", "statschannel", "alerts", "embed", "emoji",
    "achievementadd", "achievementdel", "autos", "autotoggle", "welcomepanel",
})

import json
import discord
from discord.ext import commands


LOG_CATEGORIES = {
    "user_errors": "User errors (invalid argument, permission, cooldown...)",
    "unexpected_errors": "Unexpected errors (bugs, exceptions)",
}

DEFAULT_CATEGORIES = {key: True for key in LOG_CATEGORIES}


def error_report(header: str, details: str, limit: int = 2000) -> str:
    """`header` then the end of `details` in a code block, within Discord's
    message limit. The end of a traceback is the part that names the error."""
    header = header[:limit // 2]
    room = limit - len(header) - len("\n```…```")
    if len(details) > room:
        details = "…" + details[-room:]
    return f"{header}\n```{details}```"


class cmdlogs(commands.Cog):
    """Management of the log channels and categories, per server.

    Commands:
    - setlog [#channel]: enables the logs in the channel (current one by default)
    - unsetlog [#channel]: disables the logs in the channel (current one by default)
    - listlogs: lists the channels and categories configured for the logs
    - logspanel: interactive panel to choose the categories sent to the logs
    """

    def __init__(self, bot, db):
        self.bot = bot
        self.db = db

    def get_guild_config(self, guild_id: int) -> dict:
        row = self.db.fetchone("SELECT config_json FROM logs_config WHERE guild_id = ?", (guild_id,))
        if row is None:
            cfg = {"channels": [], "categories": dict(DEFAULT_CATEGORIES)}
            self.db.execute(
                "INSERT INTO logs_config (guild_id, config_json) VALUES (?, ?)",
                (guild_id, json.dumps(cfg)),
            )
            return cfg

        cfg = json.loads(row["config_json"])
        changed = False
        if "channels" not in cfg:
            cfg["channels"] = []
            changed = True
        categories = cfg.setdefault("categories", {})
        for key, default in DEFAULT_CATEGORIES.items():
            if key not in categories:
                categories[key] = default
                changed = True
        if changed:
            self.save_guild_config(guild_id, cfg)
        return cfg

    def save_guild_config(self, guild_id: int, cfg: dict):
        self.db.execute(
            "INSERT INTO logs_config (guild_id, config_json) VALUES (?, ?) "
            "ON CONFLICT(guild_id) DO UPDATE SET config_json = excluded.config_json",
            (guild_id, json.dumps(cfg)),
        )

    def get_channels(self, guild, category: str):
        """Return the channels configured to receive the given log category."""
        if guild is None or category not in LOG_CATEGORIES:
            return []
        guild_cfg = self.get_guild_config(guild.id)
        if not guild_cfg["categories"].get(category, True):
            return []
        channels = []
        for cid in guild_cfg["channels"]:
            channel = guild.get_channel(cid)
            if channel:
                channels.append(channel)
        return channels

    @commands.command()
    async def setlog(self, ctx, channel: discord.TextChannel = None):
        """Enable the logs in the given channel (or the current one)."""
        channel = channel or ctx.channel
        guild_cfg = self.get_guild_config(ctx.guild.id)
        if channel.id in guild_cfg["channels"]:
            await ctx.send(f"Logs are already enabled in {channel.mention}.")
            return
        guild_cfg["channels"].append(channel.id)
        self.save_guild_config(ctx.guild.id, guild_cfg)
        await ctx.send(f"Logs enabled in {channel.mention}.")

    @commands.command()
    async def unsetlog(self, ctx, channel: discord.TextChannel = None):
        """Disable the logs in the given channel (or the current one)."""
        channel = channel or ctx.channel
        guild_cfg = self.get_guild_config(ctx.guild.id)
        if channel.id not in guild_cfg["channels"]:
            await ctx.send(f"Logs are not enabled in {channel.mention}.")
            return
        guild_cfg["channels"] = [cid for cid in guild_cfg["channels"] if cid != channel.id]
        self.save_guild_config(ctx.guild.id, guild_cfg)
        await ctx.send(f"Logs disabled in {channel.mention}.")

    @commands.command()
    async def listlogs(self, ctx):
        """List the channels and categories configured for the logs on this server."""
        guild_cfg = self.get_guild_config(ctx.guild.id)
        if not guild_cfg["channels"]:
            await ctx.send("No log channel configured for this server.")
            return
        mentions = []
        for cid in guild_cfg["channels"]:
            channel = ctx.guild.get_channel(cid) if ctx.guild else None
            mentions.append(channel.mention if channel else f"<#{cid}>")
        categories = ", ".join(
            f"{label.split(' (')[0]}: {'on' if guild_cfg['categories'].get(key, True) else 'off'}"
            for key, label in LOG_CATEGORIES.items()
        )
        await ctx.send(
            "Configured log channels: " + ", ".join(mentions) + "\nCategories: " + categories
        )

    def build_panel_embed(self, guild):
        guild_cfg = self.get_guild_config(guild.id)
        embed = discord.Embed(title="Logs panel", color=discord.Color.blurple())
        if guild_cfg["channels"]:
            mentions = []
            for cid in guild_cfg["channels"]:
                channel = guild.get_channel(cid)
                mentions.append(channel.mention if channel else f"<#{cid}>")
            embed.add_field(name="Channels", value=", ".join(mentions), inline=False)
        else:
            embed.add_field(name="Channels", value="None (use `,setlog`)", inline=False)

        for key, label in LOG_CATEGORIES.items():
            state = "✅ enabled" if guild_cfg["categories"].get(key, True) else "❌ disabled"
            embed.add_field(name=label, value=state, inline=False)
        return embed

    @commands.command()
    async def logspanel(self, ctx):
        """Open an interactive panel to choose the categories sent to the logs."""
        view = LogsPanelView(self, ctx.guild.id, ctx.author.id)
        await ctx.send(embed=self.build_panel_embed(ctx.guild), view=view)


class LogsPanelView(discord.ui.View):
    def __init__(self, cog: cmdlogs, guild_id: int, author_id: int):
        super().__init__(timeout=300)
        self.cog = cog
        self.guild_id = guild_id
        self.author_id = author_id
        for key, label in LOG_CATEGORIES.items():
            self.add_item(self._make_toggle_button(key, label))

    def _make_toggle_button(self, key: str, label: str):
        short_label = f"Toggle {label.split(' (')[0]}"
        button = discord.ui.Button(label=short_label, style=discord.ButtonStyle.primary, row=0)

        async def callback(interaction: discord.Interaction):
            guild_cfg = self.cog.get_guild_config(self.guild_id)
            guild_cfg["categories"][key] = not guild_cfg["categories"].get(key, True)
            self.cog.save_guild_config(self.guild_id, guild_cfg)
            await interaction.response.edit_message(embed=self.cog.build_panel_embed(interaction.guild), view=self)

        button.callback = callback
        return button

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id != self.author_id:
            await interaction.response.send_message(
                "Only the author of the command can change this panel.",
                ephemeral=True,
            )
            return False
        permissions = interaction.user.guild_permissions
        if not permissions.manage_guild:
            await interaction.response.send_message(
                "Missing permission: Manage Server.",
                ephemeral=True,
            )
            return False
        return True

    @discord.ui.button(label="Log channel = here", style=discord.ButtonStyle.secondary, row=1)
    async def set_log_here(self, interaction: discord.Interaction, button: discord.ui.Button):
        guild_cfg = self.cog.get_guild_config(self.guild_id)
        if interaction.channel_id not in guild_cfg["channels"]:
            guild_cfg["channels"].append(interaction.channel_id)
            self.cog.save_guild_config(self.guild_id, guild_cfg)
        await interaction.response.edit_message(embed=self.cog.build_panel_embed(interaction.guild), view=self)

    @discord.ui.button(label="Close", style=discord.ButtonStyle.danger, row=1)
    async def close_panel(self, interaction: discord.Interaction, button: discord.ui.Button):
        for child in self.children:
            child.disabled = True
        await interaction.response.edit_message(view=self)


def setup(bot, db):
    bot.add_cog(cmdlogs(bot, db))

"""Temporary voice channels.

Joining the "hub" channel creates a voice channel owned by the member, deleted as
soon as it is empty. No external dependency: everything uses the Discord API of the bot.

Commands:
  ,tempvoice                 — state of the configuration
  ,tempvoice hub <id>        — channel that creates a voice channel when joined
  ,tempvoice category <id>   — category where the voice channels are created
  ,tempvoice name <template> — name template, variables {user} and {count}
  ,tempvoice limit <n>       — member limit (0 = unlimited)
  ,tempvoice on | off
  ,voicename <name>          — the owner renames their channel
  ,voicelimit <n>            — the owner changes the limit
"""

import discord
from discord.ext import commands

from embed_utils import FIELD_LIMIT

DEFAULT_TEMPLATE = "{user}'s channel"


class cmdtempvoice(commands.Cog):
    def __init__(self, bot, db):
        self.bot = bot
        self.db = db

    # --- configuration ---

    def get_config(self, guild_id: int) -> dict:
        self.db.execute("INSERT OR IGNORE INTO tempvoice_config (guild_id) VALUES (?)", (guild_id,))
        return dict(self.db.fetchone(
            "SELECT * FROM tempvoice_config WHERE guild_id = ?", (guild_id,)
        ))

    def set_config(self, guild_id: int, **fields):
        self.get_config(guild_id)
        allowed = {"hub_channel_id", "category_id", "name_template", "user_limit", "enabled"}
        fields = {k: v for k, v in fields.items() if k in allowed}
        if not fields:
            return
        sets = ", ".join(f"{k} = ?" for k in fields)
        self.db.execute(
            f"UPDATE tempvoice_config SET {sets} WHERE guild_id = ?",
            list(fields.values()) + [guild_id],
        )

    # --- created channels ---

    def register(self, channel_id: int, guild_id: int, owner_id: int):
        self.db.execute(
            "INSERT OR REPLACE INTO tempvoice_channels (channel_id, guild_id, owner_id) "
            "VALUES (?, ?, ?)",
            (channel_id, guild_id, owner_id),
        )

    def forget(self, channel_id: int):
        self.db.execute("DELETE FROM tempvoice_channels WHERE channel_id = ?", (channel_id,))

    def is_temp(self, channel_id: int) -> bool:
        return self.db.fetchone(
            "SELECT 1 FROM tempvoice_channels WHERE channel_id = ?", (channel_id,)
        ) is not None

    def owner_of(self, channel_id: int):
        row = self.db.fetchone(
            "SELECT owner_id FROM tempvoice_channels WHERE channel_id = ?", (channel_id,)
        )
        return row["owner_id"] if row else None

    def list_channels(self, guild_id: int) -> list:
        return [dict(r) for r in self.db.fetchall(
            "SELECT channel_id, owner_id FROM tempvoice_channels WHERE guild_id = ?", (guild_id,)
        )]

    def render_name(self, template: str, member, count: int = 0) -> str:
        """Name of the channel. Discord cuts it at 100 characters."""
        name = (template or DEFAULT_TEMPLATE)
        name = name.replace("{user}", getattr(member, "display_name", "?"))
        name = name.replace("{count}", str(count))
        return name[:100] or "Temporary channel"

    async def _delete(self, channel):
        try:
            await channel.delete(reason="Empty temporary channel")
        except discord.NotFound:
            pass
        except (discord.Forbidden, discord.HTTPException) as exc:
            # Still registered: the next start tries again
            print(f"[DEBUG] Temporary channel {channel.id} not deleted: {exc}")
            return
        self.forget(channel.id)

    # --- events ---

    @commands.Cog.listener()
    async def on_ready(self):
        """Delete the channels that became empty while the bot was stopped."""
        for guild in self.bot.guilds:
            if guild.unavailable:  # its channels are unknown, not deleted
                continue
            for entry in self.list_channels(guild.id):
                channel = guild.get_channel(entry["channel_id"])
                if channel is None:
                    self.forget(entry["channel_id"])
                elif not channel.voice_states:  # unlike members, needs no member cache
                    await self._delete(channel)

    @commands.Cog.listener()
    async def on_voice_state_update(self, member, before, after):
        if member.bot:
            return
        guild = member.guild
        cfg = self.get_config(guild.id)

        # A temporary channel that becomes empty is deleted.
        if before.channel is not None and before.channel.id != (after.channel.id if after.channel else None):
            if self.is_temp(before.channel.id) and not before.channel.members:
                await self._delete(before.channel)

        if not cfg["enabled"] or not cfg["hub_channel_id"]:
            return
        if after.channel is None or after.channel.id != cfg["hub_channel_id"]:
            return

        # Joining the hub: a channel is created for this member, who is moved there.
        category = guild.get_channel(cfg["category_id"]) if cfg["category_id"] else after.channel.category
        try:
            channel = await guild.create_voice_channel(
                name=self.render_name(cfg["name_template"], member),
                category=category,
                user_limit=cfg["user_limit"] or None,
                reason=f"Temporary channel for {member}",
            )
        except (discord.Forbidden, discord.HTTPException):
            return
        self.register(channel.id, guild.id, member.id)
        try:
            await member.move_to(channel)
        except (discord.Forbidden, discord.HTTPException):
            # The member left meanwhile: nobody will ever empty this channel
            await self._delete(channel)

    # --- commands ---

    @commands.command()
    async def tempvoice(self, ctx, action: str = None, *, value: str = None):
        cfg = self.get_config(ctx.guild.id)
        if action is None:
            hub = ctx.guild.get_channel(cfg["hub_channel_id"]) if cfg["hub_channel_id"] else None
            category = ctx.guild.get_channel(cfg["category_id"]) if cfg["category_id"] else None
            embed = discord.Embed(title="Temporary voice channels",
                                  color=discord.Color.blurple())
            embed.add_field(name="State", value="Enabled" if cfg["enabled"] else "Disabled",
                            inline=True)
            embed.add_field(name="Hub channel", value=hub.name if hub else "Not set", inline=True)
            embed.add_field(name="Category",
                            value=category.name if category else "Same as the hub", inline=True)
            embed.add_field(name="Name template", value=cfg["name_template"][:FIELD_LIMIT], inline=False)
            embed.add_field(name="Limit",
                            value=str(cfg["user_limit"]) if cfg["user_limit"] else "Unlimited",
                            inline=True)
            embed.add_field(name="Active channels",
                            value=str(len(self.list_channels(ctx.guild.id))), inline=True)
            await ctx.send(embed=embed)
            return

        action = action.lower()
        if action == "hub":
            channel = None
            if value and value.strip().isdigit():
                channel = ctx.guild.get_channel(int(value.strip()))
            if not isinstance(channel, discord.VoiceChannel):
                await ctx.send("Usage: `,tempvoice hub <voice channel id>`")
                return
            self.set_config(ctx.guild.id, hub_channel_id=channel.id)
            await ctx.send(f"✅ The **{channel.name}** channel will create the temporary voice channels.")
        elif action in ("categorie", "category"):
            category = None
            if value and value.strip().isdigit():
                category = ctx.guild.get_channel(int(value.strip()))
            if not isinstance(category, discord.CategoryChannel):
                await ctx.send("Usage: `,tempvoice category <category id>`")
                return
            self.set_config(ctx.guild.id, category_id=category.id)
            await ctx.send(f"✅ Voice channels created in **{category.name}**.")
        elif action in ("nom", "name"):
            if not value:
                await ctx.send("Usage: `,tempvoice name {user}'s channel`")
                return
            self.set_config(ctx.guild.id, name_template=value)
            await ctx.send("✅ Name template saved.")
        elif action in ("limite", "limit"):
            if not value or not value.strip().isdigit():
                await ctx.send("Usage: `,tempvoice limit 5` (0 = unlimited)")
                return
            self.set_config(ctx.guild.id, user_limit=int(value.strip()))
            await ctx.send("✅ Limit saved.")
        elif action in ("on", "off"):
            self.set_config(ctx.guild.id, enabled=1 if action == "on" else 0)
            state = "enabled." if action == "on" else "disabled."
            await ctx.send(f"✅ Temporary channels {state}")
        else:
            await ctx.send(
                "Actions: `hub <id>`, `category <id>`, `name <template>`, `limit <n>`, `on`, `off`."
            )

    def _owned_channel(self, ctx):
        """Temporary channel owned by the author, otherwise None."""
        voice = getattr(ctx.author, "voice", None)
        channel = getattr(voice, "channel", None)
        if channel is None or not self.is_temp(channel.id):
            return None
        if self.owner_of(channel.id) != ctx.author.id:
            return None
        return channel

    @commands.command()
    async def voicename(self, ctx, *, name: str):
        """Rename your own temporary channel."""
        channel = self._owned_channel(ctx)
        if channel is None:
            await ctx.send("❌ You must be in a temporary channel that belongs to you.")
            return
        try:
            await channel.edit(name=name[:100])
        except (discord.Forbidden, discord.HTTPException):
            await ctx.send("❌ Could not rename it (Discord allows 2 renames per 10 min).")
            return
        await ctx.send(f"✅ Channel renamed to **{name[:100]}**.")

    @commands.command()
    async def voicelimit(self, ctx, limit: int):
        """Change the member limit of your temporary channel."""
        channel = self._owned_channel(ctx)
        if channel is None:
            await ctx.send("❌ You must be in a temporary channel that belongs to you.")
            return
        if not 0 <= limit <= 99:
            await ctx.send("❌ The limit must be between 0 and 99 (0 = unlimited).")
            return
        try:
            await channel.edit(user_limit=limit or None)
        except (discord.Forbidden, discord.HTTPException):
            await ctx.send("❌ I could not make the change.")
            return
        await ctx.send("✅ Limit updated.")


def setup(bot, db):
    bot.add_cog(cmdtempvoice(bot, db))

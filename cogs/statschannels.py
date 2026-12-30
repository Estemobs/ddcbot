"""Statistics channels: channels whose name shows a live counter.

No external dependency, everything comes from the guild cache.

Discord limits channel renames to 2 per 10 minutes; beyond that the request is
queued and blocks the others. The loop therefore runs every 10 minutes and only
writes when the value changed.

Commands:
  ,statschannel add <channel_id> <type> [template]  — follow a counter
  ,statschannel remove <channel_id>
  ,statschannel list
  ,statschannel refresh                             — force an update
"""

import asyncio

import discord
from discord.ext import commands

from cog_defaults import STATS_KINDS as KINDS

UPDATE_INTERVAL_SECONDS = 600  # 2 renames / 10 min per channel on Discord's side


class cmdstatschannels(commands.Cog):
    def __init__(self, bot, db):
        self.bot = bot
        self.db = db
        self._task = None

    # --- donnees ---

    def add_channel(self, guild_id: int, channel_id: int, kind: str,
                    template: str = "{label} : {value}", role_id: int = None):
        self.db.execute(
            "INSERT INTO stats_channels (channel_id, guild_id, kind, template, role_id) "
            "VALUES (?, ?, ?, ?, ?) ON CONFLICT(channel_id) DO UPDATE SET "
            "kind=excluded.kind, template=excluded.template, role_id=excluded.role_id",
            (channel_id, guild_id, kind, template, role_id),
        )

    def remove_channel(self, guild_id: int, channel_id: int) -> bool:
        cur = self.db.execute(
            "DELETE FROM stats_channels WHERE channel_id = ? AND guild_id = ?", (channel_id, guild_id)
        )
        return bool(cur.rowcount)

    def list_channels(self, guild_id: int) -> list:
        return [dict(r) for r in self.db.fetchall(
            "SELECT * FROM stats_channels WHERE guild_id = ? ORDER BY channel_id", (guild_id,)
        )]

    def remember(self, channel_id: int, value: str, when: float):
        self.db.execute(
            "UPDATE stats_channels SET last_value = ?, last_update = ? WHERE channel_id = ?",
            (value, when, channel_id),
        )

    # --- computation ---

    def compute(self, guild, entry: dict):
        """Value of the counter, or None if the type is unknown."""
        spec = KINDS.get(entry["kind"])
        if spec is None:
            return None
        role = guild.get_role(entry["role_id"]) if entry.get("role_id") else None
        try:
            return spec[1](guild, role)
        except Exception:
            return None

    def render(self, guild, entry: dict):
        """Channel name to apply, or None if the counter cannot be computed."""
        value = self.compute(guild, entry)
        if value is None:
            return None
        spec = KINDS[entry["kind"]]
        label = spec[0]
        if entry["kind"] == "role" and entry.get("role_id"):
            role = guild.get_role(entry["role_id"])
            if role is not None:
                label = role.name
        name = (entry["template"] or "{label} : {value}")
        name = name.replace("{label}", label).replace("{value}", str(value))
        name = name.replace("{server}", guild.name)
        return name[:100]

    # --- loop ---

    async def refresh_guild(self, guild) -> int:
        """Update the channels whose value changed. Returns the number of writes."""
        import time
        updated = 0
        if guild.unavailable:  # its channels look deleted during a Discord outage
            return updated
        for entry in self.list_channels(guild.id):
            channel = guild.get_channel(entry["channel_id"])
            if channel is None:
                self.remove_channel(guild.id, entry["channel_id"])
                continue
            name = self.render(guild, entry)
            if name is None or name == entry["last_value"]:
                continue
            try:
                await channel.edit(name=name, reason="Statistics channel")
            except (discord.Forbidden, discord.HTTPException):
                continue
            self.remember(entry["channel_id"], name, time.time())
            updated += 1
        return updated

    async def _loop(self):
        await self.bot.wait_until_ready()
        while not self.bot.is_closed():
            try:
                for guild in self.bot.guilds:
                    await self.refresh_guild(guild)
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                print(f"[DEBUG] Stats channels loop error: {exc}")
            await asyncio.sleep(UPDATE_INTERVAL_SECONDS)

    @commands.Cog.listener()
    async def on_ready(self):
        if self._task is None or self._task.done():
            self._task = asyncio.create_task(self._loop())

    async def cog_unload(self):
        if self._task is not None:
            self._task.cancel()

    # --- commands ---

    @commands.command()
    async def statschannel(self, ctx, action: str = None, channel_id: str = None,
                           kind: str = None, *, template: str = None):
        """,statschannel add <channel_id> <type> [template] | remove <id> | list | refresh"""
        if action is None or action.lower() == "list":
            entries = self.list_channels(ctx.guild.id)
            if not entries:
                await ctx.send(
                    "No statistics channel. Available types: "
                    + ", ".join(f"`{k}`" for k in KINDS)
                )
                return
            lines = []
            for entry in entries:
                channel = ctx.guild.get_channel(entry["channel_id"])
                current = self.render(ctx.guild, entry) or "?"
                lines.append(
                    f"• `{entry['kind']}` — {channel.name if channel else entry['channel_id']} "
                    f"→ *{current}*"
                )
            await ctx.send(embed=discord.Embed(
                title="📊 Statistics channels",
                description="\n".join(lines),
                color=discord.Color.blurple(),
            ))
            return

        action = action.lower()
        if action == "add":
            if not channel_id or not channel_id.isdigit() or not kind:
                await ctx.send(
                    "Usage: `,statschannel add <channel_id> <type> [template]`\n"
                    "Types : " + ", ".join(f"`{k}`" for k in KINDS)
                )
                return
            kind = kind.lower()
            if kind not in KINDS:
                await ctx.send("Types : " + ", ".join(f"`{k}`" for k in KINDS))
                return
            channel = ctx.guild.get_channel(int(channel_id))
            if channel is None:
                await ctx.send("❌ Channel not found on this server.")
                return
            role_id = ctx.message.role_mentions[0].id if ctx.message.role_mentions else None
            if kind == "role" and role_id is None:
                await ctx.send("For the `role` type, mention the role to count.")
                return
            self.add_channel(ctx.guild.id, channel.id, kind,
                             template or "{label} : {value}", role_id)
            await self.refresh_guild(ctx.guild)
            await ctx.send(f"✅ **{channel.name}** now shows the `{kind}` counter.")
        elif action == "remove":
            if not channel_id or not channel_id.isdigit():
                await ctx.send("Usage: `,statschannel remove <channel_id>`")
                return
            if self.remove_channel(ctx.guild.id, int(channel_id)):
                await ctx.send("✅ Channel removed from the statistics.")
            else:
                await ctx.send("❌ This channel was not followed.")
        elif action == "refresh":
            updated = await self.refresh_guild(ctx.guild)
            await ctx.send(f"✅ {updated} channel(s) updated.")
        else:
            await ctx.send("Actions : `add`, `remove`, `list`, `refresh`.")


def setup(bot, db):
    bot.add_cog(cmdstatschannels(bot, db))

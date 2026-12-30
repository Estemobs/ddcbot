"""Notifications webhook.

Sends automatic notifications to Discord webhooks for the events of the bot
(joins, bans, warns, etc.).
"""

import json

import aiohttp
import discord
from discord.ext import commands

from cog_defaults import DEFAULT_WEBHOOK_EVENTS

MAX_QUOTE = 1000  # an embed field holds 1024 characters


def quote(text: str) -> str:
    text = text or "(no text)"
    return text if len(text) <= MAX_QUOTE else text[:MAX_QUOTE] + "…"


class cmdwebhooks(commands.Cog):
    def __init__(self, bot, db):
        self.bot = bot
        self.db = db
        self._cfg_initialized = set()

    def get_config(self, guild_id: int) -> dict:
        if guild_id not in self._cfg_initialized:
            self._cfg_initialized.add(guild_id)
            self.db.execute(
                "INSERT OR IGNORE INTO webhook_config (guild_id, webhook_url, enabled, events_json) "
                "VALUES (?, NULL, 0, ?)", (guild_id, json.dumps(DEFAULT_WEBHOOK_EVENTS)),
            )
        row = self.db.fetchone(
            "SELECT webhook_url, enabled, events_json FROM webhook_config WHERE guild_id = ?",
            (guild_id,),
        )
        events = DEFAULT_WEBHOOK_EVENTS.copy()
        if row["events_json"]:
            try:
                events.update(json.loads(row["events_json"]))
            except json.JSONDecodeError:
                pass
        return {"webhook_url": row["webhook_url"], "enabled": bool(row["enabled"]), "events": events}

    def save_config(self, guild_id: int, **fields):
        self.get_config(guild_id)
        assignments, values = [], []
        for key, value in fields.items():
            assignments.append(f"{key} = ?")
            if isinstance(value, dict):
                values.append(json.dumps(value))
            else:
                values.append(int(value) if isinstance(value, bool) else value)
        values.append(guild_id)
        self.db.execute(f"UPDATE webhook_config SET {', '.join(assignments)} WHERE guild_id = ?", values)

    async def send_webhook(self, guild_id: int, embed: discord.Embed) -> bool:
        cfg = self.get_config(guild_id)
        if not cfg["enabled"] or not cfg["webhook_url"]:
            return False
        try:
            async with aiohttp.ClientSession() as session:
                webhook = discord.Webhook.from_url(cfg["webhook_url"], session=session)
                await webhook.send(embed=embed)
            return True
        except Exception:
            return False

    @commands.Cog.listener()
    async def on_member_join(self, member: discord.Member):
        cfg = self.get_config(member.guild.id)
        if cfg["events"].get("member_join"):
            embed = discord.Embed(
                title="Member joined",
                description=f"{member.mention} ({member}) joined the server.",
                color=discord.Color.green(),
            )
            embed.set_thumbnail(url=member.display_avatar.url)
            embed.add_field(name="Members", value=str(member.guild.member_count))
            await self.send_webhook(member.guild.id, embed)

    @commands.Cog.listener()
    async def on_member_remove(self, member: discord.Member):
        cfg = self.get_config(member.guild.id)
        if cfg["events"].get("member_leave"):
            embed = discord.Embed(
                title="Member left",
                description=f"**{member}** left the server.",
                color=discord.Color.red(),
            )
            await self.send_webhook(member.guild.id, embed)

    @commands.Cog.listener()
    async def on_member_ban(self, guild: discord.Guild, user: discord.User):
        cfg = self.get_config(guild.id)
        if cfg["events"].get("member_ban"):
            embed = discord.Embed(
                title="Member banned",
                description=f"**{user}** was banned from the server.",
                color=discord.Color.dark_red(),
            )
            await self.send_webhook(guild.id, embed)

    @commands.Cog.listener()
    async def on_member_unban(self, guild: discord.Guild, user: discord.User):
        cfg = self.get_config(guild.id)
        if cfg["events"].get("member_unban"):
            embed = discord.Embed(
                title="Member unbanned",
                description=f"**{user}** was unbanned from the server.",
                color=discord.Color.green(),
            )
            await self.send_webhook(guild.id, embed)

    async def _notify(self, guild_id: int, event: str, title: str, description: str, color, **fields):
        """Send the event if it is enabled; `fields`: fields added to the embed."""
        if not self.get_config(guild_id)["events"].get(event):
            return
        embed = discord.Embed(title=title, description=description, color=color)
        for name, value in fields.items():
            embed.add_field(name=name, value=value, inline=False)
        await self.send_webhook(guild_id, embed)

    @commands.Cog.listener()
    async def on_member_warn(self, member: discord.Member, moderator, reason: str):
        """Emitted by `,warn`."""
        await self._notify(
            member.guild.id, "member_warn", "Member warned",
            f"**{member}** was warned by **{moderator}**.", discord.Color.orange(),
            Raison=quote(reason),
        )

    @commands.Cog.listener()
    async def on_audit_log_entry_create(self, entry):
        """Kicks, by the bot or by hand (needs the "View Audit Log" permission)."""
        if entry.action != discord.AuditLogAction.kick:
            return
        # Already gone from the server: discord.py may only know the id
        target = entry.target
        name = f"**{target}**" if getattr(target, "name", None) else f"<@{target.id}> ({target.id})"
        await self._notify(
            entry.guild.id, "member_kick", "Member kicked",
            f"{name} was kicked by **{entry.user}**.", discord.Color.red(),
            Reason=quote(entry.reason or "No reason given"),
        )

    @commands.Cog.listener()
    async def on_message_delete(self, message: discord.Message):
        if message.guild is None or message.author.bot:
            return
        await self._notify(
            message.guild.id, "message_delete", "Message deleted",
            f"Message from **{message.author}** in {message.channel.mention}.", discord.Color.red(),
            Content=quote(message.content),
        )

    @commands.Cog.listener()
    async def on_message_edit(self, before: discord.Message, after: discord.Message):
        # Discord also reports an edit when it adds a link preview
        if after.guild is None or after.author.bot or before.content == after.content:
            return
        await self._notify(
            after.guild.id, "message_edit", "Message edited",
            f"Message from **{after.author}** in {after.channel.mention}.", discord.Color.blue(),
            Before=quote(before.content), After=quote(after.content),
        )

    @commands.Cog.listener()
    async def on_guild_channel_create(self, channel):
        await self._notify(channel.guild.id, "channel_create", "Channel created",
                           f"**{channel.name}**", discord.Color.green())

    @commands.Cog.listener()
    async def on_guild_channel_delete(self, channel):
        await self._notify(channel.guild.id, "channel_delete", "Channel deleted",
                           f"**{channel.name}**", discord.Color.red())

    @commands.Cog.listener()
    async def on_guild_role_create(self, role: discord.Role):
        await self._notify(role.guild.id, "role_create", "Role created",
                           f"**{role.name}**", discord.Color.green())

    @commands.Cog.listener()
    async def on_guild_role_delete(self, role: discord.Role):
        await self._notify(role.guild.id, "role_delete", "Role deleted",
                           f"**{role.name}**", discord.Color.red())

    @commands.command()
    async def webhookset(self, ctx, url: str = None):
        """Set the webhook URL for the notifications."""
        if url is None:
            await ctx.send("Usage: `,webhookset <URL webhook>`")
            return
        self.save_config(ctx.guild.id, webhook_url=url)
        await ctx.send("✅ Webhook configure.")

    @commands.command()
    async def webhooktoggle(self, ctx, state: str = None):
        """Enable/disable the webhooks (on/off)."""
        if state is None or state.lower() not in ("on", "off"):
            await ctx.send("Usage: `,webhooktoggle on|off`")
            return
        self.save_config(ctx.guild.id, enabled=(state.lower() == "on"))
        await ctx.send(f"✅ Webhooks {'enabled' if state.lower() == 'on' else 'disabled'}.")

    @commands.command()
    async def webhookevent(self, ctx, event: str = None, state: str = None):
        """Enable/disable a webhook event (on/off)."""
        if event is None or event not in DEFAULT_WEBHOOK_EVENTS:
            await ctx.send(f"Available events: {', '.join(DEFAULT_WEBHOOK_EVENTS.keys())}")
            return
        if state is None or state.lower() not in ("on", "off"):
            await ctx.send("Usage: `,webhookevent <event> on|off`")
            return
        cfg = self.get_config(ctx.guild.id)
        events = cfg["events"]
        events[event] = (state.lower() == "on")
        self.save_config(ctx.guild.id, events_json=events)
        await ctx.send(f"✅ Event `{event}` {'enabled' if state.lower() == 'on' else 'disabled'}.")

    @commands.command()
    async def webhookconfig(self, ctx):
        """Show the webhook configuration."""
        cfg = self.get_config(ctx.guild.id)
        embed = discord.Embed(title="Configuration Webhooks", color=discord.Color.blue())
        embed.add_field(name="Active", value="✅" if cfg["enabled"] else "❌", inline=True)
        url_display = "Configured" if cfg["webhook_url"] else "Not configured"
        embed.add_field(name="URL", value=url_display, inline=True)
        events_text = "\n".join(
            f"{'✅' if v else '❌'} {k}" for k, v in cfg["events"].items()
        )
        embed.add_field(name="Events", value=events_text, inline=False)
        await ctx.send(embed=embed)

    @commands.command()
    async def webhooksend(self, ctx, *, message: str = None):
        """Send a test to the webhook."""
        if message is None:
            message = "Test webhook DDCBot"
        cfg = self.get_config(ctx.guild.id)
        if not cfg["webhook_url"]:
            await ctx.send("❌ No webhook configured.")
            return
        embed = discord.Embed(title="Test Webhook", description=message, color=discord.Color.blue())
        if not cfg["enabled"]:
            await ctx.send("❌ Webhooks disabled: `,webhooktoggle on`.")
        elif await self.send_webhook(ctx.guild.id, embed):
            await ctx.send("✅ Message sent to the webhook.")
        else:
            await ctx.send("❌ Sending refused: check the URL with `,webhookset`.")


def setup(bot, db):
    bot.add_cog(cmdwebhooks(bot, db))

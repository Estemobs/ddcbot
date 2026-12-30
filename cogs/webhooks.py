"""Notifications webhook.

Envoie des notifications automatiques vers des webhooks Discord
pour les evenements du bot (joins, bans, warns, etc.).
"""

import json

import aiohttp
import discord
from discord.ext import commands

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


MAX_QUOTE = 1000  # an embed field holds 1024 characters


def quote(text: str) -> str:
    text = text or "(sans texte)"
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
                title="Membre rejoint",
                description=f"{member.mention} ({member}) a rejoint le serveur.",
                color=discord.Color.green(),
            )
            embed.set_thumbnail(url=member.display_avatar.url)
            embed.add_field(name="Membres", value=str(member.guild.member_count))
            await self.send_webhook(member.guild.id, embed)

    @commands.Cog.listener()
    async def on_member_remove(self, member: discord.Member):
        cfg = self.get_config(member.guild.id)
        if cfg["events"].get("member_leave"):
            embed = discord.Embed(
                title="Membre parti",
                description=f"**{member}** a quitte le serveur.",
                color=discord.Color.red(),
            )
            await self.send_webhook(member.guild.id, embed)

    @commands.Cog.listener()
    async def on_member_ban(self, guild: discord.Guild, user: discord.User):
        cfg = self.get_config(guild.id)
        if cfg["events"].get("member_ban"):
            embed = discord.Embed(
                title="Membre banni",
                description=f"**{user}** a ete banni du serveur.",
                color=discord.Color.dark_red(),
            )
            await self.send_webhook(guild.id, embed)

    @commands.Cog.listener()
    async def on_member_unban(self, guild: discord.Guild, user: discord.User):
        cfg = self.get_config(guild.id)
        if cfg["events"].get("member_unban"):
            embed = discord.Embed(
                title="Membre debanni",
                description=f"**{user}** a ete debanni du serveur.",
                color=discord.Color.green(),
            )
            await self.send_webhook(guild.id, embed)

    async def _notify(self, guild_id: int, event: str, title: str, description: str, color, **fields):
        """Envoie l'evenement s'il est active ; `fields` : champs ajoutes a l'embed."""
        if not self.get_config(guild_id)["events"].get(event):
            return
        embed = discord.Embed(title=title, description=description, color=color)
        for name, value in fields.items():
            embed.add_field(name=name, value=value, inline=False)
        await self.send_webhook(guild_id, embed)

    @commands.Cog.listener()
    async def on_member_warn(self, member: discord.Member, moderator, reason: str):
        """Emis par `,warn`."""
        await self._notify(
            member.guild.id, "member_warn", "Membre averti",
            f"**{member}** a ete averti par **{moderator}**.", discord.Color.orange(),
            Raison=quote(reason),
        )

    @commands.Cog.listener()
    async def on_audit_log_entry_create(self, entry):
        """Expulsions, par le bot ou a la main (demande la permission « Voir les logs du serveur »)."""
        if entry.action != discord.AuditLogAction.kick:
            return
        # Already gone from the server: discord.py may only know the id
        target = entry.target
        name = f"**{target}**" if getattr(target, "name", None) else f"<@{target.id}> ({target.id})"
        await self._notify(
            entry.guild.id, "member_kick", "Membre expulse",
            f"{name} a ete expulse par **{entry.user}**.", discord.Color.red(),
            Raison=quote(entry.reason or "Aucune raison fournie"),
        )

    @commands.Cog.listener()
    async def on_message_delete(self, message: discord.Message):
        if message.guild is None or message.author.bot:
            return
        await self._notify(
            message.guild.id, "message_delete", "Message supprime",
            f"Message de **{message.author}** dans {message.channel.mention}.", discord.Color.red(),
            Contenu=quote(message.content),
        )

    @commands.Cog.listener()
    async def on_message_edit(self, before: discord.Message, after: discord.Message):
        # Discord also reports an edit when it adds a link preview
        if after.guild is None or after.author.bot or before.content == after.content:
            return
        await self._notify(
            after.guild.id, "message_edit", "Message modifie",
            f"Message de **{after.author}** dans {after.channel.mention}.", discord.Color.blue(),
            Avant=quote(before.content), Apres=quote(after.content),
        )

    @commands.Cog.listener()
    async def on_guild_channel_create(self, channel):
        await self._notify(channel.guild.id, "channel_create", "Salon cree",
                           f"**{channel.name}**", discord.Color.green())

    @commands.Cog.listener()
    async def on_guild_channel_delete(self, channel):
        await self._notify(channel.guild.id, "channel_delete", "Salon supprime",
                           f"**{channel.name}**", discord.Color.red())

    @commands.Cog.listener()
    async def on_guild_role_create(self, role: discord.Role):
        await self._notify(role.guild.id, "role_create", "Role cree",
                           f"**{role.name}**", discord.Color.green())

    @commands.Cog.listener()
    async def on_guild_role_delete(self, role: discord.Role):
        await self._notify(role.guild.id, "role_delete", "Role supprime",
                           f"**{role.name}**", discord.Color.red())

    @commands.command()
    async def webhookset(self, ctx, url: str = None):
        """Definit l'URL du webhook pour les notifications."""
        if url is None:
            await ctx.send("Usage: `,webhookset <URL webhook>`")
            return
        self.save_config(ctx.guild.id, webhook_url=url)
        await ctx.send("✅ Webhook configure.")

    @commands.command()
    async def webhooktoggle(self, ctx, state: str = None):
        """Active/desactive les webhooks (on/off)."""
        if state is None or state.lower() not in ("on", "off"):
            await ctx.send("Usage: `,webhooktoggle on|off`")
            return
        self.save_config(ctx.guild.id, enabled=(state.lower() == "on"))
        await ctx.send(f"✅ Webhooks {'actives' if state.lower() == 'on' else 'desactives'}.")

    @commands.command()
    async def webhookevent(self, ctx, event: str = None, state: str = None):
        """Active/desactive un evenement webhook (on/off)."""
        if event is None or event not in DEFAULT_WEBHOOK_EVENTS:
            await ctx.send(f"Evenements disponibles: {', '.join(DEFAULT_WEBHOOK_EVENTS.keys())}")
            return
        if state is None or state.lower() not in ("on", "off"):
            await ctx.send("Usage: `,webhookevent <event> on|off`")
            return
        cfg = self.get_config(ctx.guild.id)
        events = cfg["events"]
        events[event] = (state.lower() == "on")
        self.save_config(ctx.guild.id, events_json=events)
        await ctx.send(f"✅ Evenement `{event}` {'active' if state.lower() == 'on' else 'desactive'}.")

    @commands.command()
    async def webhookconfig(self, ctx):
        """Affiche la configuration des webhooks."""
        cfg = self.get_config(ctx.guild.id)
        embed = discord.Embed(title="Configuration Webhooks", color=discord.Color.blue())
        embed.add_field(name="Active", value="✅" if cfg["enabled"] else "❌", inline=True)
        url_display = "Configure" if cfg["webhook_url"] else "Non configure"
        embed.add_field(name="URL", value=url_display, inline=True)
        events_text = "\n".join(
            f"{'✅' if v else '❌'} {k}" for k, v in cfg["events"].items()
        )
        embed.add_field(name="Evenements", value=events_text, inline=False)
        await ctx.send(embed=embed)

    @commands.command()
    async def webhooksend(self, ctx, *, message: str = None):
        """Envoie un test au webhook."""
        if message is None:
            message = "Test webhook DDCBot"
        cfg = self.get_config(ctx.guild.id)
        if not cfg["webhook_url"]:
            await ctx.send("❌ Aucun webhook configure.")
            return
        embed = discord.Embed(title="Test Webhook", description=message, color=discord.Color.blue())
        if not cfg["enabled"]:
            await ctx.send("❌ Webhooks desactives : `,webhooktoggle on`.")
        elif await self.send_webhook(ctx.guild.id, embed):
            await ctx.send("✅ Message envoye au webhook.")
        else:
            await ctx.send("❌ Envoi refuse : verifiez l'URL avec `,webhookset`.")


def setup(bot, db):
    bot.add_cog(cmdwebhooks(bot, db))

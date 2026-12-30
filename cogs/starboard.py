"""Starboard : republie dans un salon dedie les messages qui recoivent assez
de reactions avec l'emoji configure.

Le nombre d'etoiles est relu sur le message Discord a chaque reaction (pas de
compteur maintenu a la main : un retrait/ajout ne peut donc pas le fausser).
"""
import asyncio

import discord
from discord.ext import commands

from emoji_utils import emoji_key

STARBOARD_EMOJI = "🌟"
DEFAULT_MIN_STARS = 5

CONFIG_DEFAULTS = {
    "channel_id": 0,
    "emoji": STARBOARD_EMOJI,
    "min_stars": DEFAULT_MIN_STARS,
    "include_bot_messages": 0,
    "exclude_pinned": 1,
}


def count_stars(message, emoji: str) -> int:
    """Nombre de reactions `emoji` sur le message, hors reaction du bot."""
    for reaction in getattr(message, "reactions", None) or []:
        if emoji_key(reaction.emoji) == emoji_key(emoji):
            return max(0, reaction.count - (1 if getattr(reaction, "me", False) else 0))
    return 0


def parse_on_off(value: str):
    value = (value or "").lower()
    if value in ("on", "oui", "1", "true"):
        return True
    if value in ("off", "non", "0", "false"):
        return False
    return None


class cmdstarboard(commands.Cog):
    def __init__(self, bot, db):
        self.bot = bot
        self.db = db
        self._sync_locks: dict = {}

    # ── Configuration ────────────────────────────────────────────────────────

    def get_starboard_config(self, guild_id: int):
        row = self.db.fetchone("SELECT * FROM starboard_config WHERE guild_id = ?", (guild_id,))
        if not row:
            return None
        cfg = dict(CONFIG_DEFAULTS)
        cfg.update({k: v for k, v in dict(row).items() if v is not None})
        return cfg

    def update_starboard_config(self, guild_id: int, **fields):
        """Met a jour uniquement les champs fournis (les autres sont conserves)."""
        unknown = set(fields) - set(CONFIG_DEFAULTS)
        if unknown:
            raise ValueError(f"Champs inconnus : {sorted(unknown)}")
        cfg = self.get_starboard_config(guild_id) or dict(CONFIG_DEFAULTS)
        cfg.update(fields)
        self.db.execute(
            "INSERT INTO starboard_config "
            "(guild_id, channel_id, emoji, min_stars, include_bot_messages, exclude_pinned) "
            "VALUES (?, ?, ?, ?, ?, ?) "
            "ON CONFLICT(guild_id) DO UPDATE SET "
            "channel_id=excluded.channel_id, emoji=excluded.emoji, min_stars=excluded.min_stars, "
            "include_bot_messages=excluded.include_bot_messages, exclude_pinned=excluded.exclude_pinned",
            (guild_id, cfg["channel_id"], cfg["emoji"], cfg["min_stars"],
             int(bool(cfg["include_bot_messages"])), int(bool(cfg["exclude_pinned"]))),
        )
        return cfg

    # Compatibilite avec l'ancienne API (dashboard, plugins).
    def set_starboard_channel(self, guild_id: int, channel_id: int, **fields):
        return self.update_starboard_config(guild_id, channel_id=channel_id, **fields)

    def set_starboard_settings(self, guild_id: int, **fields):
        return self.update_starboard_config(guild_id, **fields)

    # ── Entrees ──────────────────────────────────────────────────────────────

    def get_entry(self, guild_id: int, message_id: int):
        return self.db.fetchone(
            "SELECT * FROM starboard_entries WHERE guild_id = ? AND message_id = ?",
            (guild_id, message_id),
        )

    def save_entry(self, guild_id: int, message_id: int, stars: int, forwarded_message_id):
        self.db.execute(
            "INSERT INTO starboard_entries "
            "(guild_id, message_id, source_message_id, stars, forwarded_message_id) "
            "VALUES (?, ?, ?, ?, ?) "
            "ON CONFLICT(guild_id, message_id) DO UPDATE SET "
            "stars=excluded.stars, forwarded_message_id=excluded.forwarded_message_id",
            (guild_id, message_id, message_id, stars, forwarded_message_id),
        )

    def delete_entry(self, guild_id: int, message_id: int):
        self.db.execute(
            "DELETE FROM starboard_entries WHERE guild_id = ? AND message_id = ?",
            (guild_id, message_id),
        )

    def is_eligible(self, message, cfg: dict) -> bool:
        if message.author.bot and not cfg["include_bot_messages"]:
            return False
        if message.pinned and cfg["exclude_pinned"]:
            return False
        return True

    # ── Rendu ────────────────────────────────────────────────────────────────

    def build_embed(self, message, stars: int, emoji: str):
        embed = discord.Embed(
            description=(message.content or "")[:3500],
            color=discord.Color.gold(),
            timestamp=message.created_at,
        )
        embed.set_author(name=message.author.display_name, icon_url=message.author.display_avatar.url)
        embed.add_field(name="Source", value=f"[Aller au message]({message.jump_url})", inline=False)
        for attachment in message.attachments[:1]:
            embed.set_image(url=attachment.proxy_url)
        embed.set_footer(text=f"{emoji} {stars} · #{getattr(message.channel, 'name', '?')}")
        return embed

    async def _fetch_forwarded(self, channel, entry):
        if not entry or not entry["forwarded_message_id"]:
            return None
        try:
            return await channel.fetch_message(int(entry["forwarded_message_id"]))
        except discord.NotFound:
            return None
        # Other HTTP errors propagate: treating them as "missing" would post a duplicate.


    async def sync_message(self, message, cfg: dict):
        """Cree, met a jour ou retire l'entree starboard du message."""
        # One lock per message, so concurrent reactions cannot post it twice.
        # The entry holds [lock, users] and is dropped once nobody uses it.
        key = (message.guild.id, message.id)
        slot = self._sync_locks.setdefault(key, [asyncio.Lock(), 0])
        slot[1] += 1
        try:
            async with slot[0]:
                await self._sync_message_locked(message, cfg)
        finally:
            slot[1] -= 1
            if slot[1] == 0:
                self._sync_locks.pop(key, None)

    async def _sync_message_locked(self, message, cfg: dict):
        guild_id = message.guild.id
        board = message.guild.get_channel(cfg["channel_id"]) if cfg["channel_id"] else None
        if board is None or message.channel.id == board.id:
            return
        stars = count_stars(message, cfg["emoji"])
        entry = self.get_entry(guild_id, message.id)
        forwarded = await self._fetch_forwarded(board, entry)

        if stars >= cfg["min_stars"] and self.is_eligible(message, cfg):
            embed = self.build_embed(message, stars, cfg["emoji"])
            if forwarded is not None:
                await forwarded.edit(embed=embed)
            else:
                forwarded = await board.send(embed=embed)
            self.save_entry(guild_id, message.id, stars, forwarded.id)
            return

        if forwarded is not None:
            try:
                await forwarded.delete()
            except (discord.NotFound, discord.HTTPException):
                pass
        if entry is not None:
            self.delete_entry(guild_id, message.id)

    async def _handle_reaction(self, payload):
        if payload.guild_id is None or payload.user_id == self.bot.user.id:
            return
        cfg = self.get_starboard_config(payload.guild_id)
        if cfg is None or not cfg["channel_id"] or emoji_key(payload.emoji) != emoji_key(cfg["emoji"]):
            return
        guild = self.bot.get_guild(payload.guild_id)
        if guild is None:
            return
        channel = guild.get_channel(payload.channel_id) or guild.get_thread(payload.channel_id)
        if channel is None:
            return
        try:
            message = await channel.fetch_message(payload.message_id)
        except (discord.NotFound, discord.Forbidden, discord.HTTPException):
            return
        try:
            await self.sync_message(message, cfg)
        except (discord.Forbidden, discord.HTTPException):
            pass

    @commands.Cog.listener()
    async def on_raw_reaction_add(self, payload):
        await self._handle_reaction(payload)

    @commands.Cog.listener()
    async def on_raw_reaction_remove(self, payload):
        await self._handle_reaction(payload)

    # ── Commandes ────────────────────────────────────────────────────────────

    @commands.command()
    async def starboard(self, ctx, *, arg: str = None):
        """Configure le starboard : `#salon`, `emoji <e>`, `seuil <n>`, `bots on|off`, `epingles on|off`."""
        cfg = self.get_starboard_config(ctx.guild.id)
        if not arg:
            if cfg is None:
                return await ctx.send(
                    "Aucune configuration starboard pour ce serveur. "
                    "Utilisez `,starboard #salon` pour en définir un."
                )
            salon = f"<#{cfg['channel_id']}>" if cfg["channel_id"] else "aucun"
            return await ctx.send(
                "Configuration starboard :\n"
                f"- Salon : {salon}\n"
                f"- Emoji : {cfg['emoji']}\n"
                f"- Seuil : {cfg['min_stars']}\n"
                f"- Inclure les messages de bots : {'Oui' if cfg['include_bot_messages'] else 'Non'}\n"
                f"- Exclure les messages épinglés : {'Oui' if cfg['exclude_pinned'] else 'Non'}"
            )

        args = arg.split()
        key = args[0].lower()

        if ctx.message.channel_mentions:
            channel = ctx.message.channel_mentions[0]
            self.update_starboard_config(ctx.guild.id, channel_id=channel.id)
            return await ctx.send(f"✅ Salon de starboard défini sur {channel.mention}")

        if key == "emoji" and len(args) >= 2:
            self.update_starboard_config(ctx.guild.id, emoji=args[1])
            return await ctx.send(f"✅ Emoji starboard défini sur {args[1]}")

        if key == "seuil" and len(args) >= 2:
            try:
                min_stars = int(args[1])
            except ValueError:
                return await ctx.send("Le seuil doit être un nombre entier.")
            if min_stars < 1:
                return await ctx.send("Le seuil doit être au moins 1.")
            self.update_starboard_config(ctx.guild.id, min_stars=min_stars)
            return await ctx.send(f"✅ Seuil starboard défini sur {min_stars}")

        if key in ("bots", "epingles") and len(args) >= 2:
            value = parse_on_off(args[1])
            if value is None:
                return await ctx.send("Valeur attendue : `on` ou `off`.")
            field = "include_bot_messages" if key == "bots" else "exclude_pinned"
            self.update_starboard_config(ctx.guild.id, **{field: int(value)})
            label = "Inclusion des messages de bots" if key == "bots" else "Exclusion des messages épinglés"
            return await ctx.send(f"✅ {label} {'activée' if value else 'désactivée'}")

        await ctx.send(
            "Usage : `,starboard #salon` · `,starboard emoji ⭐` · `,starboard seuil 5` · "
            "`,starboard bots on|off` · `,starboard epingles on|off`"
        )

    @commands.command()
    async def starboardclear(self, ctx):
        self.db.execute("DELETE FROM starboard_entries WHERE guild_id = ?", (ctx.guild.id,))
        self.db.execute("DELETE FROM starboard_config WHERE guild_id = ?", (ctx.guild.id,))
        await ctx.send("✅ Configuration starboard réinitialisée.")


async def setup(bot, db):
    await bot.add_cog(cmdstarboard(bot, db))

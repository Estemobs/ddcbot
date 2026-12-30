"""Systeme d'urgence / lockdown.

Permet de verrouiller rapidement tous les salons du serveur
(mode nuit / urgence) ou de selectionner les salons a verrouiller.
"""


import discord
from discord.ext import commands


DEFAULT_LOCKDOWN_CONFIG = {
    "lockdown_role_id": None,
    "log_channel_id": None,
    "auto_lockon_mass_join": False,
    "mass_join_threshold": 10,
    "mass_join_window_seconds": 60,
}


class cmdlockdown(commands.Cog):
    def __init__(self, bot, db):
        self.bot = bot
        self.db = db
        self._cfg_initialized = set()
        self._join_tracker = {}

    def get_config(self, guild_id: int) -> dict:
        if guild_id not in self._cfg_initialized:
            self._cfg_initialized.add(guild_id)
            self.db.execute(
                "INSERT OR IGNORE INTO lockdown_config "
                "(guild_id, lockdown_role_id, log_channel_id, auto_lockon_mass_join, mass_join_threshold, mass_join_window_seconds) "
                "VALUES (?, NULL, NULL, 0, 10, 60)", (guild_id,),
            )
        row = self.db.fetchone(
            "SELECT lockdown_role_id, log_channel_id, auto_lockon_mass_join, "
            "mass_join_threshold, mass_join_window_seconds "
            "FROM lockdown_config WHERE guild_id = ?", (guild_id,),
        )
        return {
            "lockdown_role_id": row["lockdown_role_id"],
            "log_channel_id": row["log_channel_id"],
            "auto_lockon_mass_join": bool(row["auto_lockon_mass_join"]),
            "mass_join_threshold": row["mass_join_threshold"],
            "mass_join_window_seconds": row["mass_join_window_seconds"],
        }

    def save_config(self, guild_id: int, **fields):
        self.get_config(guild_id)
        assignments, values = [], []
        for key, value in fields.items():
            assignments.append(f"{key} = ?")
            values.append(int(value) if isinstance(value, bool) else value)
        values.append(guild_id)
        self.db.execute(f"UPDATE lockdown_config SET {', '.join(assignments)} WHERE guild_id = ?", values)

    def _is_locked(self, channel_id: int) -> bool:
        return self.db.fetchone(
            "SELECT 1 FROM lockdown_channels WHERE channel_id = ?", (channel_id,)
        ) is not None

    def _forget_lock(self, channel_id: int):
        self.db.execute("DELETE FROM lockdown_channels WHERE channel_id = ?", (channel_id,))

    async def _write_permission(self, channel, value, reason: str) -> bool:
        """Applique le droit d'ecriture de @everyone : True, False ou None (herite)."""
        overwrites = channel.overwrites_for(channel.guild.default_role)
        overwrites.send_messages = value
        try:
            await channel.set_permissions(
                channel.guild.default_role,
                overwrite=overwrites,
                reason=reason,
            )
            return True
        except (discord.errors.Forbidden, discord.errors.HTTPException):
            return False

    async def _lock(self, channel, reason: str) -> bool:
        current = channel.overwrites_for(channel.guild.default_role).send_messages
        was_locked = self._is_locked(channel.id)
        # Already locked by the bot: keep the state recorded the first time.
        # A record on a writable channel is stale (unlocked by hand): replace it.
        if not was_locked or current is not False:
            self.db.execute(
                "INSERT OR REPLACE INTO lockdown_channels (channel_id, guild_id, previous) "
                "VALUES (?, ?, ?)",
                (channel.id, channel.guild.id, None if current is None else int(current)),
            )
        if await self._write_permission(channel, False, reason):
            return True
        if not was_locked:
            self._forget_lock(channel.id)
        return False

    async def _unlock(self, channel, reason: str) -> bool:
        """Remet le droit d'avant le verrouillage ; sans trace, celui herite."""
        row = self.db.fetchone(
            "SELECT previous FROM lockdown_channels WHERE channel_id = ?", (channel.id,)
        )
        previous = None if row is None or row["previous"] is None else bool(row["previous"])
        if not await self._write_permission(channel, previous, reason):
            return False
        self._forget_lock(channel.id)
        return True

    async def _log_lockdown(self, guild, action: str, user: discord.Member = None, channel_count: int = 0):
        cfg = self.get_config(guild.id)
        if not cfg["log_channel_id"]:
            return
        log_channel = self.bot.get_channel(cfg["log_channel_id"])
        if not log_channel:
            return
        embed = discord.Embed(
            title=f"🔒 Lockdown: {action}",
            description=f"Execute par {user.mention if user else 'Systeme'}" if user else f"Action: {action}",
            color=discord.Color.red() if "Lock" in action else discord.Color.green(),
        )
        embed.add_field(name="Salons affectes", value=str(channel_count))
        try:
            await log_channel.send(embed=embed)
        except discord.errors.Forbidden:
            pass

    @commands.command()
    @commands.has_permissions(administrator=True)
    async def lockdown(self, ctx, *, reason: str = "Urgence"):
        """Verrouille TOUS les salons textuels du serveur."""
        await ctx.send("🔒 Verrouillage en cours...")
        count = 0
        for channel in ctx.guild.text_channels:
            if await self._lock(channel, f"Lockdown par {ctx.author}: {reason}"):
                count += 1
        await self._log_lockdown(ctx.guild, "Lockdown", ctx.author, count)
        await ctx.send(f"🔒 **{count}** salons verrouilles.")

    @commands.command()
    @commands.has_permissions(administrator=True)
    async def unlockdown(self, ctx, *, reason: str = "Fin de l'urgence"):
        """Remet dans leur etat d'avant les salons verrouilles par le bot."""
        await ctx.send("🔓 Deverrouillage en cours...")
        count = failed = 0
        for channel in ctx.guild.text_channels:
            if not self._is_locked(channel.id):
                continue
            if await self._unlock(channel, f"Unlock par {ctx.author}: {reason}"):
                count += 1
            else:
                failed += 1
        await self._log_lockdown(ctx.guild, "Unlockdown", ctx.author, count)
        message = f"🔓 **{count}** salons remis dans leur etat d'avant."
        if failed:
            message += f"\n❌ **{failed}** salons refuses par Discord : verifie mes permissions."
        if not count and not failed:
            message += "\nPour un salon verrouille autrement : `,unlockdownchannel #salon`."
        await ctx.send(message)

    @commands.command()
    @commands.has_permissions(administrator=True)
    async def lockdownchannel(self, ctx, channel: discord.TextChannel = None, *, reason: str = "Urgence"):
        """Verrouille un salon specifique."""
        if channel is None:
            channel = ctx.channel
        if not await self._lock(channel, f"Lockdown par {ctx.author}: {reason}"):
            await ctx.send(f"❌ Impossible de verrouiller {channel.mention} : verifie mes permissions.")
            return
        await self._log_lockdown(ctx.guild, f"Lock channel {channel.name}", ctx.author, 1)
        await ctx.send(f"🔒 Salon {channel.mention} verrouille.")

    @commands.command()
    @commands.has_permissions(administrator=True)
    async def unlockdownchannel(self, ctx, channel: discord.TextChannel = None, *, reason: str = "Fin de l'urgence"):
        """Deverrouille un salon specifique."""
        if channel is None:
            channel = ctx.channel
        if not await self._unlock(channel, f"Unlock par {ctx.author}: {reason}"):
            await ctx.send(f"❌ Impossible de deverrouiller {channel.mention} : verifie mes permissions.")
            return
        await self._log_lockdown(ctx.guild, f"Unlock channel {channel.name}", ctx.author, 1)
        await ctx.send(f"🔓 Salon {channel.mention} deverrouille.")

    @commands.command()
    async def lockdownconfig(self, ctx):
        """Affiche la configuration du systeme de lockdown."""
        cfg = self.get_config(ctx.guild.id)
        embed = discord.Embed(title="Configuration Lockdown", color=discord.Color.orange())
        role = f"<@&{cfg['lockdown_role_id']}>" if cfg["lockdown_role_id"] else "—"
        embed.add_field(name="Role lockdown", value=role, inline=True)
        log_ch = f"<#{cfg['log_channel_id']}>" if cfg["log_channel_id"] else "—"
        embed.add_field(name="Canal logs", value=log_ch, inline=True)
        embed.add_field(name="Auto-lock mass-join", value="✅" if cfg["auto_lockon_mass_join"] else "❌", inline=True)
        embed.add_field(name="Seuil mass-join", value=str(cfg["mass_join_threshold"]), inline=True)
        embed.add_field(name="Fenetre (s)", value=str(cfg["mass_join_window_seconds"]), inline=True)
        await ctx.send(embed=embed)

    @commands.command()
    async def lockdownrole(self, ctx, role: discord.Role = None):
        """Definit le role a assigner en mode lockdown."""
        if role is None:
            self.save_config(ctx.guild.id, lockdown_role_id=None)
            await ctx.send("Role lockdown retire.")
        else:
            self.save_config(ctx.guild.id, lockdown_role_id=role.id)
            await ctx.send(f"✅ Role lockdown defini sur {role.mention}.")

    @commands.command()
    async def lockdownlog(self, ctx, channel: discord.TextChannel = None):
        """Definit le canal de logs du lockdown."""
        if channel is None:
            self.save_config(ctx.guild.id, log_channel_id=None)
            await ctx.send("Logs lockdown desactives.")
        else:
            self.save_config(ctx.guild.id, log_channel_id=channel.id)
            await ctx.send(f"✅ Canal de logs lockdown defini sur {channel.mention}.")

    @commands.command()
    async def lockdownmassjoin(self, ctx, threshold: int = None, window: int = None):
        """Configure le lockdown automatique sur mass-join."""
        if threshold is not None:
            self.save_config(ctx.guild.id, mass_join_threshold=threshold)
        if window is not None:
            self.save_config(ctx.guild.id, mass_join_window_seconds=window)
        cfg = self.get_config(ctx.guild.id)
        await ctx.send(
            f"✅ Mass-join: {cfg['mass_join_threshold']} joins en {cfg['mass_join_window_seconds']}s"
        )

    @commands.command()
    async def lockdownauto(self, ctx, state: str = None):
        """Active/desactive le lockdown automatique sur mass-join."""
        if state is None or state.lower() not in ("on", "off"):
            await ctx.send("Usage: `,lockdownauto on|off`")
            return
        self.save_config(ctx.guild.id, auto_lockon_mass_join=(state.lower() == "on"))
        await ctx.send(f"✅ Auto-lock mass-join {'active' if state.lower() == 'on' else 'desactive'}.")

    @commands.Cog.listener()
    async def on_member_join(self, member: discord.Member):
        cfg = self.get_config(member.guild.id)
        if not cfg["auto_lockon_mass_join"]:
            return
        now = __import__("time").time()
        guild_id = member.guild.id
        if guild_id not in self._join_tracker:
            self._join_tracker[guild_id] = []
        self._join_tracker[guild_id].append(now)
        window = cfg["mass_join_window_seconds"]
        self._join_tracker[guild_id] = [
            t for t in self._join_tracker[guild_id] if now - t < window
        ]
        if len(self._join_tracker[guild_id]) >= cfg["mass_join_threshold"]:
            self._join_tracker[guild_id] = []
            for channel in member.guild.text_channels:
                await self._lock(
                    channel,
                    f"Lockdown auto: mass-join detecte ({cfg['mass_join_threshold']} joins en {window}s)",
                )
            log_channel = self.bot.get_channel(cfg["log_channel_id"]) if cfg["log_channel_id"] else None
            if log_channel:
                embed = discord.Embed(
                    title="🔒 Lockdown auto-active",
                    description=f"Mass-join detecte : {cfg['mass_join_threshold']} joins en {window}s.\nTous les salons ont ete verrouilles.",
                    color=discord.Color.red(),
                )
                try:
                    await log_channel.send(embed=embed)
                except discord.errors.Forbidden:
                    pass


def setup(bot, db):
    bot.add_cog(cmdlockdown(bot, db))

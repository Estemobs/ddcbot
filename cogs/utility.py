import asyncio
import time

import discord
from discord import app_commands
from discord.ext import commands

from command_errors import RETRY_WINDOW_SECONDS, is_outage


class cmdutility(commands.Cog):
    def __init__(self, bot, db):
        self.bot = bot
        self.db = db
        self._reminder_task = None

    # --- rappels persistants ---

    def add_reminder(self, user_id, guild_id, channel_id, message, remind_at) -> int:
        self.db.execute(
            "INSERT INTO reminders (user_id, guild_id, channel_id, message, remind_at) "
            "VALUES (?, ?, ?, ?, ?)",
            (user_id, guild_id, channel_id, message, remind_at),
        )
        row = self.db.fetchone(
            "SELECT id FROM reminders WHERE user_id = ? AND remind_at = ? ORDER BY id DESC LIMIT 1",
            (user_id, remind_at),
        )
        return row["id"] if row else 0

    def list_user_reminders(self, user_id: int):
        return self.db.fetchall(
            "SELECT id, channel_id, message, remind_at FROM reminders "
            "WHERE user_id = ? AND remind_at > ? ORDER BY remind_at",
            (user_id, time.time()),
        )

    def delete_reminder(self, reminder_id: int) -> bool:
        cursor = self.db.execute("DELETE FROM reminders WHERE id = ?", (reminder_id,))
        return cursor.rowcount > 0

    def list_due_reminders(self, now: float, limit: int = 50):
        return self.db.fetchall(
            "SELECT id, user_id, guild_id, channel_id, message, remind_at "
            "FROM reminders WHERE remind_at <= ? ORDER BY remind_at LIMIT ?",
            (now, limit),
        )

    @commands.Cog.listener()
    async def on_ready(self):
        if self._reminder_task is None or self._reminder_task.done():
            self._reminder_task = asyncio.create_task(self._reminder_loop())

    async def _reminder_loop(self):
        await self.bot.wait_until_ready()
        while True:
            try:
                await self._fire_due_reminders()
            except Exception:
                pass
            await asyncio.sleep(15)

    async def _fire_due_reminders(self):
        now = time.time()
        for reminder in self.list_due_reminders(now):
            # Deleted first, so that a reminder can never be sent in a loop
            self.delete_reminder(reminder["id"])
            try:
                await self._send_reminder(reminder)
            except Exception as exc:
                if is_outage(exc) and now - reminder["remind_at"] < RETRY_WINDOW_SECONDS:
                    self._restore_reminder(reminder)
                else:
                    print(f"[DEBUG] Rappel {reminder['id']} non envoyé: {exc}")

    def _restore_reminder(self, reminder):
        columns = ("id", "user_id", "guild_id", "channel_id", "message", "remind_at")
        self.db.execute(
            "INSERT INTO reminders (id, user_id, guild_id, channel_id, message, remind_at) "
            "VALUES (?, ?, ?, ?, ?, ?)",
            tuple(reminder[column] for column in columns),
        )

    async def _send_reminder(self, reminder):
        message = reminder["message"]
        if reminder["guild_id"] and reminder["channel_id"]:
            guild = self.bot.get_guild(reminder["guild_id"])
            channel = guild.get_channel(reminder["channel_id"]) if guild else None
            if channel:
                try:
                    await channel.send(f"<@{reminder['user_id']}> ⏰ **Rappel:** {message}")
                    return
                except (discord.Forbidden, discord.HTTPException) as exc:
                    if is_outage(exc):
                        raise
        user = self.bot.get_user(reminder["user_id"]) or await self.bot.fetch_user(reminder["user_id"])
        await user.send(f"⏰ **Rappel:** {message}")

    @commands.command()
    async def rmd(self, ctx, duree: str, *, message: str):
        temps = duree[:-1]
        unite = duree[-1]
        if not temps.isdecimal():
            await ctx.send("Format du rappel incorrect, veuillez utiliser les unités de temps telles que `d, h, m, s` pour votre rappel. Exemple : `,rmd 30m je vais dormir.`")
            return
        temps = int(temps)
        unites = {'s': 1, 'm': 60, 'h': 3600, 'd': 86400}
        if unite not in unites:
            await ctx.send("Format du rappel incorrect, veuillez utiliser les unités de temps telles que `d, h, m, s` pour votre rappel. Exemple : `,rmd 30m je vais dormir.`")
            return
        retard = temps * unites[unite]
        remind_at = time.time() + retard
        self.add_reminder(ctx.author.id, ctx.guild.id if ctx.guild else None, ctx.channel.id, message, remind_at)
        await ctx.send(f"Rappel enregistré, je vous enverrai **{message}** dans **{temps}{unite}.**")

    @commands.command()
    async def reminders(self, ctx):
        rows = self.list_user_reminders(ctx.author.id)
        if not rows:
            await ctx.send("Vous n'avez aucun rappel en attente.")
            return
        lines = []
        for row in rows:
            remaining = int(row["remind_at"] - time.time())
            minutes, seconds = divmod(remaining, 60)
            hours, minutes = divmod(minutes, 60)
            if hours:
                delay = f"{hours}h{minutes}m"
            else:
                delay = f"{minutes}m{seconds}s"
            lines.append(f"**[{row['id']}]** dans {delay} : {row['message']}")
        embed = discord.Embed(
            title="Rappels en attente",
            description="\n".join(lines),
            color=discord.Color.blurple(),
        )
        await ctx.send(embed=embed)

    @app_commands.command(name="reminders")
    async def reminders_slash(self, interaction: discord.Interaction):
        """Affiche tous vos rappels en attente."""
        rows = self.list_user_reminders(interaction.user.id)
        if not rows:
            await interaction.response.send_message("Vous n'avez aucun rappel en attente.")
            return
        lines = []
        for row in rows:
            remaining = int(row["remind_at"] - time.time())
            minutes, seconds = divmod(remaining, 60)
            hours, minutes = divmod(minutes, 60)
            if hours:
                delay = f"{hours}h{minutes}m"
            else:
                delay = f"{minutes}m{seconds}s"
            lines.append(f"**[{row['id']}]** dans {delay} : {row['message']}")
        embed = discord.Embed(
            title="Rappels en attente",
            description="\n".join(lines),
            color=discord.Color.blurple(),
        )
        await interaction.response.send_message(embed=embed)

    @commands.command()
    async def rmcancel(self, ctx, reminder_id: int):
        row = self.db.fetchone(
            "SELECT id FROM reminders WHERE id = ? AND user_id = ?", (reminder_id, ctx.author.id)
        )
        if row is None:
            await ctx.send("Aucun rappel avec cet ID pour vous.")
            return
        self.delete_reminder(reminder_id)
        await ctx.send(f"Rappel [{reminder_id}] annulé.")

    @app_commands.command(name="rmcancel")
    @app_commands.describe(reminder_id="L'ID du rappel à annuler (voir /reminders)")
    async def rmcancel_slash(self, interaction: discord.Interaction, reminder_id: int):
        """Annule un de vos rappels en attente."""
        row = self.db.fetchone(
            "SELECT id FROM reminders WHERE id = ? AND user_id = ?", (reminder_id, interaction.user.id)
        )
        if row is None:
            await interaction.response.send_message("Aucun rappel avec cet ID pour vous.")
            return
        self.delete_reminder(reminder_id)
        await interaction.response.send_message(f"Rappel [{reminder_id}] annulé.")

    # --- autres utilitaires ---

    @commands.command()
    async def role_id(self, ctx, *, role_name):
        role = discord.utils.get(ctx.guild.roles, name=role_name)
        if role is not None:
            await ctx.send(f"L'ID du rôle {role_name} est : {role.id}")
        else:
            await ctx.send(f"Le rôle {role_name} n'existe pas sur ce serveur.")

    @app_commands.command(name="role_id")
    @app_commands.describe(role_name="Le nom exact du rôle")
    async def role_id_slash(self, interaction: discord.Interaction, role_name: str):
        """Affiche l'ID d'un rôle."""
        role = discord.utils.get(interaction.guild.roles, name=role_name) if interaction.guild else None
        if role is not None:
            await interaction.response.send_message(f"L'ID du rôle {role_name} est : {role.id}")
        else:
            await interaction.response.send_message(f"Le rôle {role_name} n'existe pas sur ce serveur.")

    @commands.command()
    async def role_name(self, ctx, role_id: int):
        role = discord.utils.get(ctx.guild.roles, id=role_id)
        if role is not None:
            await ctx.send(f"Le nom du rôle avec l'ID {role_id} est : {role.name}")
        else:
            await ctx.send(f"Aucun rôle n'a l'ID {role_id} sur ce serveur.")

    @commands.command()
    async def avatar(self, ctx, member: discord.Member = None):
        member = member or ctx.author
        em = discord.Embed(description=f'● Voici la photo de profil de {member}', color=0x04ff00)
        em.set_image(url=member.display_avatar.url)
        await ctx.send(embed=em)

    @app_commands.command(name="avatar")
    @app_commands.describe(member="Le membre dont afficher l'avatar (vide = vous)")
    async def avatar_slash(self, interaction: discord.Interaction, member: discord.Member = None):
        """Affiche la photo de profil d'un membre."""
        member = member or interaction.user
        em = discord.Embed(description=f'● Voici la photo de profil de {member}', color=0x04ff00)
        em.set_image(url=member.display_avatar.url)
        await interaction.response.send_message(embed=em)

    @commands.command()
    async def serverpicture(self, ctx):
        embed = discord.Embed(title="Server Icon", color=discord.Color.green())
        if ctx.guild.icon:
            embed.set_image(url=ctx.guild.icon.url)
        await ctx.send(embed=embed)


def setup(bot, db):
    bot.add_cog(cmdutility(bot, db))

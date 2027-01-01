"""Birthdays: automatic announcement and role of the day.

No external dependency. The date is stored without requiring a year: many
members give their day and month without wanting to reveal their age, and the age
is only shown if they gave the year.

Commands:
  ,birthday <DD/MM[/YYYY]>      — saves your birthday
  ,birthday                     — shows yours
  ,birthdaydel                  — deletes it
  ,birthdays                 — the next birthdays of the server
  ,birthdayconfig               — configuration (admin)
"""

import asyncio
import datetime as dt
import re

import discord
from discord.ext import commands

from embed_utils import FIELD_LIMIT
from mentions import asked_by

DEFAULT_MESSAGE = "Happy birthday {user}! 🎂"
CHECK_INTERVAL_SECONDS = 1800  # the loop checks the announcement hour every 30 min

DATE_RE = re.compile(r"^\s*(\d{1,2})\s*[/\-. ]\s*(\d{1,2})(?:\s*[/\-. ]\s*(\d{4}))?\s*$")

MONTHS = [
    "January", "February", "March", "April", "May", "June",
    "July", "August", "September", "October", "November", "December",
]


def parse_birthday(text: str):
    """Parse 'DD/MM' or 'DD/MM/YYYY'. Returns (day, month, year|None) or None.

    29 February is accepted: it is a valid date, only a rare one.
    """
    match = DATE_RE.match(text or "")
    if match is None:
        return None
    day, month = int(match.group(1)), int(match.group(2))
    year = int(match.group(3)) if match.group(3) else None
    if not 1 <= month <= 12:
        return None
    # Leap year used as a reference to allow 29 February without a year.
    try:
        dt.date(year or 2024, month, day)
    except ValueError:
        return None
    if year is not None and not 1900 <= year <= dt.date.today().year:
        return None
    return day, month, year


def format_birthday(day: int, month: int, year=None) -> str:
    label = f"{day} {MONTHS[month - 1]}"
    return f"{label} {year}" if year else label


def age_on(day: int, month: int, year, today: dt.date) -> int | None:
    """Age reached on the birthday, None if the year is unknown."""
    if not year:
        return None
    return today.year - year


def days_until(day: int, month: int, today: dt.date) -> int:
    """Number of days before the next occurrence of this date."""
    for candidate_year in (today.year, today.year + 1):
        try:
            date = dt.date(candidate_year, month, day)
        except ValueError:
            # 29 February in a non-leap year: celebrated on 1 March.
            date = dt.date(candidate_year, 3, 1)
        if date >= today:
            return (date - today).days
    return 0


class cmdbirthdays(commands.Cog):
    def __init__(self, bot, db):
        self.bot = bot
        self.db = db
        self._task = None

    # --- configuration ---

    def get_config(self, guild_id: int) -> dict:
        self.db.execute("INSERT OR IGNORE INTO birthday_config (guild_id) VALUES (?)", (guild_id,))
        row = self.db.fetchone("SELECT * FROM birthday_config WHERE guild_id = ?", (guild_id,))
        return dict(row)

    def set_config(self, guild_id: int, **fields):
        self.get_config(guild_id)
        allowed = {"channel_id", "role_id", "message", "announce_hour", "enabled"}
        fields = {k: v for k, v in fields.items() if k in allowed}
        if not fields:
            return
        sets = ", ".join(f"{k} = ?" for k in fields)
        self.db.execute(
            f"UPDATE birthday_config SET {sets} WHERE guild_id = ?",
            list(fields.values()) + [guild_id],
        )

    # --- donnees ---

    def set_birthday(self, guild_id: int, user_id: int, day: int, month: int, year=None):
        self.db.execute(
            "INSERT INTO birthdays (guild_id, user_id, day, month, year) VALUES (?, ?, ?, ?, ?) "
            "ON CONFLICT(guild_id, user_id) DO UPDATE SET day=excluded.day, "
            "month=excluded.month, year=excluded.year",
            (guild_id, user_id, day, month, year),
        )

    def get_birthday(self, guild_id: int, user_id: int):
        row = self.db.fetchone(
            "SELECT day, month, year FROM birthdays WHERE guild_id = ? AND user_id = ?",
            (guild_id, user_id),
        )
        return dict(row) if row else None

    def delete_birthday(self, guild_id: int, user_id: int) -> bool:
        cur = self.db.execute(
            "DELETE FROM birthdays WHERE guild_id = ? AND user_id = ?", (guild_id, user_id)
        )
        return bool(cur.rowcount)

    def birthdays_on(self, guild_id: int, day: int, month: int) -> list:
        return [dict(r) for r in self.db.fetchall(
            "SELECT user_id, day, month, year FROM birthdays "
            "WHERE guild_id = ? AND day = ? AND month = ?",
            (guild_id, day, month),
        )]

    def upcoming(self, guild_id: int, today: dt.date, limit: int = 15) -> list:
        rows = [dict(r) for r in self.db.fetchall(
            "SELECT user_id, day, month, year FROM birthdays WHERE guild_id = ?", (guild_id,)
        )]
        for row in rows:
            row["in_days"] = days_until(row["day"], row["month"], today)
        rows.sort(key=lambda r: r["in_days"])
        return rows[:limit]

    def already_announced(self, guild_id: int, user_id: int, on: str) -> bool:
        return self.db.fetchone(
            "SELECT 1 FROM birthday_announced WHERE guild_id = ? AND user_id = ? "
            "AND announced_on = ?",
            (guild_id, user_id, on),
        ) is not None

    def mark_announced(self, guild_id: int, user_id: int, on: str):
        self.db.execute(
            "INSERT OR IGNORE INTO birthday_announced (guild_id, user_id, announced_on) "
            "VALUES (?, ?, ?)",
            (guild_id, user_id, on),
        )

    def announced_before(self, guild_id: int, on: str) -> list:
        """Members celebrated on another day than `on`: their role of the day must be removed."""
        return [r["user_id"] for r in self.db.fetchall(
            "SELECT DISTINCT user_id FROM birthday_announced "
            "WHERE guild_id = ? AND announced_on < ?",
            (guild_id, on),
        )]

    def clear_announced_before(self, guild_id: int, on: str):
        self.db.execute(
            "DELETE FROM birthday_announced WHERE guild_id = ? AND announced_on < ?",
            (guild_id, on),
        )

    # --- announcement loop ---

    async def announce_for_guild(self, guild: discord.Guild, today: dt.date = None):
        today = today or dt.date.today()
        cfg = self.get_config(guild.id)
        if not cfg["enabled"] or not cfg["channel_id"]:
            return
        channel = guild.get_channel(cfg["channel_id"])
        if channel is None:
            return

        stamp = today.isoformat()
        role = guild.get_role(cfg["role_id"]) if cfg["role_id"] else None

        # The role of the previous day is removed before celebrating the new ones.
        if role is not None:
            for user_id in self.announced_before(guild.id, stamp):
                member = guild.get_member(user_id)
                if member is not None and role in member.roles:
                    try:
                        await member.remove_roles(role, reason="Birthday over")
                    except (discord.Forbidden, discord.HTTPException):
                        pass
        self.clear_announced_before(guild.id, stamp)

        celebrants = self.birthdays_on(guild.id, today.day, today.month)
        # 29 February is celebrated on 1 March in non-leap years.
        if today.month == 3 and today.day == 1:
            try:
                dt.date(today.year, 2, 29)
            except ValueError:
                celebrants += self.birthdays_on(guild.id, 29, 2)

        for entry in celebrants:
            member = guild.get_member(entry["user_id"])
            if member is None or self.already_announced(guild.id, entry["user_id"], stamp):
                continue
            age = age_on(entry["day"], entry["month"], entry["year"], today)
            message = (cfg["message"] or DEFAULT_MESSAGE)
            message = message.replace("{user}", member.mention)
            message = message.replace("{name}", member.display_name)
            message = message.replace("{age}", str(age) if age is not None else "")
            message = message.replace("{server}", guild.name)
            try:
                await channel.send(message, allowed_mentions=asked_by(cfg["message"]))
            except (discord.Forbidden, discord.HTTPException):
                continue
            if role is not None:
                try:
                    await member.add_roles(role, reason="Birthday")
                except (discord.Forbidden, discord.HTTPException):
                    pass
            self.mark_announced(guild.id, entry["user_id"], stamp)

    async def _loop(self):
        await self.bot.wait_until_ready()
        while not self.bot.is_closed():
            try:
                now = dt.datetime.now()
                for guild in self.bot.guilds:
                    cfg = self.get_config(guild.id)
                    if now.hour >= (cfg["announce_hour"] or 0):
                        await self.announce_for_guild(guild, now.date())
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                print(f"[DEBUG] Birthday loop error: {exc}")
            await asyncio.sleep(CHECK_INTERVAL_SECONDS)

    @commands.Cog.listener()
    async def on_ready(self):
        if self._task is None or self._task.done():
            self._task = asyncio.create_task(self._loop())

    async def cog_unload(self):
        if self._task is not None:
            self._task.cancel()

    # --- commands ---

    @commands.command()
    async def birthday(self, ctx, *, date: str = None):
        """,birthday 24/12 or ,birthday 24/12/2001: without an argument, shows yours."""
        if date is None:
            entry = self.get_birthday(ctx.guild.id, ctx.author.id)
            if entry is None:
                await ctx.send(
                    "You have not saved a birthday. "
                    "Use `,birthday DD/MM` (the year is optional)."
                )
                return
            await ctx.send(
                f"🎂 Your birthday: **"
                f"{format_birthday(entry['day'], entry['month'], entry['year'])}**"
            )
            return

        parsed = parse_birthday(date)
        if parsed is None:
            await ctx.send("❌ Expected format: `DD/MM` or `DD/MM/YYYY`. Example: `,birthday 24/12`.")
            return
        day, month, year = parsed
        self.set_birthday(ctx.guild.id, ctx.author.id, day, month, year)
        await ctx.send(f"✅ Birthday saved: **{format_birthday(day, month, year)}**.")

    @commands.command()
    async def birthdaydel(self, ctx):
        """Delete your birthday."""
        if self.delete_birthday(ctx.guild.id, ctx.author.id):
            await ctx.send("✅ Birthday deleted.")
        else:
            await ctx.send("You had no saved birthday.")

    @commands.command()
    async def birthdays(self, ctx):
        """Next birthdays of the server."""
        today = dt.date.today()
        entries = self.upcoming(ctx.guild.id, today)
        if not entries:
            await ctx.send("No birthday saved on this server.")
            return
        lines = []
        for entry in entries:
            member = ctx.guild.get_member(entry["user_id"])
            name = member.display_name if member else f"<@{entry['user_id']}>"
            when = format_birthday(entry["day"], entry["month"])
            if entry["in_days"] == 0:
                lines.append(f"🎂 **{name}** — aujourd'hui !")
            else:
                lines.append(f"• **{name}** — {when} (in {entry['in_days']} d)")
        await ctx.send(embed=discord.Embed(
            title="🎂 Next birthdays",
            description="\n".join(lines),
            color=discord.Color.magenta(),
        ))

    @commands.command()
    async def birthdayconfig(self, ctx, action: str = None, *, value: str = None):
        """,birthdayconfig channel #channel | role @role | message <text> | hour <0-23> | on | off"""
        cfg = self.get_config(ctx.guild.id)
        if action is None:
            channel = ctx.guild.get_channel(cfg["channel_id"]) if cfg["channel_id"] else None
            role = ctx.guild.get_role(cfg["role_id"]) if cfg["role_id"] else None
            embed = discord.Embed(title="Birthdays", color=discord.Color.magenta())
            embed.add_field(name="State", value="Enabled" if cfg["enabled"] else "Disabled",
                            inline=True)
            embed.add_field(name="Channel", value=channel.mention if channel else "Not set",
                            inline=True)
            embed.add_field(name="Role of the day", value=role.mention if role else "None",
                            inline=True)
            embed.add_field(name="Announcement hour", value=f"{cfg['announce_hour']}:00", inline=True)
            embed.add_field(name="Message", value=cfg["message"][:FIELD_LIMIT], inline=False)
            embed.set_footer(text="Variables : {user} {name} {age} {server}")
            await ctx.send(embed=embed)
            return

        action = action.lower()
        if action == "channel":
            channel = ctx.message.channel_mentions[0] if ctx.message.channel_mentions else None
            if channel is None and value and value.strip().isdigit():
                channel = ctx.guild.get_channel(int(value.strip()))
            if channel is None:
                await ctx.send("Usage: `,birthdayconfig channel #channel`")
                return
            self.set_config(ctx.guild.id, channel_id=channel.id)
            await ctx.send(f"✅ Announcements in {channel.mention}.")
        elif action == "role":
            role = ctx.message.role_mentions[0] if ctx.message.role_mentions else None
            if role is None and value and value.strip().isdigit():
                role = ctx.guild.get_role(int(value.strip()))
            if role is None:
                await ctx.send("Usage: `,birthdayconfig role @role`")
                return
            self.set_config(ctx.guild.id, role_id=role.id)
            await ctx.send(f"✅ The **{role.name}** role will be given on the day.")
        elif action == "message":
            if not value:
                await ctx.send("Usage: `,birthdayconfig message Happy birthday {user}!`")
                return
            self.set_config(ctx.guild.id, message=value)
            await ctx.send("✅ Message saved.")
        elif action in ("heure", "hour"):
            if not value or not value.strip().isdigit() or not 0 <= int(value.strip()) <= 23:
                await ctx.send("Usage: `,birthdayconfig hour 9` (0 to 23)")
                return
            self.set_config(ctx.guild.id, announce_hour=int(value.strip()))
            await ctx.send(f"✅ Announcement from {int(value.strip())}:00.")
        elif action in ("on", "off"):
            self.set_config(ctx.guild.id, enabled=1 if action == "on" else 0)
            await ctx.send("✅ Birthdays " + ("enabled." if action == "on" else "disabled."))
        else:
            await ctx.send(
                "Actions: `channel #channel`, `role @role`, `message <text>`, "
                "`hour <0-23>`, `on`, `off`."
            )


def setup(bot, db):
    bot.add_cog(cmdbirthdays(bot, db))

"""Tracking of Discord invitations (integrates ProjetsDivers/invitation.py).

Counts the members who join/leave and links each arrival to the invitation used
(by comparing `guild.invites`). The data is kept in SQLite (`invites` table, per
server and per user): the counters are no longer volatile as they were in the
original prototype.

Commands:
  ,invitations [member] — number of invitations of a member (or server total)
  ,topinvitations [n]   — ranking of the best inviters
  ,invleft <member>     — marks a guest as having left the server
"""

from __future__ import annotations

import time
from datetime import datetime, timedelta, timezone

import discord
from discord.ext import commands

from cogs.i18n import t


# Discord may announce a used-up invite just before the arrival it let in
USED_UP_WINDOW = 10  # seconds


def _has_one_use_left(invite) -> bool:
    return invite.max_uses == (invite.uses or 0) + 1


def _has_expired(invite) -> bool:
    expires_at = invite.expires_at
    # Invites received through an event only carry their duration
    if expires_at is None and invite.max_age and invite.created_at:
        expires_at = invite.created_at + timedelta(seconds=invite.max_age)
    return expires_at is not None and expires_at <= datetime.now(timezone.utc)


class cmdinvitations(commands.Cog):
    """Invitation tracking cog."""

    def __init__(self, bot, db):
        self.bot = bot
        self.db = db
        self._invite_cache: dict[int, dict[str, int]] = {}
        # Invites with one use left: Discord deletes them once used, so the
        # inviter must be known beforehand. guild -> code -> invite
        self._last_use: dict[int, dict[str, discord.Invite]] = {}
        # Those deleted lately. guild -> code -> (invite, time)
        self._used_up: dict[int, dict[str, tuple[discord.Invite, float]]] = {}

    # --- data access ---

    def get_stats(self, guild_id: int, user_id: int) -> dict:
        row = self.db.fetchone(
            "SELECT invited, left FROM invites WHERE guild_id = ? AND user_id = ?",
            (guild_id, user_id),
        )
        if row is None:
            return {"invited": 0, "left": 0}
        return {"invited": row["invited"], "left": row["left"]}

    def set_stats(self, guild_id: int, user_id: int, invited: int, left: int) -> None:
        self.db.execute(
            "INSERT INTO invites (guild_id, user_id, invited, left) VALUES (?, ?, ?, ?) "
            "ON CONFLICT(guild_id, user_id) DO UPDATE SET "
            " invited=excluded.invited, left=excluded.left",
            (guild_id, user_id, invited, left),
        )

    def add_invite(self, guild_id: int, user_id: int, delta: int = 1) -> None:
        stats = self.get_stats(guild_id, user_id)
        self.set_stats(guild_id, user_id, max(0, stats["invited"] + delta), stats["left"])

    def add_left(self, guild_id: int, user_id: int, delta: int = 1) -> None:
        stats = self.get_stats(guild_id, user_id)
        self.set_stats(guild_id, user_id, stats["invited"], max(0, stats["left"] + delta))

    def top_inviters(self, guild_id: int, limit: int = 5) -> list[tuple[int, dict]]:
        rows = self.db.fetchall(
            "SELECT user_id, invited, left FROM invites "
            "WHERE guild_id = ? AND invited > 0 ORDER BY invited DESC LIMIT ?",
            (guild_id, limit),
        )
        return [(row["user_id"], {"invited": row["invited"], "left": row["left"]}) for row in rows]

    # --- reward tiers ---

    def list_rewards(self, guild_id: int) -> list:
        rows = self.db.fetchall(
            "SELECT threshold, amount FROM invite_rewards WHERE guild_id = ? ORDER BY threshold",
            (guild_id,),
        )
        return [(row["threshold"], row["amount"]) for row in rows]

    def set_reward(self, guild_id: int, threshold: int, amount: float):
        self.db.execute(
            "INSERT INTO invite_rewards (guild_id, threshold, amount) VALUES (?, ?, ?) "
            "ON CONFLICT(guild_id, threshold) DO UPDATE SET amount = excluded.amount",
            (guild_id, threshold, amount),
        )

    def remove_reward(self, guild_id: int, threshold: int) -> bool:
        cur = self.db.execute(
            "DELETE FROM invite_rewards WHERE guild_id = ? AND threshold = ?",
            (guild_id, threshold),
        )
        return bool(cur.rowcount)

    def pending_rewards(self, guild_id: int, user_id: int, invited: int) -> list:
        """Tiers reached and not paid yet to this player."""
        claimed = {
            row["threshold"] for row in self.db.fetchall(
                "SELECT threshold FROM invite_reward_claims WHERE guild_id = ? AND user_id = ?",
                (guild_id, user_id),
            )
        }
        return [
            (threshold, amount)
            for threshold, amount in self.list_rewards(guild_id)
            if invited >= threshold and threshold not in claimed
        ]

    def grant_invite_rewards(self, guild_id: int, user_id: int, invited: int) -> float:
        """Pay the tiers due and return the total credited."""
        total = 0.0
        for threshold, amount in self.pending_rewards(guild_id, user_id, invited):
            self.db.execute(
                "INSERT INTO balances (user_id, amount) VALUES (?, ?) "
                "ON CONFLICT(user_id) DO UPDATE SET amount = amount + excluded.amount",
                (user_id, amount),
            )
            self.db.execute(
                "INSERT OR IGNORE INTO invite_reward_claims (guild_id, user_id, threshold) "
                "VALUES (?, ?, ?)",
                (guild_id, user_id, threshold),
            )
            self.db.log_transaction(
                guild_id, user_id, amount, "invite", f"palier {threshold} invitation(s)"
            )
            total += amount
        return total

    def remember_member(self, guild_id: int, user_id: int) -> bool:
        """Record the arrival of a member; True if it is the first one."""
        cur = self.db.execute(
            "INSERT OR IGNORE INTO known_members (guild_id, user_id) VALUES (?, ?)",
            (guild_id, user_id),
        )
        return bool(cur.rowcount)

    def _remember_invites(self, guild_id: int, invites) -> None:
        self._invite_cache[guild_id] = {invite.code: invite.uses for invite in invites}
        self._last_use[guild_id] = {
            invite.code: invite for invite in invites if _has_one_use_left(invite)
        }

    def _note_used_up(self, guild_id: int, current_codes) -> None:
        """Move the last-use invites missing from the server to the used-up ones."""
        now = time.monotonic()
        used_up = self._used_up.setdefault(guild_id, {})
        for code, invite in self._last_use.get(guild_id, {}).items():
            if code not in current_codes and not _has_expired(invite):
                used_up[code] = (invite, now)
        for code, (_, when) in list(used_up.items()):
            if now - when > USED_UP_WINDOW:
                del used_up[code]

    def _take_used_up_invite(self, guild_id: int):
        """Invite that vanished with its last use, or None when it is not certain.

        Known limit: an invite revoked by hand looks the same if someone arrives
        within the window by a route without a counter (vanity URL, discovery).
        """
        used_up = self._used_up.get(guild_id, {})
        if len(used_up) != 1:
            return None
        return used_up.popitem()[1][0]

    # --- events ---

    @commands.Cog.listener()
    async def on_ready(self):
        for guild in self.bot.guilds:
            try:
                self._remember_invites(guild.id, await guild.invites())
            except (discord.Forbidden, discord.HTTPException):
                pass

    @commands.Cog.listener()
    async def on_member_join(self, member: discord.Member):
        guild = member.guild
        first_time = self.remember_member(guild.id, member.id)
        cached = self._invite_cache.get(guild.id)
        try:
            invites = await guild.invites()
        except (discord.Forbidden, discord.HTTPException):
            return
        self._note_used_up(guild.id, {invite.code for invite in invites})
        self._remember_invites(guild.id, invites)
        used = next((i for i in invites if i.uses > (cached or {}).get(i.code, 0)), None)
        if used is None:
            used = self._take_used_up_invite(guild.id)
        if cached is None:  # server joined since the start: nothing to compare with yet
            return
        if not first_time:  # leaving and joining again must not pay the inviter twice
            return
        if used is not None and used.inviter is not None and not used.inviter.bot:
            self.add_invite(guild.id, used.inviter.id)
            await self._reward_inviter(guild, used.inviter)

    @commands.Cog.listener()
    async def on_member_remove(self, member: discord.Member):
        # Covers members who were there before the bot kept track
        self.remember_member(member.guild.id, member.id)

    async def _reward_inviter(self, guild, inviter):
        stats = self.get_stats(guild.id, inviter.id)
        total = self.grant_invite_rewards(guild.id, inviter.id, stats["invited"])
        if not total:
            return
        channel = guild.system_channel
        if channel is not None:
            try:
                await channel.send(
                    f"🎉 {inviter.mention} atteint **{stats['invited']}** invitation(s) "
                    f"and receives **{total:.0f}** coins!"
                )
            except (discord.Forbidden, discord.HTTPException):
                pass

    @commands.command()
    async def inviterewards(self, ctx, action: str = "list", threshold: int = None,
                            amount: float = None):
        """,inviterewards list | set <invitations> <amount> | remove <invitations>"""
        action = action.lower()
        if action == "set" and threshold is not None and amount is not None:
            self.set_reward(ctx.guild.id, threshold, amount)
            await ctx.send(f"✅ Tier **{threshold} invitation(s)** → **{amount:.0f}** coins.")
            return
        if action == "remove" and threshold is not None:
            if self.remove_reward(ctx.guild.id, threshold):
                await ctx.send(f"✅ Tier **{threshold}** deleted.")
            else:
                await ctx.send("❌ This tier does not exist.")
            return

        rewards = self.list_rewards(ctx.guild.id)
        if not rewards:
            await ctx.send(
                "No tier configured. Example: `,inviterewards set 5 500` "
                "(5 invitations → 500 coins)."
            )
            return
        lines = "\n".join(f"↦ {t} = {a:.0f}" for t, a in rewards)
        await ctx.send(embed=discord.Embed(
            title="Invitation rewards", description=lines,
            color=discord.Color.blurple(),
        ))

    @commands.Cog.listener()
    async def on_invite_create(self, invite: discord.Invite):
        if invite.guild:
            cache = self._invite_cache.setdefault(invite.guild.id, {})
            cache[invite.code] = invite.uses
            if _has_one_use_left(invite):
                self._last_use.setdefault(invite.guild.id, {})[invite.code] = invite

    @commands.Cog.listener()
    async def on_invite_delete(self, invite: discord.Invite):
        if invite.guild:
            self._invite_cache.get(invite.guild.id, {}).pop(invite.code, None)
            known = self._last_use.get(invite.guild.id, {}).pop(invite.code, None)
            if known is not None and not _has_expired(known):
                self._used_up.setdefault(invite.guild.id, {})[invite.code] = (
                    known, time.monotonic()
                )

    # --- commands ---

    @commands.command()
    async def invitations(self, ctx, member: discord.Member = None):
        """Show the number of invitations of a member (or the server total)."""
        if member is None:
            rows = self.db.fetchall(
                "SELECT COALESCE(SUM(invited), 0) AS total, COALESCE(SUM(left), 0) AS lefts "
                "FROM invites WHERE guild_id = ?",
                (ctx.guild.id,),
            )
            row = rows[0] if rows else None
            total = row["total"] if row else 0
            lefts = row["lefts"] if row else 0
            embed = discord.Embed(
                title=t(self.db, "inv_total_title", ctx.guild.id, ctx.author.id),
                color=discord.Color.green(),
            )
            embed.add_field(
                name=t(self.db, "inv_total", ctx.guild.id, ctx.author.id),
                value=str(total),
                inline=True,
            )
            embed.add_field(
                name=t(self.db, "inv_left", ctx.guild.id, ctx.author.id),
                value=str(lefts),
                inline=True,
            )
            await ctx.send(embed=embed)
            return

        stats = self.get_stats(ctx.guild.id, member.id)
        remained = stats["invited"] - stats["left"]
        embed = discord.Embed(
            title=t(self.db, "inv_member_title", ctx.guild.id, ctx.author.id),
            color=discord.Color.green(),
        )
        embed.add_field(
            name=t(self.db, "inv_member", ctx.guild.id, ctx.author.id),
            value=member.display_name,
            inline=True,
        )
        embed.add_field(
            name=t(self.db, "inv_invited", ctx.guild.id, ctx.author.id),
            value=str(stats["invited"]),
            inline=True,
        )
        embed.add_field(
            name=t(self.db, "inv_remained", ctx.guild.id, ctx.author.id),
            value=str(max(0, remained)),
            inline=True,
        )
        embed.add_field(
            name=t(self.db, "inv_left", ctx.guild.id, ctx.author.id),
            value=str(stats["left"]),
            inline=True,
        )
        await ctx.send(embed=embed)

    @commands.command()
    async def topinvitations(self, ctx, n: int = 5):
        """Ranking of the best inviters of the server."""
        n = max(1, min(n, 20))
        top = self.top_inviters(ctx.guild.id, n)
        if not top:
            await ctx.send(t(self.db, "inv_no_data", ctx.guild.id, ctx.author.id))
            return
        lines = []
        for i, (user_id, stats) in enumerate(top, start=1):
            member = ctx.guild.get_member(user_id)
            name = member.display_name if member else f"<@{user_id}>"
            lines.append(f"{i}. {name} — {stats['invited']}")
        embed = discord.Embed(
            title=t(self.db, "inv_top_title", ctx.guild.id, ctx.author.id),
            description="\n".join(lines),
            color=discord.Color.green(),
        )
        await ctx.send(embed=embed)

    @commands.command()
    async def invleft(self, ctx, member: discord.Member):
        """Mark a guest as having left the server (admin)."""
        self.add_left(ctx.guild.id, member.id)
        await ctx.send(
            t(self.db, "inv_marked_left", ctx.guild.id, ctx.author.id, member=member.mention)
        )


def setup(bot, db):
    bot.add_cog(cmdinvitations(bot, db))

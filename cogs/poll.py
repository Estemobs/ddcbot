import json
import re
import time

import discord
from discord.ext import commands

EMOJIS = ["1️⃣", "2️⃣", "3️⃣", "4️⃣", "5️⃣", "6️⃣", "7️⃣", "8️⃣", "9️⃣", "🔟"]
POLL_TITLE = "📊 Poll"
OLD_POLL_TITLE = "📊 Sondage"  # polls posted before the translation can still be running
POLL_DURATION = 86400  # 24 h, counted from created_at so that it survives a restart


def result_line(option: str, votes: int, total: int) -> str:
    percent = round(votes / total * 100, 1) if total else 0
    filled = round(percent / 10)
    if len(option) > 100:
        option = option[:99] + "…"
    return f"{option} : {votes} vote(s) ({percent}%) [{'▓' * filled}{'░' * (10 - filled)}]"


class cmdpoll(commands.Cog):
    def __init__(self, bot, db):
        self.bot = bot
        self.db = db

    # --- Configuration ---

    def create_poll(self, guild_id: int, message_id: int, question: str, options: list):
        self.db.execute(
            "INSERT INTO polls (guild_id, message_id, question, options_json) "
            "VALUES (?, ?, ?, ?)",
            (guild_id, message_id, question, json.dumps(options)),
        )

    def get_poll(self, guild_id: int, message_id: int):
        """The poll of this server, or None. `ended`: closed or older than 24 h."""
        row = self.db.fetchone(
            "SELECT question, options_json, created_at, ended FROM polls "
            "WHERE guild_id = ? AND message_id = ?",
            (guild_id, message_id),
        )
        if row is None:
            return None
        return {
            "question": row["question"],
            "options": json.loads(row["options_json"]),
            "ended": bool(row["ended"]) or row["created_at"] + POLL_DURATION <= time.time(),
        }

    def end_poll(self, guild_id: int, message_id: int) -> bool:
        """Closes a poll of this server; False if there is no such open poll."""
        cursor = self.db.execute(
            "UPDATE polls SET ended = 1 WHERE guild_id = ? AND message_id = ? "
            "AND ended = 0 AND created_at > ?",
            (guild_id, message_id, time.time() - POLL_DURATION),
        )
        return cursor.rowcount > 0

    async def _latest_poll_id(self, ctx):
        """Message id of the most recent poll of the channel, if any."""
        async for message in ctx.channel.history(limit=50):
            if message.embeds and message.embeds[0].title in (POLL_TITLE, OLD_POLL_TITLE):
                if self.get_poll(ctx.guild.id, message.id):
                    return message.id
        return None

    # --- Commands ---

    @commands.command()
    async def poll(self, ctx, *, poll_data: str = None):
        """Create a poll.
        Usage: ,poll \"Question\" option1 | option2 | option3
        """
        if poll_data is None:
            return await ctx.send(
                "Usage: `,poll \"Question\" option1 | option2 | option3`"
            )

        # Parse: "Question" option1 | option2 | option3
        match = re.match(r'^"(.+)"\s+(.+)$', poll_data)
        if not match:
            return await ctx.send(
                "Invalid format. Use: `,poll \"Question\" option1 | option2 | option3`"
            )

        question = match.group(1)
        options_str = match.group(2)
        options = [opt.strip() for opt in options_str.split("|") if opt.strip()]

        if len(options) < 2:
            return await ctx.send("A poll must have at least 2 options.")

        if len(options) > 10:
            return await ctx.send("A poll cannot have more than 10 options.")

        embed = discord.Embed(
            title=POLL_TITLE,
            description=question + "\n\n" + "\n".join(f"{e} {o}" for e, o in zip(EMOJIS, options)),
            color=discord.Color.blurple(),
            timestamp=ctx.message.created_at,
        )
        embed.set_footer(text=f"Poll created by {ctx.author.display_name}")
        message = await ctx.send(embed=embed)
        self.create_poll(ctx.guild.id, message.id, question, options)
        for emoji in EMOJIS[:len(options)]:
            await message.add_reaction(emoji)

    @commands.command()
    async def pollresults(self, ctx, message_id: int = None):
        """Show the results of a poll."""
        if message_id is None:
            message_id = await self._latest_poll_id(ctx)
            if message_id is None:
                return await ctx.send("No poll found in this channel. Use `,pollresults <message_id>`.")

        poll = self.get_poll(ctx.guild.id, message_id)
        if poll is None:
            return await ctx.send("Poll not found.")
        try:
            message = await ctx.fetch_message(message_id)
        except discord.HTTPException:
            return await ctx.send("Poll message not found: run the command in the channel of the poll.")

        # The bot's own reaction, there to be clicked, is not a vote
        counts = {str(r.emoji): r.count - (1 if r.me else 0) for r in message.reactions}
        votes = [counts.get(emoji, 0) for emoji in EMOJIS[:len(poll["options"])]]
        total = sum(votes)
        lines = [result_line(option, count, total) for option, count in zip(poll["options"], votes)]
        embed = discord.Embed(
            title=f"{POLL_TITLE} - {'Ended' if poll['ended'] else 'Running'}",
            description=poll["question"][:2000] + "\n\n" + "\n".join(lines),
            color=discord.Color.gold() if poll["ended"] else discord.Color.blurple(),
        )
        embed.set_footer(text=f"Total votes: {total}")
        await ctx.send(embed=embed)

    @commands.command()
    async def pollclose(self, ctx, message_id: int = None):
        """Close a poll early."""
        if message_id is None:
            message_id = await self._latest_poll_id(ctx)
        if message_id is None:
            return await ctx.send("Usage: `,pollclose <message_id>`")
        if not self.end_poll(ctx.guild.id, message_id):
            return await ctx.send("Poll not found or already ended.")
        await ctx.send(f"✅ Poll {message_id} closed.")


def setup(bot, db):
    bot.add_cog(cmdpoll(bot, db))

import asyncio
import discord
from discord import app_commands
from discord.ext import commands

from mentions import asked_by


class cmdnotes(commands.Cog):
    """Text notes/tags, per server.

    Commands:
    - addtag [title]: adds a new note
    - removetag [title]: deletes an existing note
    - tagedit [title]: changes the content of an existing note
    - tagrename [old_title] [new_title]: renames a note
    - tag [title]: shows the content of a note
    - taglist: lists all the notes
    """

    def __init__(self, bot, db):
        self.bot = bot
        self.db = db
        self.lock = asyncio.Lock()

    @staticmethod
    def _gid(ctx_or_interaction) -> int:
        """Current guild, 0 in DMs (notes with 0 are the inherited/global notes)."""
        guild = getattr(ctx_or_interaction, "guild", None)
        return guild.id if guild else 0

    def get_note(self, guild_id: int, title: str):
        """Note of the server, falling back on the inherited global notes (guild_id 0)."""
        row = self.db.fetchone(
            "SELECT content FROM notes WHERE guild_id = ? AND title = ?", (guild_id, title)
        )
        if row is None and guild_id != 0:
            row = self.db.fetchone(
                "SELECT content FROM notes WHERE guild_id = 0 AND title = ?", (title,)
            )
        return row["content"] if row else None

    def set_note(self, guild_id: int, title: str, content: str):
        self.db.execute(
            "INSERT INTO notes (guild_id, title, content) VALUES (?, ?, ?) "
            "ON CONFLICT(guild_id, title) DO UPDATE SET content = excluded.content",
            (guild_id, title, content),
        )

    def delete_note(self, guild_id: int, title: str) -> bool:
        """Delete the note of the server, otherwise the inherited note with the same title."""
        cur = self.db.execute(
            "DELETE FROM notes WHERE guild_id = ? AND title = ?", (guild_id, title)
        )
        if cur.rowcount:
            return True
        if guild_id == 0:
            return False
        cur = self.db.execute("DELETE FROM notes WHERE guild_id = 0 AND title = ?", (title,))
        return bool(cur.rowcount)

    def rename_note(self, guild_id: int, old_title: str, new_title: str) -> bool:
        content = self.get_note(guild_id, old_title)
        if content is None:
            return False
        if old_title == new_title:
            return True
        self.set_note(guild_id, new_title, content)
        self.delete_note(guild_id, old_title)
        return True

    def list_notes(self, guild_id: int) -> list:
        rows = self.db.fetchall(
            "SELECT DISTINCT title FROM notes WHERE guild_id IN (?, 0) ORDER BY title",
            (guild_id,),
        )
        return [row["title"] for row in rows]

    async def _prompt(self, ctx, text: str, timeout: float = 60.0):
        await ctx.send(text)

        def check(m):
            return m.author == ctx.author and m.channel == ctx.channel

        try:
            return await self.bot.wait_for('message', check=check, timeout=timeout)
        except asyncio.TimeoutError:
            await ctx.send("⏱️ Timed out. The command was cancelled.")
            return None

    @commands.command()
    async def addtag(self, ctx, title: str):
        """Add a new note with the given title and content."""
        content = await self._prompt(ctx, "Enter the content of the note:")
        if content is None:
            return
        async with self.lock:
            self.set_note(self._gid(ctx), title, content.content)
        await ctx.send("✅ Note created.")

    @commands.command()
    async def removetag(self, ctx, title: str):
        """Delete an existing note by its title."""
        async with self.lock:
            if not self.delete_note(self._gid(ctx), title):
                await ctx.send("❌ Note not found.")
                return
        await ctx.send("✅ Note deleted.")

    @commands.command()
    async def tagedit(self, ctx, title: str):
        """Change the content of an existing note by its title."""
        if self.get_note(self._gid(ctx), title) is None:
            await ctx.send("❌ Note not found.")
            return

        content = await self._prompt(ctx, "Enter the new content of the note:")
        if content is None:
            return
        async with self.lock:
            self.set_note(self._gid(ctx), title, content.content)
        await ctx.send("✅ Note changed.")

    @commands.command()
    async def tagrename(self, ctx, old_title: str, new_title: str):
        """Change the name of a note."""
        async with self.lock:
            if not self.rename_note(self._gid(ctx), old_title, new_title):
                await ctx.send("❌ Note not found.")
                return
        await ctx.send("✅ Note renamed.")

    @commands.command()
    async def tag(self, ctx, title: str):
        """Show the content of the note with the given title."""
        content = self.get_note(self._gid(ctx), title)
        if content is not None:
            await ctx.send(content, allowed_mentions=asked_by(content))
        else:
            await ctx.send(f"❌ No note found with the title '{title}'.")

    @app_commands.command(name="tag")
    @app_commands.describe(title="The title of the note")
    async def tag_slash(self, interaction: discord.Interaction, title: str):
        """Show the content of a note."""
        content = self.get_note(self._gid(interaction), title)
        if content is not None:
            await interaction.response.send_message(content, allowed_mentions=asked_by(content))
        else:
            await interaction.response.send_message(f"❌ No note found with the title '{title}'.")

    @commands.command()
    async def taglist(self, ctx):
        """Show all the notes in a list."""
        titles = self.list_notes(self._gid(ctx))
        description = "\n".join(titles) if titles else "(no note)"
        embed = discord.Embed(title="List of notes", description=description, color=discord.Color.green())
        await ctx.send(embed=embed)

    @app_commands.command(name="taglist")
    async def taglist_slash(self, interaction: discord.Interaction):
        """Show all the notes in a list."""
        titles = self.list_notes(self._gid(interaction))
        description = "\n".join(titles) if titles else "(no note)"
        embed = discord.Embed(title="List of notes", description=description, color=discord.Color.green())
        await interaction.response.send_message(embed=embed)


def setup(bot, db):
    bot.add_cog(cmdnotes(bot, db))

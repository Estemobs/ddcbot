import json
import re

import discord
from discord.ext import commands

from mentions import asked_by


def split_definition(text: str):
    """(name, answer) around the first `=` or `->`, None without separator.
    Only the first one counts: the answer may hold others (a URL has `=`)."""
    parts = re.split(r"->|=", text, maxsplit=1)
    return (parts[0].strip(), parts[1].strip()) if len(parts) == 2 else None


class cmdcustom(commands.Cog):
    def __init__(self, bot, db):
        self.bot = bot
        self.db = db

    # --- Configuration ---

    def set_custom_command(self, guild_id: int, command_name: str, response: str):
        self.db.execute(
            "INSERT INTO custom_commands (guild_id, command_name, response) "
            "VALUES (?, ?, ?) "
            "ON CONFLICT(guild_id, command_name) DO UPDATE SET "
            "response=excluded.response",
            (guild_id, command_name.lower(), response),
        )

    def get_custom_command(self, guild_id: int, command_name: str):
        row = self.db.fetchone(
            "SELECT response FROM custom_commands WHERE guild_id = ? AND command_name = ?",
            (guild_id, command_name.lower()),
        )
        return row["response"] if row else None

    def list_custom_commands(self, guild_id: int) -> list:
        rows = self.db.fetchall(
            "SELECT command_name, response FROM custom_commands WHERE guild_id = ?",
            (guild_id,),
        )
        return [{"name": row["command_name"], "response": row["response"]} for row in rows]

    def delete_custom_command(self, guild_id: int, command_name: str):
        self.db.execute(
            "DELETE FROM custom_commands WHERE guild_id = ? AND command_name = ?",
            (guild_id, command_name.lower()),
        )

    # --- Command processing ---

    async def process_custom_commands(self, message: discord.Message) -> bool:
        """Process custom commands in messages. Returns True if a custom command was matched."""
        if message.author.bot:
            return False
        if not message.guild:
            return False

        guild_id = message.guild.id
        cmd_name = message.content.strip().lower()

        # Check if the message is just the command (optionally with prefix)
        # Custom commands are triggered by ,commandname
        if not cmd_name.startswith(","):
            return False

        cmd_name = cmd_name[1:]  # Remove the comma
        response = self.get_custom_command(guild_id, cmd_name)
        if response is None:
            return False

        # Read before {server} is replaced
        mentions = asked_by(response)

        # Send the response
        # Check if the response contains placeholders
        if "{user}" in response:
            response = response.replace("{user}", message.author.mention)
        if "{server}" in response:
            response = response.replace("{server}", message.guild.name)
        if "{count}" in response:
            member_count = message.guild.member_count
            response = response.replace("{count}", str(member_count))

        # Send as embed or message
        if response.startswith("{") and response.endswith("}"):
            # Try to parse as JSON embed
            try:
                embed_data = json.loads(response)
                embed = discord.Embed.from_dict(embed_data)
                await message.channel.send(embed=embed)
                return True
            except (json.JSONDecodeError, Exception):
                pass

        await message.channel.send(response, allowed_mentions=mentions)
        return True

    # --- Commands ---

    @commands.command()
    async def cmdadd(self, ctx, *, command_and_response: str = None):
        """Add a custom command.
        Usage: ,cmdadd command_name = response
        or: ,cmdadd command_name -> response
        """
        if command_and_response is None:
            return await ctx.send(
                "Usage: `,cmdadd command_name = response`\n"
                "Or: `,cmdadd command_name -> response`"
            )

        parsed = split_definition(command_and_response)
        if parsed is None:
            return await ctx.send(
                "Invalid format. Use `=` or `->` between the command and the response."
            )
        cmd_name, response = parsed

        if not cmd_name:
            return await ctx.send("The name of the command cannot be empty.")
        if not response:
            return await ctx.send("The response cannot be empty.")

        self.set_custom_command(ctx.guild.id, cmd_name, response)
        await ctx.send(
            f"✅ Custom command **`{cmd_name}`** saved!"
        )

    @commands.command()
    async def cmdlist(self, ctx):
        """List all the custom commands."""
        commands_list = self.list_custom_commands(ctx.guild.id)
        if not commands_list:
            return await ctx.send("No custom command configured for this server.")

        # Build the response
        lines = []
        for cmd in commands_list:
            # Truncate long responses for display
            resp = cmd["response"]
            if len(resp) > 100:
                resp = resp[:97] + "..."
            lines.append(f"**{cmd['name'][:80]}** : {resp}")

        await ctx.send(
            "Custom commands:\n" + "\n".join(lines[:10])
            + (f"\n...\nTotal: {len(commands_list)} commands" if len(commands_list) > 10 else "")
        )

    @commands.command()
    async def cmdrm(self, ctx, *, command_name: str = None):
        """Delete a custom command."""
        if command_name is None:
            return await ctx.send("Usage: `,cmdrm command_name`")

        self.delete_custom_command(ctx.guild.id, command_name)
        await ctx.send(
            f"✅ Command **`{command_name}`** deleted!"
        )

    @commands.command()
    async def cmdedit(self, ctx, cmd_name: str = None, *, new_response: str = None):
        """Change a custom command."""
        if cmd_name is None:
            return await ctx.send("Usage: `,cmdedit command_name -> new_response`")
        if new_response is None:
            return await ctx.send("Usage: `,cmdedit command_name -> new_response`")

        # The documented form is "name -> answer": the separator is not part of it
        new_response = re.sub(r"^(->|=)\s*", "", new_response)
        if not new_response:
            return await ctx.send("The response cannot be empty.")
        self.set_custom_command(ctx.guild.id, cmd_name, new_response)
        await ctx.send(
            f"✅ Command **`{cmd_name}`** changed!"
        )

    # --- Message processing ---

    @commands.Cog.listener()
    async def on_message(self, message: discord.Message):
        # Do NOT call bot.process_commands here: a Cog listener is added to the
        # default on_message of commands.Bot, it does not replace it. The dispatch
        # has therefore already happened, and a second call ran every command of the
        # bot twice (double debit, duplicated logs, and 404 on the commands that
        # delete their own channel).
        await self.process_custom_commands(message)


def setup(bot, db):
    cog = cmdcustom(bot, db)
    bot.add_cog(cog)
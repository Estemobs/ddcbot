"""Support ticket system.

Lets members open a private channel with the staff, from a button or with the
`,ticket` command.

`,ticketpanel` publishes the panel that members click; `,ticketconfig` groups
the settings, including the activation and the closing message, which could
only be reached from the dashboard.
"""

import time

import discord
from discord.ext import commands

from cog_defaults import DEFAULT_TICKET_CONFIG
from settings_fields import Field, FieldError, apply_field, describe_fields

# The ids are fixed: this is what lets the buttons keep working after a restart
# of the bot, on messages that are already published.
OPEN_BUTTON_ID = "ddcbot:ticket:open"
CLOSE_BUTTON_ID = "ddcbot:ticket:close"

TICKET_FIELDS = {
    "enabled": Field("bool", "Tickets enabled"),
    "category": Field("id", "Category where the ticket channels are created"),
    "logchannel": Field("id", "Ticket log channel"),
    "max": Field("int", "Tickets open at the same time per member", minimum=1, maximum=50),
    "welcome": Field("text", "Message shown when a ticket opens"),
    "closing": Field("text", "Message shown when a ticket closes"),
}
TICKET_FIELD_COLUMNS = {
    "enabled": "enabled", "category": "category_id", "logchannel": "log_channel_id",
    "max": "max_open_tickets", "welcome": "welcome_message",
    "closing": "close_message",
}


class TicketPanelView(discord.ui.View):
    """Permanent panel: a button that opens a ticket.

    timeout=None and a fixed custom_id make the view persistent: the button stays
    active on a message published weeks ago, as long as the cog registers the
    view again at startup.
    """

    def __init__(self, cog):
        super().__init__(timeout=None)
        self.cog = cog

    @discord.ui.button(label="Open a ticket", emoji="🎫",
                       style=discord.ButtonStyle.primary, custom_id=OPEN_BUTTON_ID)
    async def open_ticket(self, interaction: discord.Interaction, button: discord.ui.Button):
        channel, problem = await self.cog.open_ticket(interaction.guild, interaction.user)
        if problem:
            await interaction.response.send_message(f"❌ {problem}", ephemeral=True)
            return
        await interaction.response.send_message(
            f"✅ Your ticket: {channel.mention}", ephemeral=True
        )


class TicketCloseView(discord.ui.View):
    """Close button, published in the ticket channel."""

    def __init__(self, cog):
        super().__init__(timeout=None)
        self.cog = cog

    @discord.ui.button(label="Close the ticket", emoji="🔒",
                       style=discord.ButtonStyle.danger, custom_id=CLOSE_BUTTON_ID)
    async def close(self, interaction: discord.Interaction, button: discord.ui.Button):
        await interaction.response.send_message("🔒 Closing the ticket…")
        await self.cog.close_and_delete(
            interaction.channel, interaction.user, "Closed from the button"
        )


class cmdtickets(commands.Cog):
    def __init__(self, bot, db):
        self.bot = bot
        self.db = db
        self._cfg_initialized = set()

    def get_config(self, guild_id: int) -> dict:
        if guild_id not in self._cfg_initialized:
            self._cfg_initialized.add(guild_id)
            self.db.execute(
                "INSERT OR IGNORE INTO ticket_config "
                "(guild_id, enabled, category_id, log_channel_id, welcome_message, close_message, max_open_tickets) "
                "VALUES (?, 0, NULL, NULL, ?, ?, 5)",
                (guild_id, DEFAULT_TICKET_CONFIG["welcome_message"], DEFAULT_TICKET_CONFIG["close_message"]),
            )
        row = self.db.fetchone(
            "SELECT enabled, category_id, log_channel_id, welcome_message, close_message, max_open_tickets "
            "FROM ticket_config WHERE guild_id = ?", (guild_id,),
        )
        return {
            "enabled": bool(row["enabled"]),
            "category_id": row["category_id"],
            "log_channel_id": row["log_channel_id"],
            "welcome_message": row["welcome_message"],
            "close_message": row["close_message"],
            "max_open_tickets": row["max_open_tickets"],
        }

    def save_config(self, guild_id: int, **fields):
        self.get_config(guild_id)
        assignments, values = [], []
        for key, value in fields.items():
            assignments.append(f"{key} = ?")
            values.append(int(value) if isinstance(value, bool) else value)
        values.append(guild_id)
        self.db.execute(f"UPDATE ticket_config SET {', '.join(assignments)} WHERE guild_id = ?", values)

    def get_open_count(self, guild_id: int, user_id: int) -> int:
        row = self.db.fetchone(
            "SELECT COUNT(*) as c FROM tickets WHERE guild_id = ? AND user_id = ? AND status = 'open'",
            (guild_id, user_id),
        )
        return row["c"] if row else 0

    def create_ticket_record(self, guild_id: int, user_id: int, channel_id: int):
        self.db.execute(
            "INSERT INTO tickets (guild_id, user_id, channel_id, status, created_at) "
            "VALUES (?, ?, ?, 'open', ?)", (guild_id, user_id, channel_id, time.time()),
        )
        self.db.execute(
            "INSERT INTO ticket_counter (guild_id, counter) VALUES (?, 1) "
            "ON CONFLICT(guild_id) DO UPDATE SET counter = counter + 1", (guild_id,),
        )

    def close_ticket(self, channel_id: int):
        self.db.execute(
            "UPDATE tickets SET status = 'closed', closed_at = ? WHERE channel_id = ?",
            (time.time(), channel_id),
        )

    def is_ticket(self, channel_id: int) -> bool:
        """Was this channel created for a ticket? Its name proves nothing: closing deletes it.

        Closed tickets count too, so that closing can be retried when the deletion failed.
        """
        return self.db.fetchone("SELECT 1 FROM tickets WHERE channel_id = ?", (channel_id,)) is not None

    def get_ticket_number(self, guild_id: int) -> int:
        row = self.db.fetchone("SELECT counter FROM ticket_counter WHERE guild_id = ?", (guild_id,))
        return row["counter"] if row else 0

    async def open_ticket(self, guild, member):
        """Create the ticket channel. Returns (channel, None) or (None, refusal reason)."""
        cfg = self.get_config(guild.id)
        if not cfg["enabled"]:
            return None, "Tickets are disabled on this server."
        if self.get_open_count(guild.id, member.id) >= cfg["max_open_tickets"]:
            return None, f"You already have {cfg['max_open_tickets']} open ticket(s)."
        if not cfg["category_id"]:
            return None, "Tickets are not configured (missing category)."
        category = guild.get_channel(cfg["category_id"])
        if category is None:
            return None, "The ticket category no longer exists."

        number = self.get_ticket_number(guild.id) + 1
        overwrites = {
            guild.default_role: discord.PermissionOverwrite(view_channel=False),
            member: discord.PermissionOverwrite(view_channel=True, send_messages=True),
            guild.me: discord.PermissionOverwrite(
                view_channel=True, send_messages=True, manage_channels=True
            ),
        }
        try:
            channel = await guild.create_text_channel(
                f"ticket-{number:04d}", category=category, overwrites=overwrites,
                topic=f"Ticket #{number} from {member}",
            )
        except discord.Forbidden:
            return None, "The bot does not have permission to create the channel."
        except discord.HTTPException as exc:
            return None, f"Could not create the channel: {exc}"

        self.create_ticket_record(guild.id, member.id, channel.id)
        embed = discord.Embed(
            title=f"🎫 Ticket #{number:04d}",
            description=cfg["welcome_message"],
            color=discord.Color.green(),
        )
        embed.set_footer(text=f"Ticket created by {member}")
        await channel.send(content=member.mention, embed=embed, view=TicketCloseView(self))
        return channel, None

    async def close_and_delete(self, channel, author, reason: str):
        """Log the closing, then delete the channel."""
        guild = channel.guild
        cfg = self.get_config(guild.id)
        self.close_ticket(channel.id)

        log_channel = self.bot.get_channel(cfg["log_channel_id"]) if cfg["log_channel_id"] else None
        if log_channel is not None:
            log_embed = discord.Embed(
                title="🎫 Ticket closed",
                description=f"Channel: {channel.name}\nClosed by: {author.mention}\n"
                            f"Reason: {reason}",
                color=discord.Color.orange(),
            )
            try:
                await log_channel.send(embed=log_embed)
            except (discord.Forbidden, discord.HTTPException):
                pass
        try:
            await channel.delete(reason=f"Ticket closed by {author}")
        except discord.NotFound:
            pass  # channel already deleted: nothing to report
        except discord.Forbidden:
            pass

    @commands.Cog.listener()
    async def on_ready(self):
        # Registers the views again so that the published buttons stay active.
        try:
            self.bot.add_view(TicketPanelView(self))
            self.bot.add_view(TicketCloseView(self))
        except Exception as exc:
            print(f"[DEBUG] Could not register the ticket views again: {exc}")

    @commands.Cog.listener()
    async def on_guild_channel_delete(self, channel):
        # Deleted by hand: an open ticket would count against its author for ever
        self.db.execute(
            "UPDATE tickets SET status = 'closed', closed_at = ? "
            "WHERE channel_id = ? AND status = 'open'",
            (time.time(), channel.id),
        )

    @commands.command()
    async def ticketpanel(self, ctx, channel: discord.TextChannel = None):
        """Publish the panel that members click to open a ticket."""
        cfg = self.get_config(ctx.guild.id)
        target = channel or ctx.channel
        embed = discord.Embed(
            title="🎫 Need help?",
            description=cfg["welcome_message"],
            color=discord.Color.blurple(),
        )
        embed.set_footer(text="Click the button to open a private ticket.")
        try:
            await target.send(embed=embed, view=TicketPanelView(self))
        except discord.Forbidden:
            await ctx.send("❌ The bot cannot write in this channel.")
            return
        if not cfg["enabled"]:
            await ctx.send(
                "⚠️ Panel published, but tickets are disabled: "
                "`,ticketconfig enabled on`."
            )
        elif target.id != ctx.channel.id:
            await ctx.send(f"✅ Panel published in {target.mention}.")

    @commands.command()
    async def ticketconfig(self, ctx, field: str = None, *, value: str = None):
        """,ticketconfig <field> <value>: without a field, shows the settings."""
        cfg = self.get_config(ctx.guild.id)
        if field is None:
            current = {key: cfg[column] for key, column in TICKET_FIELD_COLUMNS.items()}
            embed = discord.Embed(
                title="🎫 Ticket settings",
                description=describe_fields(TICKET_FIELDS, current),
                color=discord.Color.blue(),
            )
            embed.set_footer(text="Publish the panel: ,ticketpanel [#channel]")
            await ctx.send(embed=embed)
            return
        try:
            key, parsed = apply_field(TICKET_FIELDS, field, value)
        except FieldError as exc:
            await ctx.send(f"❌ {exc}")
            return
        self.save_config(ctx.guild.id, **{TICKET_FIELD_COLUMNS[key]: parsed})
        await ctx.send(f"✅ `{key}` = **{parsed}**")

    @commands.command()
    async def ticketcategory(self, ctx, category: discord.CategoryChannel = None):
        """Set the category for the tickets."""
        if category is None:
            await ctx.send("Usage: `,ticketcategory #category`")
            return
        self.save_config(ctx.guild.id, category_id=category.id)
        await ctx.send(f"✅ Ticket category set to **{category.name}**.")

    @commands.command()
    async def ticketwelcome(self, ctx, *, message: str = None):
        """Set the welcome message of the tickets."""
        if message is None:
            await ctx.send("Usage: `,ticketwelcome Your message`")
            return
        self.save_config(ctx.guild.id, welcome_message=message)
        await ctx.send("✅ Welcome message updated.")

    @commands.command()
    async def ticketmax(self, ctx, max_tickets: int = None):
        """Set the maximum number of open tickets per user."""
        if max_tickets is None or max_tickets < 1:
            await ctx.send("Usage: `,ticketmax 5`")
            return
        self.save_config(ctx.guild.id, max_open_tickets=max_tickets)
        await ctx.send(f"✅ Maximum open tickets set to `{max_tickets}`.")

    @commands.command()
    async def ticketlog(self, ctx, channel: discord.TextChannel = None):
        """Set the log channel of the tickets."""
        if channel is None:
            self.save_config(ctx.guild.id, log_channel_id=None)
            await ctx.send("Ticket logs disabled.")
        else:
            self.save_config(ctx.guild.id, log_channel_id=channel.id)
            await ctx.send(f"✅ Ticket log channel set to {channel.mention}.")

    @commands.command()
    async def ticket(self, ctx):
        """Create a support ticket."""
        channel, problem = await self.open_ticket(ctx.guild, ctx.author)
        if problem:
            await ctx.send(f"❌ {problem}")
            return
        await ctx.send(f"✅ Ticket cree : {channel.mention}", delete_after=10)

    @commands.command()
    async def closeticket(self, ctx, *, reason: str = "No reason"):
        """Close the current ticket (usable in the ticket channel)."""
        if not self.is_ticket(ctx.channel.id):
            await ctx.send("❌ This command can only be used in a ticket channel.")
            return

        cfg = self.get_config(ctx.guild.id)
        embed = discord.Embed(
            title="🔒 Ticket closed",
            description=f"{cfg['close_message'] or 'Ticket closed.'}\n\nReason: {reason}",
            color=discord.Color.red(),
        )
        embed.set_footer(text=f"Closed by {ctx.author}")
        await ctx.send(embed=embed)
        await self.close_and_delete(ctx.channel, ctx.author, reason)


def setup(bot, db):
    bot.add_cog(cmdtickets(bot, db))

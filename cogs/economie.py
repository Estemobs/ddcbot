import discord
from discord import app_commands
from discord.ext import commands


DEFAULT_ECO_CONFIG = {
    "allow_transfers": True,
    "max_transfer": 10000,
    "allow_negative_balances": False,
    "log_channel_id": None,
}


class EconomyPanelView(discord.ui.View):
    def __init__(self, cog, guild_id: int, author_id: int):
        super().__init__(timeout=300)
        self.cog = cog
        self.guild_id = guild_id
        self.author_id = author_id

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id != self.author_id:
            await interaction.response.send_message(
                "Only the author of the command can change this panel.",
                ephemeral=True,
            )
            return False
        if not interaction.user.guild_permissions.manage_guild:
            await interaction.response.send_message(
                "Missing permission: Manage Server.",
                ephemeral=True,
            )
            return False
        return True

    async def refresh(self, interaction: discord.Interaction):
        cfg = self.cog.get_eco_config(interaction.guild.id)
        embed = self.cog.build_eco_panel_embed(interaction.guild, cfg)
        await interaction.response.edit_message(embed=embed, view=self)

    @discord.ui.button(label="Toggle transfers", style=discord.ButtonStyle.primary, row=0)
    async def toggle_transfers(self, interaction: discord.Interaction, button: discord.ui.Button):
        cfg = self.cog.get_eco_config(self.guild_id)
        self.cog.update_eco_config(self.guild_id, allow_transfers=not cfg["allow_transfers"])
        await self.refresh(interaction)

    @discord.ui.button(label="Max transfer +500", style=discord.ButtonStyle.secondary, row=0)
    async def max_plus(self, interaction: discord.Interaction, button: discord.ui.Button):
        cfg = self.cog.get_eco_config(self.guild_id)
        self.cog.update_eco_config(self.guild_id, max_transfer=cfg["max_transfer"] + 500)
        await self.refresh(interaction)

    @discord.ui.button(label="Max transfer -500", style=discord.ButtonStyle.secondary, row=0)
    async def max_minus(self, interaction: discord.Interaction, button: discord.ui.Button):
        cfg = self.cog.get_eco_config(self.guild_id)
        self.cog.update_eco_config(self.guild_id, max_transfer=max(1, cfg["max_transfer"] - 500))
        await self.refresh(interaction)

    @discord.ui.button(label="Toggle negative balance", style=discord.ButtonStyle.primary, row=1)
    async def toggle_negative(self, interaction: discord.Interaction, button: discord.ui.Button):
        cfg = self.cog.get_eco_config(self.guild_id)
        self.cog.update_eco_config(self.guild_id, allow_negative_balances=not cfg["allow_negative_balances"])
        await self.refresh(interaction)

    @discord.ui.button(label="Log channel = here", style=discord.ButtonStyle.secondary, row=1)
    async def set_log_here(self, interaction: discord.Interaction, button: discord.ui.Button):
        self.cog.update_eco_config(self.guild_id, log_channel_id=interaction.channel_id)
        await self.refresh(interaction)

    @discord.ui.button(label="Reset", style=discord.ButtonStyle.danger, row=1)
    async def reset_defaults(self, interaction: discord.Interaction, button: discord.ui.Button):
        self.cog.reset_eco_config(self.guild_id)
        await self.refresh(interaction)

    @discord.ui.button(label="Close", style=discord.ButtonStyle.danger, row=2)
    async def close_panel(self, interaction: discord.Interaction, button: discord.ui.Button):
        for child in self.children:
            child.disabled = True
        cfg = self.cog.get_eco_config(interaction.guild.id)
        embed = self.cog.build_eco_panel_embed(interaction.guild, cfg)
        embed.set_footer(text="Panel closed")
        await interaction.response.edit_message(embed=embed, view=self)


class cmdeco(commands.Cog):
    def __init__(self, bot, db):
        self.bot = bot
        self.db = db

    # --- balances ---

    def has_account(self, user_id: int) -> bool:
        return self.db.fetchone("SELECT 1 FROM balances WHERE user_id = ?", (user_id,)) is not None

    def get_balance(self, user_id: int) -> float:
        row = self.db.fetchone("SELECT amount FROM balances WHERE user_id = ?", (user_id,))
        return row["amount"] if row else 0.0

    def create_account(self, user_id: int, amount: float = 0.0):
        self.db.execute("INSERT OR IGNORE INTO balances (user_id, amount) VALUES (?, ?)", (user_id, amount))

    def add_balance(self, user_id: int, delta: float):
        self.db.execute(
            "INSERT INTO balances (user_id, amount) VALUES (?, ?) "
            "ON CONFLICT(user_id) DO UPDATE SET amount = amount + excluded.amount",
            (user_id, delta),
        )

    def set_balance(self, user_id: int, amount: float):
        self.db.execute(
            "INSERT INTO balances (user_id, amount) VALUES (?, ?) "
            "ON CONFLICT(user_id) DO UPDATE SET amount = excluded.amount",
            (user_id, amount),
        )

    # --- economy config per server ---

    def get_eco_config(self, guild_id: int) -> dict:
        self.db.execute(
            "INSERT OR IGNORE INTO economy_config "
            "(guild_id, allow_transfers, max_transfer, allow_negative_balances, log_channel_id) "
            "VALUES (?, ?, ?, ?, ?)",
            (
                guild_id,
                int(DEFAULT_ECO_CONFIG["allow_transfers"]),
                DEFAULT_ECO_CONFIG["max_transfer"],
                int(DEFAULT_ECO_CONFIG["allow_negative_balances"]),
                DEFAULT_ECO_CONFIG["log_channel_id"],
            ),
        )
        row = self.db.fetchone(
            "SELECT allow_transfers, max_transfer, allow_negative_balances, log_channel_id, "
            "starting_balance FROM economy_config WHERE guild_id = ?",
            (guild_id,),
        )
        return {
            "allow_transfers": bool(row["allow_transfers"]),
            "max_transfer": row["max_transfer"],
            "allow_negative_balances": bool(row["allow_negative_balances"]),
            "log_channel_id": row["log_channel_id"],
            "starting_balance": row["starting_balance"],
        }

    @commands.Cog.listener()
    async def on_member_join(self, member):
        """Credit the configured starting balance (0 = disabled).

        The credit only happens if the member has no account yet, so that leaving and
        coming back does not work as a cash machine.
        """
        if member.bot:
            return
        cfg = self.get_eco_config(member.guild.id)
        amount = cfg.get("starting_balance") or 0
        if amount <= 0:
            return
        if self.db.fetchone("SELECT 1 FROM balances WHERE user_id = ?", (member.id,)):
            return
        self.add_balance(member.id, amount)
        self.db.log_transaction(member.guild.id, member.id, amount, "welcome", "starting balance")
        await self.send_eco_log(
            member.guild, f"[ECO] starting balance {amount} credited to {member.mention}"
        )

    def update_eco_config(self, guild_id: int, **fields):
        self.get_eco_config(guild_id)
        assignments = []
        values = []
        for key, value in fields.items():
            assignments.append(f"{key} = ?")
            values.append(int(value) if isinstance(value, bool) else value)
        values.append(guild_id)
        self.db.execute(
            f"UPDATE economy_config SET {', '.join(assignments)} WHERE guild_id = ?",
            values,
        )

    def reset_eco_config(self, guild_id: int):
        self.db.execute(
            "INSERT INTO economy_config "
            "(guild_id, allow_transfers, max_transfer, allow_negative_balances, log_channel_id) "
            "VALUES (?, ?, ?, ?, ?) "
            "ON CONFLICT(guild_id) DO UPDATE SET allow_transfers=excluded.allow_transfers, "
            "max_transfer=excluded.max_transfer, allow_negative_balances=excluded.allow_negative_balances, "
            "log_channel_id=excluded.log_channel_id",
            (
                guild_id,
                int(DEFAULT_ECO_CONFIG["allow_transfers"]),
                DEFAULT_ECO_CONFIG["max_transfer"],
                int(DEFAULT_ECO_CONFIG["allow_negative_balances"]),
                DEFAULT_ECO_CONFIG["log_channel_id"],
            ),
        )

    async def send_eco_log(self, guild: discord.Guild, message: str):
        cfg = self.get_eco_config(guild.id)
        channel_id = cfg.get("log_channel_id")
        if not channel_id:
            return
        channel = guild.get_channel(channel_id)
        if channel:
            await channel.send(message)

    def build_eco_panel_embed(self, guild: discord.Guild, cfg: dict):
        channel_id = cfg.get("log_channel_id")
        log_channel = guild.get_channel(channel_id) if channel_id else None
        log_label = f"#{log_channel.name}" if log_channel else "Not set"

        embed = discord.Embed(
            title="Economy panel",
            description="Global configuration of the server economy.",
            color=discord.Color.gold(),
        )
        embed.add_field(name="Transfers between members", value="Enabled" if cfg["allow_transfers"] else "Disabled", inline=True)
        embed.add_field(name="Max transfer", value=str(cfg["max_transfer"]), inline=True)
        embed.add_field(name="Negative balance", value="Allowed" if cfg["allow_negative_balances"] else "Forbidden", inline=True)
        embed.add_field(name="Log channel", value=log_label, inline=False)
        embed.set_footer(text=f"Server: {guild.name}")
        return embed

    @commands.command()
    async def ecopanel(self, ctx):
        cfg = self.get_eco_config(ctx.guild.id)
        embed = self.build_eco_panel_embed(ctx.guild, cfg)
        view = EconomyPanelView(self, ctx.guild.id, ctx.author.id)
        await ctx.send(embed=embed, view=view)

    @commands.command()
    async def mybalance(self, ctx):
        member = ctx.author
        if not self.has_account(member.id):
            self.create_account(member.id, 0)
            await ctx.send('Your balance is **0.00** coins.')
        else:
            await ctx.send(f'Your balance is **{self.get_balance(member.id):.2f}** coins.')

    @app_commands.command(name="balance")
    @app_commands.describe(member="The member whose balance to show (empty = you)")
    async def balance_slash(self, interaction: discord.Interaction, member: discord.Member = None):
        """Show the balance of a member."""
        member = member or interaction.user
        if not self.has_account(member.id):
            await interaction.response.send_message(f'{member.mention} has a balance of **0.00** coins.')
        else:
            await interaction.response.send_message(
                f'{member.mention} has a balance of **{self.get_balance(member.id):.2f}** coins.'
            )

    @commands.command()
    async def balance(self, ctx, member: discord.Member):
        if not self.has_account(member.id):
            self.create_account(member.id, 0)
            await ctx.send(f'An account was created for {member.mention} with a balance of {self.get_balance(member.id):.2f}.')
        else:
            await ctx.send(f'{member.mention} has a balance of {self.get_balance(member.id):.2f}.')

    @commands.command()
    async def addmoney(self, ctx, member: discord.Member, amount: float):
        if amount <= 0:
            await ctx.send("The amount must be greater than 0.")
            return
        if not self.has_account(member.id):
            self.create_account(member.id, amount)
            await ctx.send(f'An account was created for {member.mention} with a balance of {amount:.2f}.')
        else:
            self.add_balance(member.id, amount)
            await ctx.send(f'{amount:.2f} was added to the account of {member.mention}. New balance: {self.get_balance(member.id):.2f}.')
        self.db.log_transaction(ctx.guild.id, member.id, amount, "admin_add", f"by {ctx.author.display_name}")
        await self.send_eco_log(ctx.guild, f"[ECO] +{amount:.2f} for {member.mention} by {ctx.author.mention}")

    @commands.command()
    async def removemoney(self, ctx, member: discord.Member, amount: float):
        if amount <= 0:
            await ctx.send("The amount must be greater than 0.")
            return
        if not self.has_account(member.id):
            await ctx.send(f"{member.mention} has no account.")
            return
        cfg = self.get_eco_config(ctx.guild.id)
        current = self.get_balance(member.id)
        if cfg["allow_negative_balances"] or current >= amount:
            self.add_balance(member.id, -amount)
            await ctx.send(f'{amount:.2f} was removed from the account of {member.mention}. New balance: {self.get_balance(member.id):.2f}.')
            self.db.log_transaction(ctx.guild.id, member.id, -amount, "admin_remove", f"by {ctx.author.display_name}")
            await self.send_eco_log(ctx.guild, f"[ECO] -{amount:.2f} for {member.mention} by {ctx.author.mention}")
        else:
            await ctx.send(f"{member.mention} does not have enough funds to remove {amount:.2f}. Current balance: {current:.2f}.")

    @commands.command()
    async def pay(self, ctx, member: discord.Member, amount: float):
        cfg = self.get_eco_config(ctx.guild.id)
        if not cfg["allow_transfers"]:
            await ctx.send("Transfers between members are disabled on this server.")
            return
        if amount <= 0:
            await ctx.send("The amount must be greater than 0.")
            return
        if amount > cfg["max_transfer"]:
            await ctx.send(f"Amount too high. Maximum allowed: {cfg['max_transfer']}.")
            return
        if not self.has_account(ctx.author.id):
            await ctx.send("You have no account.")
            return
        if self.get_balance(ctx.author.id) < amount:
            await ctx.send("You do not have enough money in your account.")
            return
        self.add_balance(member.id, amount)
        self.add_balance(ctx.author.id, -amount)
        self.db.log_transaction(ctx.guild.id, ctx.author.id, -amount, "transfer", f"vers {member.display_name}")
        self.db.log_transaction(ctx.guild.id, member.id, amount, "transfer", f"de {ctx.author.display_name}")
        await ctx.send(f"{amount:.2f} was given to {member.mention}. Your new balance is {self.get_balance(ctx.author.id):.2f}.")
        await self.send_eco_log(ctx.guild, f"[ECO] transfer of {amount:.2f} from {ctx.author.mention} to {member.mention}")

    @app_commands.command(name="pay")
    @app_commands.describe(member="The member to give money to", amount="The amount to transfer")
    async def pay_slash(self, interaction: discord.Interaction, member: discord.Member, amount: float):
        """Give money to a member."""
        cfg = self.get_eco_config(interaction.guild.id)
        if not cfg["allow_transfers"]:
            await interaction.response.send_message("Transfers between members are disabled on this server.")
            return
        if amount <= 0:
            await interaction.response.send_message("The amount must be greater than 0.")
            return
        if amount > cfg["max_transfer"]:
            await interaction.response.send_message(f"Amount too high. Maximum allowed: {cfg['max_transfer']}.")
            return
        if not self.has_account(interaction.user.id):
            await interaction.response.send_message("You have no account.")
            return
        if self.get_balance(interaction.user.id) < amount:
            await interaction.response.send_message("You do not have enough money in your account.")
            return
        self.add_balance(member.id, amount)
        self.add_balance(interaction.user.id, -amount)
        self.db.log_transaction(interaction.guild.id, interaction.user.id, -amount, "transfer", f"vers {member.display_name}")
        self.db.log_transaction(interaction.guild.id, member.id, amount, "transfer", f"de {interaction.user.display_name}")
        await interaction.response.send_message(
            f"{amount:.2f} was given to {member.mention}. "
            f"Your new balance is {self.get_balance(interaction.user.id):.2f}."
        )
        await self.send_eco_log(
            interaction.guild,
            f"[ECO] transfer of {amount:.2f} from {interaction.user.mention} to {member.mention}",
        )

    @commands.command()
    async def leaderboard(self, ctx):
        rows = self.db.fetchall("SELECT user_id, amount FROM balances WHERE amount > 0 ORDER BY amount DESC LIMIT 10")
        embed = discord.Embed(title="Top 10 richest users:", color=0xffd700)
        for i, row in enumerate(rows):
            member = ctx.guild.get_member(row["user_id"])
            if member:
                embed.add_field(name=f"{i+1}. {member.display_name}", value=f"{row['amount']:.2f}", inline=False)
        await ctx.send(embed=embed)

    @app_commands.command(name="leaderboard")
    async def leaderboard_slash(self, interaction: discord.Interaction):
        """Show the Top 10 richest members of the server."""
        rows = self.db.fetchall("SELECT user_id, amount FROM balances WHERE amount > 0 ORDER BY amount DESC LIMIT 10")
        embed = discord.Embed(title="Top 10 richest users:", color=0xffd700)
        for i, row in enumerate(rows):
            member = interaction.guild.get_member(row["user_id"]) if interaction.guild else None
            if member:
                embed.add_field(name=f"{i+1}. {member.display_name}", value=f"{row['amount']:.2f}", inline=False)
        await interaction.response.send_message(embed=embed)

    @commands.command()
    async def clean_leaderboard(self, ctx):
        server_user_ids = {member.id for member in ctx.guild.members}
        rows = self.db.fetchall("SELECT user_id FROM balances")
        for row in rows:
            if row["user_id"] not in server_user_ids:
                self.db.execute("DELETE FROM balances WHERE user_id = ?", (row["user_id"],))
        await ctx.send("The leaderboard was cleaned up.")

    @commands.command()
    async def reset_money(self, ctx, member: discord.Member):
        if not self.has_account(member.id):
            await ctx.send(f"{member.mention} has no account.")
        else:
            self.set_balance(member.id, 0.0)
            await ctx.send(f"The balance of {member.mention} was reset.")

    @commands.command()
    async def reset_economy(self, ctx):
        self.db.execute("UPDATE balances SET amount = 0.0")
        await ctx.send("The accounts of all users were reset to zero.")

    @commands.command()
    async def transactions(self, ctx, member: discord.Member = None, count: int = 10):
        """Show the latest transactions of the account (yours, or a member's if you are an admin)."""
        if member is None:
            member = ctx.author
        elif not ctx.author.guild_permissions.manage_guild:
            await ctx.send("You can only view your own transactions.")
            return
        count = max(1, min(count, 50))
        rows = self.db.fetchall(
            "SELECT user_id, amount, kind, detail, created_at FROM transactions "
            "WHERE guild_id = ? AND user_id = ? ORDER BY id DESC LIMIT ?",
            (ctx.guild.id, member.id, count),
        )
        if not rows:
            await ctx.send(f"No transaction recorded for {member.mention}.")
            return
        embed = discord.Embed(
            title=f"Transactions of {member.display_name}",
            color=discord.Color.gold(),
        )
        kind_labels = {
            "transfer": "Transfer",
            "admin_add": "Admin credit",
            "admin_remove": "Admin debit",
            "work": "Work",
            "income": "Income",
            "game": "Game",
            "quest": "Quest",
        }
        for row in rows:
            sign = "+" if row["amount"] >= 0 else "-"
            label = kind_labels.get(row["kind"], row["kind"])
            value = f"{sign}{abs(row['amount']):.2f} — {label}"
            if row["detail"]:
                value += f" ({row['detail']})"
            embed.add_field(
                name=row["created_at"][:16],
                value=value,
                inline=False,
            )
        await ctx.send(embed=embed)


def setup(bot, db):
    bot.add_cog(cmdeco(bot, db))

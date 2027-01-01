"""Casino: boxes, slot machines, lotto and dice, fully configurable.

No game is hard-coded. A game is a row of `casino_games` with its prizes,
created from the web dashboard or with ,addgame. The rules and the randomness
live in casino_engine; this cog only does the Discord display, the role
assignment and the debit/credit of the balance.
"""

import asyncio
import discord
from discord.ext import commands
from discord import Embed

from casino_engine import (
    ACCESS_KINDS, CasinoEngine, CasinoError, Reward, describe_access,
    format_duration, normalize_access, normalize_slug,
)
from embed_utils import NAME_LIMIT, add_list
from settings_fields import Field, FieldError, apply_field, describe_fields

# Settings of a game, changed one by one from Discord. Same fields and same
# limits as the dashboard form.
GAME_FIELDS = {
    "name": Field("text", "Displayed name"),
    "price": Field("float", "Price of the game", minimum=0),
    "category": Field("text", "Category (box, machine, lotto…)"),
    "description": Field("text", "Description"),
    "cooldown": Field("int", "Delay between two plays, in seconds", minimum=0),
    "enabled": Field("bool", "Game can be played"),
}
GAME_FIELD_COLUMNS = {
    "name": "display_name", "price": "price", "category": "category",
    "description": "description", "cooldown": "cooldown_seconds", "enabled": "enabled",
}

LOT_FIELDS = {
    "value": Field("text", "What the prize gives"),
    "weight": Field("float", "Draw weight: the higher it is, the more often the prize comes out", minimum=0),
    "label": Field("text", "Displayed label"),
    "sum": Field("int", "Matching sum of dice (lotto-like games)"),
}
LOT_FIELD_COLUMNS = {
    "value": "reward_value", "weight": "weight", "label": "label", "sum": "outcome",
}

# Effects: exactly the settings of the Casino page of the dashboard.
STYLE_FIELDS = {
    "animations": Field("bool", "Spin the symbols before the result"),
    "frames": Field("int", "Number of frames of the spin", minimum=0, maximum=12),
    "delay": Field("int", "Delay between two frames, in milliseconds",
                   minimum=100, maximum=3000),
    "symbols": Field("text", "Symbols of the spin, separated by commas"),
    "width": Field("int", "Symbols shown per row", minimum=1, maximum=6),
    "suspense": Field("text", "Text shown during the spin"),
    "winemoji": Field("text", "Win emoji"),
    "loseemoji": Field("text", "Loss emoji"),
    "wincolor": Field("color", "Win colour"),
    "losecolor": Field("color", "Loss colour"),
    "jackpot": Field("float", "Win from which a jackpot is announced (0 = never)",
                     minimum=0),
    "jackpottext": Field("text", "Jackpot text"),
    "currency": Field("text", "Currency symbol"),
}
STYLE_FIELD_COLUMNS = {
    "animations": "animations_enabled", "frames": "frame_count", "delay": "frame_delay_ms",
    "symbols": "reel_symbols", "width": "reel_width", "suspense": "suspense_text",
    "winemoji": "win_emoji", "loseemoji": "lose_emoji", "wincolor": "win_color",
    "losecolor": "lose_color", "jackpot": "jackpot_threshold",
    "jackpottext": "jackpot_text", "currency": "currency_symbol",
}

DEFAULT_GAME_PANEL_CONFIG = {
    "openlot_enabled": True,
    "quests_enabled": True,
    "announce_win_public": True,
    "log_channel_id": None,
}

# Words accepted in the Discord commands. The French ones keep working.
REWARD_ALIASES = {
    "argent": "money", "money": "money",
    "grade": "role", "role": "role", "rôle": "role",
    "ticket": "ticket",
    "objet": "item", "item": "item",
    "rien": "nothing", "nothing": "nothing",
}

KIND_ALIASES = {
    "box": "weighted", "machine": "weighted", "pondere": "weighted",
    "pondéré": "weighted", "weighted": "weighted",
    "loto": "dice_sum", "lotto": "dice_sum", "des": "dice_sum", "dés": "dice_sum", "dice_sum": "dice_sum",
    "de": "dice_guess", "dé": "dice_guess", "pari": "dice_guess", "die": "dice_guess", "dice_guess": "dice_guess",
}


def parse_access_args(tokens) -> list:
    """Turn `ticket role:123 price` into usable conditions."""
    options = []
    for token in tokens or []:
        token = token.strip().lower().strip(",")
        if not token:
            continue
        if token.startswith("role:") or token.startswith("grade:"):
            options.append({"kind": "role", "value": token.split(":", 1)[1]})
        elif token in ACCESS_KINDS:
            options.append({"kind": token, "value": ""})
    return normalize_access(options)


class GamePanelView(discord.ui.View):
    def __init__(self, cog, guild_id: int, author_id: int):
        super().__init__(timeout=300)
        self.cog = cog
        self.guild_id = guild_id
        self.author_id = author_id

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id != self.author_id:
            await interaction.response.send_message(
                "Only the author of the command can change this panel.", ephemeral=True
            )
            return False
        return True

    async def refresh(self, interaction: discord.Interaction):
        cfg = self.cog.get_game_panel_config(interaction.guild.id)
        embed = self.cog.build_game_panel_embed(interaction.guild, cfg)
        await interaction.response.edit_message(embed=embed, view=self)

    @discord.ui.button(label="Toggle openlot", style=discord.ButtonStyle.primary, row=0)
    async def toggle_openlot(self, interaction: discord.Interaction, button: discord.ui.Button):
        cfg = self.cog.get_game_panel_config(self.guild_id)
        self.cog.update_game_panel_config(self.guild_id, openlot_enabled=not cfg["openlot_enabled"])
        await self.refresh(interaction)

    @discord.ui.button(label="Toggle quests", style=discord.ButtonStyle.primary, row=0)
    async def toggle_quests(self, interaction: discord.Interaction, button: discord.ui.Button):
        cfg = self.cog.get_game_panel_config(self.guild_id)
        self.cog.update_game_panel_config(self.guild_id, quests_enabled=not cfg["quests_enabled"])
        await self.refresh(interaction)

    @discord.ui.button(label="Toggle win announcements", style=discord.ButtonStyle.primary, row=0)
    async def toggle_public_announce(self, interaction: discord.Interaction, button: discord.ui.Button):
        cfg = self.cog.get_game_panel_config(self.guild_id)
        self.cog.update_game_panel_config(
            self.guild_id, announce_win_public=not cfg["announce_win_public"]
        )
        await self.refresh(interaction)

    @discord.ui.button(label="Toggle animations", style=discord.ButtonStyle.secondary, row=1)
    async def toggle_animations(self, interaction: discord.Interaction, button: discord.ui.Button):
        style = self.cog.engine.get_style(self.guild_id)
        self.cog.engine.update_style(
            self.guild_id, animations_enabled=0 if style["animations_enabled"] else 1
        )
        await self.refresh(interaction)

    @discord.ui.button(label="Log channel = here", style=discord.ButtonStyle.secondary, row=1)
    async def set_log_here(self, interaction: discord.Interaction, button: discord.ui.Button):
        self.cog.update_game_panel_config(self.guild_id, log_channel_id=interaction.channel_id)
        await self.refresh(interaction)

    @discord.ui.button(label="Reset", style=discord.ButtonStyle.danger, row=1)
    async def reset_defaults(self, interaction: discord.Interaction, button: discord.ui.Button):
        self.cog.reset_game_panel_config(self.guild_id)
        await self.refresh(interaction)

    @discord.ui.button(label="Close", style=discord.ButtonStyle.danger, row=2)
    async def close_panel(self, interaction: discord.Interaction, button: discord.ui.Button):
        for child in self.children:
            child.disabled = True
        cfg = self.cog.get_game_panel_config(interaction.guild.id)
        embed = self.cog.build_game_panel_embed(interaction.guild, cfg)
        embed.set_footer(text="Panel closed")
        await interaction.response.edit_message(embed=embed, view=self)


class cmdjeu(commands.Cog):
    def __init__(self, bot, db):
        self.bot = bot
        self.db = db
        self.engine = CasinoEngine(db)
        self._locks = {}

    def _user_lock(self, user_id: int) -> asyncio.Lock:
        """One play at a time per player: avoids the double debit when spamming."""
        lock = self._locks.get(user_id)
        if lock is None:
            lock = self._locks[user_id] = asyncio.Lock()
        return lock

    # --- balances (table shared with economie.py/income.py/work.py) ---

    def get_balance(self, user_id: int) -> float:
        row = self.db.fetchone("SELECT amount FROM balances WHERE user_id = ?", (user_id,))
        return row["amount"] if row else 0.0

    def add_balance(self, user_id: int, delta: float):
        self.db.execute(
            "INSERT INTO balances (user_id, amount) VALUES (?, ?) "
            "ON CONFLICT(user_id) DO UPDATE SET amount = amount + excluded.amount",
            (user_id, delta),
        )

    # --- games panel config per server ---

    def get_game_panel_config(self, guild_id: int) -> dict:
        self.db.execute(
            "INSERT OR IGNORE INTO game_panel_config "
            "(guild_id, openlot_enabled, quests_enabled, announce_win_public, log_channel_id) "
            "VALUES (?, ?, ?, ?, ?)",
            (
                guild_id,
                int(DEFAULT_GAME_PANEL_CONFIG["openlot_enabled"]),
                int(DEFAULT_GAME_PANEL_CONFIG["quests_enabled"]),
                int(DEFAULT_GAME_PANEL_CONFIG["announce_win_public"]),
                DEFAULT_GAME_PANEL_CONFIG["log_channel_id"],
            ),
        )
        row = self.db.fetchone(
            "SELECT openlot_enabled, quests_enabled, announce_win_public, log_channel_id "
            "FROM game_panel_config WHERE guild_id = ?",
            (guild_id,),
        )
        return {
            "openlot_enabled": bool(row["openlot_enabled"]),
            "quests_enabled": bool(row["quests_enabled"]),
            "announce_win_public": bool(row["announce_win_public"]),
            "log_channel_id": row["log_channel_id"],
        }

    def update_game_panel_config(self, guild_id: int, **fields):
        self.get_game_panel_config(guild_id)
        assignments = []
        values = []
        for key, value in fields.items():
            assignments.append(f"{key} = ?")
            values.append(int(value) if isinstance(value, bool) else value)
        values.append(guild_id)
        self.db.execute(
            f"UPDATE game_panel_config SET {', '.join(assignments)} WHERE guild_id = ?", values
        )

    def reset_game_panel_config(self, guild_id: int):
        self.db.execute(
            "INSERT INTO game_panel_config (guild_id, openlot_enabled, quests_enabled, "
            "announce_win_public, log_channel_id) VALUES (?, ?, ?, ?, ?) "
            "ON CONFLICT(guild_id) DO UPDATE SET openlot_enabled=excluded.openlot_enabled, "
            "quests_enabled=excluded.quests_enabled, "
            "announce_win_public=excluded.announce_win_public, "
            "log_channel_id=excluded.log_channel_id",
            (
                guild_id,
                int(DEFAULT_GAME_PANEL_CONFIG["openlot_enabled"]),
                int(DEFAULT_GAME_PANEL_CONFIG["quests_enabled"]),
                int(DEFAULT_GAME_PANEL_CONFIG["announce_win_public"]),
                DEFAULT_GAME_PANEL_CONFIG["log_channel_id"],
            ),
        )

    def build_game_panel_embed(self, guild: discord.Guild, cfg: dict):
        channel_id = cfg.get("log_channel_id")
        log_channel = guild.get_channel(channel_id) if channel_id else None
        style = self.engine.get_style(guild.id)

        embed = discord.Embed(
            title="Casino panel",
            description="Games, prizes and effects are configured in the web dashboard.",
            color=discord.Color.purple(),
        )
        embed.add_field(name="Prize opening",
                        value="Enabled" if cfg["openlot_enabled"] else "Disabled", inline=True)
        embed.add_field(name="Quest system",
                        value="Enabled" if cfg["quests_enabled"] else "Disabled", inline=True)
        embed.add_field(name="Public win announcements",
                        value="Yes" if cfg["announce_win_public"] else "No", inline=True)
        embed.add_field(name="Animations",
                        value="Enabled" if style["animations_enabled"] else "Disabled",
                        inline=True)
        embed.add_field(name="Configured games",
                        value=str(len(self.engine.list_games(guild.id, include_disabled=True))),
                        inline=True)
        embed.add_field(name="Log channel",
                        value=f"#{log_channel.name}" if log_channel else "Not set", inline=False)
        embed.set_footer(text=f"Server: {guild.name}")
        return embed

    async def send_game_log(self, guild: discord.Guild, message: str):
        cfg = self.get_game_panel_config(guild.id)
        channel_id = cfg.get("log_channel_id")
        if not channel_id:
            return
        channel = guild.get_channel(channel_id)
        if channel:
            await channel.send(message)

    # --- running a play ---

    async def _ask(self, ctx, timeout: float = 60.0):
        def check(m):
            return m.author == ctx.author and m.channel == ctx.channel
        try:
            return await self.bot.wait_for('message', check=check, timeout=timeout)
        except asyncio.TimeoutError:
            await ctx.send("⏱️ Timed out. The command was cancelled.")
            return None

    def describe_game_access(self, guild, game: dict) -> str:
        """Access conditions of a game, with the role names of the server."""
        style = self.engine.get_style(guild.id)
        role_names = {}
        for option in game.get("access") or []:
            if option["kind"] == "role" and option["value"].isdigit():
                role = guild.get_role(int(option["value"]))
                if role is not None:
                    role_names[int(option["value"])] = role.name
        return describe_access(game, role_names, style["currency_symbol"])

    def money(self, style: dict, amount: float) -> str:
        return f"{amount:,.0f}".replace(",", " ") + style["currency_symbol"]

    async def _grant(self, ctx, reward, style: dict) -> str:
        """Apply a reward and return its readable description."""
        if reward.kind == "money":
            amount = reward.money
            self.add_balance(ctx.author.id, amount)
            self.db.log_transaction(
                ctx.guild.id, ctx.author.id, amount, "casino",
                "win" if amount >= 0 else "loss",
            )
            return self.money(style, amount)
        if reward.kind == "role":
            try:
                role = ctx.guild.get_role(int(reward.value))
            except (TypeError, ValueError):
                role = None
            if role is None:
                return "a role that cannot be found ⚠️"
            try:
                await ctx.author.add_roles(role)
            except discord.Forbidden:
                return f"the **{role.name}** role (missing permissions ⚠️)"
            except discord.HTTPException:
                return f"the **{role.name}** role (refused by Discord ⚠️)"
            return f"the **{role.name}** role"
        if reward.kind == "ticket":
            self.engine.add_item(ctx.guild.id, ctx.author.id, reward.value, "ticket")
            return f"un ticket **{reward.value}**"
        if reward.kind == "item":
            self.engine.add_item(ctx.guild.id, ctx.author.id, reward.value, "item")
            return f"**{reward.value}**"
        return "nothing at all"

    async def _animate(self, ctx, game: dict, style: dict):
        """Spin the symbols in a single message, then return it.

        One message is edited instead of sending several: this gives the effect of
        spinning reels without flooding the channel.
        """
        if not style["animations_enabled"] or not style["frame_count"]:
            return None
        frames = self.engine.animation_frames(style)
        if not frames:
            return None
        delay = max(0, int(style["frame_delay_ms"])) / 1000
        embed = Embed(
            title=game["display_name"],
            description=f"{style['suspense_text']}\n\n**{frames[0]}**",
            color=discord.Color.blurple(),
        )
        message = await ctx.send(embed=embed)
        for frame in frames[1:]:
            await asyncio.sleep(delay)
            embed.description = f"{style['suspense_text']}\n\n**{frame}**"
            try:
                await message.edit(embed=embed)
            except discord.HTTPException:
                break
        if delay:
            await asyncio.sleep(delay)
        return message

    async def play_game(self, ctx, game: dict, guess=None):
        """Full cycle: cooldown, bet, draw, effects, quests."""
        panel = self.get_game_panel_config(ctx.guild.id)
        if not panel["openlot_enabled"]:
            await ctx.send("Games are disabled on this server.")
            return
        if not game["enabled"]:
            await ctx.send(f"**{game['display_name']}** is disabled.")
            return

        style = self.engine.get_style(ctx.guild.id)
        user_id = ctx.author.id

        async with self._user_lock(user_id):
            remaining = self.engine.cooldown_remaining(ctx.guild.id, user_id, game)
            if remaining > 0:
                await ctx.send(
                    f"⏳ **{game['display_name']}** will be available again in "
                    f"**{format_duration(remaining)}**."
                )
                return

            price = float(game["price"] or 0)
            role_ids = [role.id for role in getattr(ctx.author, "roles", [])]
            has_ticket = self.engine.has_ticket(ctx.guild.id, user_id, game["slug"])
            chosen = self.engine.resolve_access(
                game, has_ticket=has_ticket, role_ids=role_ids,
                balance=self.get_balance(user_id),
            )
            if chosen is None:
                await ctx.send(
                    f"🔒 You do not have access to **{game['display_name']}**.\n"
                    f"Conditions : {self.describe_game_access(ctx.guild, game)}"
                )
                return

            # Only what the chosen condition asks for is used up: a role gives access
            # without burning a ticket nor debiting the balance.
            paid_with_ticket = False
            if chosen["kind"] == "ticket":
                paid_with_ticket = self.engine.take_ticket(
                    ctx.guild.id, user_id, game["slug"]
                )
                price = 0.0
            elif chosen["kind"] == "price" and price > 0:
                self.add_balance(user_id, -price)
                self.db.log_transaction(
                    ctx.guild.id, user_id, -price, "casino", f"bet {game['slug']}"
                )
            else:
                price = 0.0

            try:
                outcome = self.engine.draw(game, guess=guess)
            except CasinoError as exc:
                # The play did not take place: the bet is given back.
                if price > 0:
                    self.add_balance(user_id, price)
                    self.db.log_transaction(
                        ctx.guild.id, user_id, price, "casino", f"refund {game['slug']}"
                    )
                if paid_with_ticket:
                    self.engine.add_item(ctx.guild.id, user_id, game["slug"], "ticket")
                await ctx.send(f"❌ {exc}")
                return

            message = await self._animate(ctx, game, style)
            granted = await self._grant(ctx, outcome.reward, style)
            payout = outcome.reward.money if outcome.reward.kind == "money" else 0.0
            self.engine.record_play(
                ctx.guild.id, user_id, game, price, payout, outcome.reward.describe()
            )

            won = payout > 0 or outcome.reward.kind in ("role", "ticket", "item")
            color = discord.Color.from_str(style["win_color"] if won else style["lose_color"])
            emoji = style["win_emoji"] if won else style["lose_emoji"]
            title = game["display_name"]
            if self.engine.is_jackpot(style, payout):
                title = f"{style['jackpot_text']} — {title}"
                color = discord.Color.gold()

            embed = Embed(title=title, color=color)
            embed.description = f"{emoji} You get **{granted}**"
            if outcome.detail:
                embed.add_field(name="Draw", value=outcome.detail, inline=True)
            if paid_with_ticket:
                embed.add_field(name="Bet", value="Ticket 🎟️", inline=True)
            elif price:
                embed.add_field(name="Bet", value=self.money(style, price), inline=True)
            embed.add_field(name="Balance", value=self.money(style, self.get_balance(user_id)),
                            inline=True)
            plays = self.engine.play_count(ctx.guild.id, user_id, slug=game["slug"])
            embed.set_footer(text=f"{plays} play(s) on this game")

            if message is not None:
                await message.edit(embed=embed)
            else:
                await ctx.send(embed=embed)

            if panel["quests_enabled"]:
                await self._settle_quests(ctx, style)

            if not panel["announce_win_public"]:
                try:
                    await ctx.message.delete()
                except (discord.Forbidden, discord.HTTPException, AttributeError):
                    pass

            await self.send_game_log(
                ctx.guild,
                f"[CASINO] {ctx.author.mention} — {game['display_name']} → "
                f"{outcome.reward.describe()}",
            )

    async def _settle_quests(self, ctx, style: dict):
        """Pay the quests that are due. The progress is counted per player."""
        role_ids = [role.id for role in getattr(ctx.author, "roles", [])]
        for quest, times, progress in self.engine.claimable_quests(
            ctx.guild.id, ctx.author.id, role_ids
        ):
            for _ in range(times):
                # One by one, before paying: if a message fails below, the next game
                # pays what is left and never the same reward twice.
                self.engine.mark_claimed(quest["id"], ctx.author.id, 1)
                granted = await self._grant(
                    ctx, Reward(quest["reward_kind"], quest["reward_value"]), style
                )
                await ctx.send(
                    f"🏆 Quest **{quest['name']}** completed ({progress}/{quest['goal']}): "
                    f"you receive {granted}!"
                )

    # --- player commands ---

    @commands.command()
    async def gamepanel(self, ctx):
        cfg = self.get_game_panel_config(ctx.guild.id)
        embed = self.build_game_panel_embed(ctx.guild, cfg)
        await ctx.send(embed=embed, view=GamePanelView(self, ctx.guild.id, ctx.author.id))

    @commands.command(name="games", aliases=["casino"])
    async def games(self, ctx):
        """Catalogue of the games you can play. The shop is in ,shop."""
        games = self.engine.list_games(ctx.guild.id)
        if not games:
            await ctx.send(
                "No game is configured. Add some with `,addgame` or from the dashboard."
            )
            return

        by_category = {}
        for game in games:
            by_category.setdefault(game["category"] or "Games", []).append(game)

        embed = Embed(title="🎰 Casino", color=discord.Color.blurple())
        for category, entries in by_category.items():
            lines = []
            for game in entries:
                access = self.describe_game_access(ctx.guild, game)
                line = f"`,{game['slug']}` — **{game['display_name']}** · {access}"
                if game["cooldown_seconds"]:
                    line += f" · 1× / {format_duration(game['cooldown_seconds'])}"
                lines.append(line)
            add_list(embed, str(category).capitalize(), lines)
        embed.set_footer(
            text="Play with ,<game name> · details with ,game <name> · purchases with ,shop"
        )
        await ctx.send(embed=embed)

    @commands.command(name="game")
    async def game_details(self, ctx, *, name: str):
        """Sheet of a game: prizes, real odds and cooldown."""
        game = self.engine.get_game(ctx.guild.id, normalize_slug(name))
        if game is None:
            await ctx.send("❌ This game does not exist.")
            return
        lots = self.engine.list_lots(game["id"])
        embed = Embed(
            title=game["display_name"],
            description=game["description"] or None,
            color=discord.Color.blurple(),
        )
        embed.add_field(name="Access", value=self.describe_game_access(ctx.guild, game),
                        inline=False)
        if "ticket" in self.engine.access_kinds(game):
            owned = self.engine.inventory(ctx.guild.id, ctx.author.id).get(
                ("ticket", game["slug"]), 0
            )
            embed.add_field(name="Your tickets", value=str(owned), inline=True)
        if game["cooldown_seconds"]:
            embed.add_field(name="Available",
                            value=f"1× / {format_duration(game['cooldown_seconds'])}", inline=True)

        total_weight = sum(lot["weight"] for lot in lots) or 1
        lines = []
        for lot in lots:
            label = Reward(lot["reward_kind"], lot["reward_value"], lot["label"]).describe()
            if game["kind"] == "dice_sum":
                lines.append(f"`{lot['outcome']}` → {label}")
            else:
                lines.append(f"{label} — {lot['weight'] / total_weight * 100:.1f} %")
        if lines:
            add_list(embed, "Prizes", lines[:20])

        remaining = self.engine.cooldown_remaining(ctx.guild.id, ctx.author.id, game)
        if remaining:
            embed.set_footer(text=f"Available in {format_duration(remaining)}")
        await ctx.send(embed=embed)

    @commands.command()
    async def openlot(self, ctx, *, name: str = None):
        """Play a game. Without an argument, asks which one."""
        if name is None:
            games = self.engine.list_games(ctx.guild.id)
            if not games:
                await ctx.send("No game is configured. See `,games`.")
                return
            await ctx.send(("Which game? " + ", ".join(g["slug"] for g in games))[:2000])
            answer = await self._ask(ctx, timeout=30.0)
            if answer is None:
                return
            name = answer.content

        game = self.engine.get_game(ctx.guild.id, normalize_slug(name))
        if game is None:
            await ctx.send("❌ This game does not exist.")
            return
        await self.play_game(ctx, game)

    @commands.command()
    async def inventory(self, ctx, member: discord.Member = None):
        """Tickets, items and number of plays per game."""
        member = member or ctx.author
        style = self.engine.get_style(ctx.guild.id)
        items = self.engine.inventory(ctx.guild.id, member.id)
        counts = self.engine.play_counts_by_game(ctx.guild.id, member.id)

        embed = Embed(title=f"🎒 Inventory of {member.display_name}",
                      color=discord.Color.blurple())
        tickets = [f"🎟️ **{name}** × {n}" for (kind, name), n in items.items() if kind == "ticket"]
        objects = [f"📦 **{name}** × {n}" for (kind, name), n in items.items() if kind != "ticket"]
        add_list(embed, "Tickets", tickets or ["None"])
        if objects:
            add_list(embed, "Items", objects)
        if counts:
            top = "\n".join(f"**{slug}** × {n}" for slug, n in list(counts.items())[:10])
            embed.add_field(name="Plays", value=top, inline=False)
            embed.set_footer(text=f"{sum(counts.values())} play(s) in total")
        embed.add_field(name="Balance", value=self.money(style, self.get_balance(member.id)),
                        inline=False)
        await ctx.send(embed=embed)

    @commands.command()
    async def quests(self, ctx):
        """Progress of the player on the quests, counted individually."""
        quests = self.engine.list_quests(ctx.guild.id)
        if not quests:
            await ctx.send("No quest is configured.")
            return
        role_ids = [role.id for role in getattr(ctx.author, "roles", [])]
        embed = Embed(title="📜 Quests", color=discord.Color.green())
        for quest in quests:
            progress = self.engine.quest_progress(ctx.guild.id, ctx.author.id, quest, role_ids)
            done = min(progress, quest["goal"])
            filled = int(10 * done / quest["goal"]) if quest["goal"] else 10
            bar = "▰" * filled + "▱" * (10 - filled)
            reward = Reward(quest["reward_kind"], quest["reward_value"]).describe()
            embed.add_field(
                name=f"{quest['name']} ({done}/{quest['goal']})",
                value=f"{bar}\n{quest['description'] or ''}\nReward: {reward}".strip(),
                inline=False,
            )
        await ctx.send(embed=embed)

    # --- administration commands ---

    @commands.command()
    async def addgame(self, ctx, slug: str = None, price: float = None,
                      category: str = "box", kind: str = "box", *, access: str = None):
        """,addgame <name> <price> [category] [type] [conditions]"""
        if slug is None:
            await ctx.send(
                "Usage: `,addgame <name> <price> [category] [type] [conditions]`\n"
                "Types: `box` (weighted draw), `lotto` (sum of dice), `die` (bet on one die).\n"
                "Conditions: `price`, `ticket`, `role:<id>`, `free`, separated by "
                "spaces; the player only needs one.\n"
                "Examples: `,addgame \"Wood Machine\" 250 machine box` · "
                "`,addgame Lotto 5000 lotto lotto ticket role:123 price`"
            )
            return
        try:
            game_id = self.engine.create_game(
                ctx.guild.id, slug,
                display_name=slug,
                kind=KIND_ALIASES.get(kind.lower(), "weighted"),
                category=category.lower(),
                price=price or 0,
                access=parse_access_args(access.split()) if access else None,
            )
        except CasinoError as exc:
            await ctx.send(f"❌ {exc}")
            return
        row = self.db.fetchone("SELECT slug FROM casino_games WHERE id = ?", (game_id,))
        await ctx.send(
            f"✅ Game **{row['slug']}** created. Add its prizes with "
            f"`,addlot {row['slug']} money 450 3` (type, value, weight)."
        )

    @commands.command()
    async def addlot(self, ctx, slug: str, reward_kind: str, value: str,
                     weight: float = 1.0, outcome: int = None):
        """,addlot <game> <money|role|ticket|item> <value> [weight] [sum]"""
        game = self.engine.get_game(ctx.guild.id, normalize_slug(slug))
        if game is None:
            await ctx.send("❌ This game does not exist.")
            return
        kind = REWARD_ALIASES.get(reward_kind.lower())
        if kind is None:
            await ctx.send("❌ Prize types: money, role, ticket, item, nothing.")
            return
        try:
            self.engine.add_lot(game["id"], kind, value, weight=weight, outcome=outcome)
        except CasinoError as exc:
            await ctx.send(f"❌ {exc}")
            return
        total = len(self.engine.list_lots(game["id"]))
        await ctx.send(f"✅ Prize added to **{game['display_name']}** ({total} prize(s)).")

    @commands.command()
    async def gameaccess(self, ctx, slug: str, *, conditions: str = None):
        """,gameaccess <game> <price|ticket|role:ID|free…>: the player only needs one condition."""
        game = self.engine.get_game(ctx.guild.id, normalize_slug(slug))
        if game is None:
            await ctx.send("❌ This game does not exist.")
            return
        if not conditions:
            await ctx.send(
                f"**{game['display_name']}** — current access: "
                f"{self.describe_game_access(ctx.guild, game)}\n"
                f"To change it: `,gameaccess {game['slug']} ticket role:123 price`\n"
                f"Conditions: `free`, `price`, `ticket`, `role:<id>`. "
                f"The player only needs to meet one of them."
            )
            return

        parsed = parse_access_args(conditions.split())
        if not parsed:
            await ctx.send(
                "❌ No valid condition. Use `free`, `price`, `ticket` "
                "or `role:<role id>`."
            )
            return
        self.engine.update_game(game["id"], access=parsed)
        refreshed = self.engine.get_game(ctx.guild.id, game["slug"])
        await ctx.send(
            f"✅ **{game['display_name']}** — access: "
            f"{self.describe_game_access(ctx.guild, refreshed)}"
        )

    @commands.command()
    async def gameedit(self, ctx, slug: str = None, field: str = None, *, value: str = None):
        """,gameedit <game> <field> <value>: without a field, lists the settings."""
        if slug is None:
            await ctx.send("Usage: `,gameedit <game> <field> <value>`")
            return
        game = self.engine.get_game(ctx.guild.id, normalize_slug(slug))
        if game is None:
            await ctx.send("❌ This game does not exist.")
            return
        if field is None:
            current = {key: game[column] for key, column in GAME_FIELD_COLUMNS.items()}
            await ctx.send(embed=Embed(
                title=f"Settings — {game['display_name']}",
                description=describe_fields(GAME_FIELDS, current),
                color=discord.Color.blurple(),
            ))
            return
        try:
            key, parsed = apply_field(GAME_FIELDS, field, value)
        except FieldError as exc:
            await ctx.send(f"❌ {exc}")
            return
        self.engine.update_game(game["id"], **{GAME_FIELD_COLUMNS[key]: parsed})
        await ctx.send(f"✅ **{game['display_name']}** — `{key}` = **{parsed}**")

    def _lot_exists(self, guild_id: int, lot_id: int) -> bool:
        """Does the prize belong to a game of this server (or to a shared game)?"""
        return self.db.fetchone(
            "SELECT 1 FROM casino_lots l JOIN casino_games g ON g.id = l.game_id "
            "WHERE l.id = ? AND g.guild_id IN (?, 0)",
            (lot_id, guild_id),
        ) is not None

    @commands.command()
    async def lotedit(self, ctx, lot_id: int = None, field: str = None, *, value: str = None):
        """,lotedit <prize id> <field> <value>: ids are shown in ,gamelots."""
        if lot_id is None or field is None:
            await ctx.send(
                "Usage: `,lotedit <id> <field> <value>`\n" + describe_fields(LOT_FIELDS)
            )
            return
        if not self._lot_exists(ctx.guild.id, lot_id):
            await ctx.send("❌ This prize does not exist on this server.")
            return
        try:
            key, parsed = apply_field(LOT_FIELDS, field, value)
        except FieldError as exc:
            await ctx.send(f"❌ {exc}")
            return
        try:
            self.engine.update_lot(lot_id, **{LOT_FIELD_COLUMNS[key]: parsed})
        except CasinoError as exc:
            await ctx.send(f"❌ {exc}")
            return
        await ctx.send(f"✅ Prize `#{lot_id}` — `{key}` = **{parsed}**")

    @commands.command()
    async def casinostyle(self, ctx, field: str = None, *, value: str = None):
        """,casinostyle <field> <value>: effects and look of the casino."""
        style = self.engine.get_style(ctx.guild.id)
        if field is None:
            current = {key: style[column] for key, column in STYLE_FIELD_COLUMNS.items()}
            await ctx.send(embed=Embed(
                title="🎰 Casino effects",
                description=describe_fields(STYLE_FIELDS, current),
                color=discord.Color.blurple(),
            ))
            return
        try:
            key, parsed = apply_field(STYLE_FIELDS, field, value)
        except FieldError as exc:
            await ctx.send(f"❌ {exc}")
            return
        self.engine.update_style(ctx.guild.id, **{STYLE_FIELD_COLUMNS[key]: parsed})
        await ctx.send(f"✅ `{key}` = **{parsed}**")

    @commands.command()
    async def rmlot(self, ctx, lot_id: int):
        """Delete a prize by its id (shown in ,gamelots)."""
        if not self._lot_exists(ctx.guild.id, lot_id):
            await ctx.send("❌ This prize does not exist on this server.")
            return
        self.engine.delete_lot(lot_id)
        await ctx.send("✅ Prize deleted.")

    @commands.command()
    async def gamelots(self, ctx, *, slug: str):
        """Prizes of a game, with their id and real odds."""
        game = self.engine.get_game(ctx.guild.id, normalize_slug(slug))
        if game is None:
            await ctx.send("❌ This game does not exist.")
            return
        lots = self.engine.list_lots(game["id"])
        if not lots:
            await ctx.send("This game has no prize.")
            return
        total = sum(lot["weight"] for lot in lots) or 1
        lines = [
            f"`#{lot['id']}` {lot['reward_kind']} {lot['reward_value']} — "
            f"weight {lot['weight']:g} ({lot['weight'] / total * 100:.1f} %)"
            + (f" · sum {lot['outcome']}" if lot["outcome"] is not None else "")
            for lot in lots
        ]
        await ctx.send(embed=Embed(title=f"Prizes — {game['display_name']}",
                                   description="\n".join(lines[:25]),
                                   color=discord.Color.blurple()))

    @commands.command()
    async def deletegame(self, ctx, *, slug: str):
        game = self.engine.get_game(ctx.guild.id, normalize_slug(slug))
        if game is None:
            await ctx.send("❌ This game does not exist.")
            return
        self.engine.delete_game(game["id"])
        await ctx.send(f"✅ **{game['display_name']}** deleted.")

    @commands.command()
    async def addquest(self, ctx, name: str, goal: int, reward_kind: str, value: str,
                       target_kind: str = "any", target_value: str = ""):
        """,addquest <name> <goal> <money|role|ticket> <value> [any|game|category|role] [target]"""
        kind = REWARD_ALIASES.get(reward_kind.lower())
        if kind is None:
            await ctx.send("❌ Rewards: money, role, ticket, item.")
            return
        try:
            self.engine.create_quest(
                ctx.guild.id, name, goal, kind, value,
                target_kind=target_kind.lower(), target_value=target_value,
            )
        except CasinoError as exc:
            await ctx.send(f"❌ {exc}")
            return
        await ctx.send(f"✅ Quest **{name[:NAME_LIMIT]}** saved.")

    @commands.command()
    async def questdel(self, ctx, *, name: str):
        for quest in self.engine.list_quests(ctx.guild.id, include_disabled=True):
            if quest["name"].lower() == name[:NAME_LIMIT].lower():
                self.engine.delete_quest(quest["id"])
                await ctx.send(f"✅ Quest **{quest['name']}** deleted.")
                return
        await ctx.send("❌ This quest does not exist.")

    @commands.command()
    async def questconfig(self, ctx):
        """Reminds where the quests are configured."""
        quests = self.engine.list_quests(ctx.guild.id, include_disabled=True)
        await ctx.send(
            f"{len(quests)} quest(s) configured. Add: `,addquest <name> <goal> "
            "<reward> <value> [target]`, delete: `,questdel <name>`. "
            "Full editing from the web dashboard."
        )

    @commands.command()
    async def clearinventory(self, ctx, user: discord.User = None):
        user = user or ctx.author
        removed = self.engine.clear_inventory(ctx.guild.id, user.id)
        if not removed:
            await ctx.send("The inventory of this user is already empty.")
            return
        await ctx.send(f"✅ Inventory of **{user.name}** emptied ({removed} item(s)).")

    @commands.command()
    async def casinostats(self, ctx, *, slug: str = None):
        """What the casino really earns, compared with the theory."""
        style = self.engine.get_style(ctx.guild.id)
        if slug:
            game = self.engine.get_game(ctx.guild.id, normalize_slug(slug))
            if game is None:
                await ctx.send("❌ This game does not exist.")
                return
            games = [game]
        else:
            games = self.engine.list_games(ctx.guild.id, include_disabled=True)

        embed = Embed(title="📊 Casino health", color=discord.Color.gold())
        overall = self.engine.actual_stats(ctx.guild.id)
        embed.description = (
            f"**{overall['plays']}** play(s) · bet {self.money(style, overall['cost'])} · "
            f"paid out {self.money(style, overall['payout'])} · "
            f"**net {self.money(style, overall['net'])}**"
        )
        for game in games[:15]:
            stats = self.engine.actual_stats(ctx.guild.id, game["slug"])
            theoretical = self.engine.theoretical_rtp(game)
            parts = [f"average win {self.money(style, self.engine.expected_value(game))}"]
            if theoretical is not None:
                flag = " ⚠️" if theoretical > 1 else ""
                parts.append(f"theoretical RTP {theoretical * 100:.0f}%{flag}")
            if stats["rtp"] is not None:
                parts.append(f"actual {stats['rtp'] * 100:.0f}% over {stats['plays']}")
            embed.add_field(name=game["display_name"], value=" · ".join(parts), inline=False)
        embed.set_footer(text="A theoretical RTP above 100% means that the game creates money.")
        await ctx.send(embed=embed)

    # --- direct call ,<slug> ---

    @commands.Cog.listener()
    async def on_message(self, message: discord.Message):
        """Allows `,free-box` without declaring one command per game.

        Games are data, so their names cannot be registered commands: messages
        that match no known command but do match the slug of a game are
        caught here.
        """
        if message.author.bot or not message.guild:
            return
        prefix = getattr(self.bot, "command_prefix", ",")
        if not isinstance(prefix, str) or not message.content.startswith(prefix):
            return
        parts = message.content[len(prefix):].strip().split()
        if not parts:
            return
        if self.bot.get_command(parts[0]) is not None:
            return
        slug = normalize_slug(parts[0])
        if not slug:
            return
        game = self.engine.get_game(message.guild.id, slug)
        if game is None:
            return
        ctx = await self.bot.get_context(message)
        if ctx.author is None:
            return
        await self.play_game(ctx, game, guess=parts[1] if len(parts) > 1 else None)


def setup(bot, db):
    bot.add_cog(cmdjeu(bot, db))

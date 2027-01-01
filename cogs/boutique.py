"""Server shop.

Kept apart from the game catalogue on purpose: `,games` shows what you can
play, `,shop` shows what you can buy. They meet in the inventory: a ticket item
adds an entry that `,<game>` then uses up.

The rules live in shop_engine, without discord.py.

Commands:
  ,shop                        — items for sale
  ,buy <item> [quantity]       — buys
  ,shopadd <slug> <price> <ticket|role|item> <value> [name]
  ,shopdel <slug>
  ,shopstats
"""

import asyncio

import discord
from discord.ext import commands

from casino_engine import CasinoEngine, normalize_slug
from embed_utils import add_list
from settings_fields import Field, FieldError, apply_field, describe_fields
from shop_engine import ShopEngine, ShopError, describe_item, stock_label

# Same fields as the form of the Shop page.
ITEM_FIELDS = {
    "name": Field("text", "Displayed name"),
    "price": Field("float", "Price", minimum=0),
    "stock": Field("int", "Available stock (-1 = unlimited)", minimum=-1),
    "limit": Field("int", "Maximum purchases per player (0 = no limit)", minimum=0),
    "role": Field("id", "Role required to buy (empty = open to everyone)"),
    "category": Field("text", "Display category"),
    "description": Field("text", "Description"),
    "enabled": Field("bool", "Item for sale"),
}
ITEM_FIELD_COLUMNS = {
    "name": "display_name", "price": "price", "stock": "stock",
    "limit": "per_user_limit", "role": "required_role_id",
    "category": "category", "description": "description", "enabled": "enabled",
}

KIND_ALIASES = {
    "ticket": "ticket", "entree": "ticket", "entrée": "ticket", "jeu": "ticket",
    "role": "role", "rôle": "role", "grade": "role",
    "objet": "item", "item": "item",
}


class cmdboutique(commands.Cog):
    def __init__(self, bot, db):
        self.bot = bot
        self.db = db
        self.shop = ShopEngine(db)
        self.casino = CasinoEngine(db)
        self._locks = {}

    def get_balance(self, user_id: int) -> float:
        row = self.db.fetchone("SELECT amount FROM balances WHERE user_id = ?", (user_id,))
        return row["amount"] if row else 0.0

    def add_balance(self, user_id: int, delta: float):
        self.db.execute(
            "INSERT INTO balances (user_id, amount) VALUES (?, ?) "
            "ON CONFLICT(user_id) DO UPDATE SET amount = amount + excluded.amount",
            (user_id, delta),
        )

    def money(self, guild_id: int, amount: float) -> str:
        style = self.casino.get_style(guild_id)
        return f"{amount:,.0f}".replace(",", " ") + style["currency_symbol"]

    def role_names(self, guild, items) -> dict:
        names = {}
        for item in items:
            if item["kind"] == "role" and str(item["value"]).isdigit():
                role = guild.get_role(int(item["value"]))
                if role is not None:
                    names[int(item["value"])] = role.name
        return names

    # --- player commands ---

    @commands.command()
    async def shop(self, ctx):
        """Items for sale on the server."""
        items = self.shop.list_items(ctx.guild.id)
        if not items:
            await ctx.send(
                "The shop is empty. An admin can fill it with `,shopadd` "
                "or from the dashboard.\nTo see the games: `,games`."
            )
            return

        names = self.role_names(ctx.guild, items)
        by_category = {}
        for item in items:
            by_category.setdefault(item["category"] or "Articles", []).append(item)

        embed = discord.Embed(
            title="🛒 Shop",
            description=f"Your balance: **{self.money(ctx.guild.id, self.get_balance(ctx.author.id))}**",
            color=discord.Color.blurple(),
        )
        for category, entries in by_category.items():
            lines = []
            for item in entries:
                line = (f"`,buy {item['slug']}` — **{item['display_name']}** · "
                        f"{self.money(ctx.guild.id, item['price'])}")
                if item["stock"] != -1:
                    line += f" · stock {stock_label(item)}"
                if item["per_user_limit"]:
                    already = self.shop.bought_by(ctx.guild.id, ctx.author.id, item["slug"])
                    line += f" · {already}/{item['per_user_limit']}"
                lines.append(line + f"\n　{describe_item(item, role_names=names)}")
            add_list(embed, str(category).capitalize(), lines)
        embed.set_footer(text="Start a game with ,games then ,<game name>")
        await ctx.send(embed=embed)

    async def _purchase(self, ctx, slug: str, quantity: int):
        """Charge and deliver. Returns (item, total), or None if the purchase is refused."""
        item = self.shop.get_item(ctx.guild.id, slug)
        if item is None:
            await ctx.send(f"❌ No `{slug}` item in the shop. See `,shop`.")
            return None

        role = None
        role_ids = [r.id for r in getattr(ctx.author, "roles", [])]
        refusal = self.shop.check_purchase(
            item, ctx.guild.id, ctx.author.id, quantity,
            balance=self.get_balance(ctx.author.id), role_ids=role_ids,
        )
        if refusal is None and item["kind"] == "role":
            role = ctx.guild.get_role(int(item["value"]))
            if role is None:
                refusal = "The role sold by this item cannot be found."
        if refusal:
            await ctx.send(f"❌ {refusal}")
            return None

        # Paid before the delivery, so the money cannot be spent elsewhere while
        # Discord answers; given back if the role is refused.
        total = float(item["price"]) * quantity
        self.add_balance(ctx.author.id, -total)
        if role is not None:
            try:
                await ctx.author.add_roles(role, reason=f"Shop purchase: {item['slug']}")
            except Exception as exc:  # network errors too: the money must come back
                self.add_balance(ctx.author.id, total)
                await ctx.send(
                    "❌ The bot does not have permission to give this role."
                    if isinstance(exc, discord.Forbidden)
                    else "❌ Discord refused to give this role. You have not paid anything."
                )
                return None
        else:
            kind = "ticket" if item["kind"] == "ticket" else "item"
            for _ in range(quantity):
                self.casino.add_item(ctx.guild.id, ctx.author.id, item["value"], kind)

        self.shop.record_purchase(ctx.guild.id, ctx.author.id, item, quantity)
        self.db.log_transaction(
            ctx.guild.id, ctx.author.id, -total, "shop", f"purchase {item['slug']} x{quantity}"
        )
        return item, total

    @commands.command()
    async def buy(self, ctx, slug: str = None, quantity: int = 1):
        """,buy <item> [quantity]: pays and delivers right away."""
        if slug is None:
            await ctx.send("Usage: `,buy <item> [quantity]`, see `,shop`.")
            return
        # One purchase at a time per server: delivering a role waits for Discord,
        # and stock, limits and balance must not change hands meanwhile.
        async with self._locks.setdefault(ctx.guild.id, asyncio.Lock()):
            bought = await self._purchase(ctx, normalize_slug(slug), quantity)
        if bought is None:
            return
        item, total = bought

        names = self.role_names(ctx.guild, [item])
        embed = discord.Embed(
            title="🛒 Purchase completed",
            description=f"You receive {describe_item(item, role_names=names)}"
                        + (f" × {quantity}" if quantity > 1 else ""),
            color=discord.Color.green(),
        )
        embed.add_field(name="Paid", value=self.money(ctx.guild.id, total), inline=True)
        embed.add_field(name="Balance",
                        value=self.money(ctx.guild.id, self.get_balance(ctx.author.id)),
                        inline=True)
        if item["kind"] == "ticket":
            embed.set_footer(text=f"Use it with ,{item['value']}")
        await ctx.send(embed=embed)

    # --- administration commands ---

    @commands.command()
    async def shopadd(self, ctx, slug: str = None, price: float = None,
                      kind: str = None, value: str = None, *, display_name: str = None):
        """,shopadd <slug> <price> <ticket|role|item> <value> [displayed name]"""
        if slug is None or price is None or kind is None or value is None:
            await ctx.send(
                "Usage: `,shopadd <slug> <price> <ticket|role|item> <value> [name]`\n"
                "Examples:\n"
                "`,shopadd lotto-ticket 5000 ticket lotto Lotto ticket`\n"
                "`,shopadd vip 25000 role 123456789012345678 VIP`\n"
                "`,shopadd sticker 500 item \"Rare sticker\"`"
            )
            return
        resolved = KIND_ALIASES.get(kind.lower())
        if resolved is None:
            await ctx.send("❌ Types: `ticket`, `role`, `item`.")
            return
        if resolved == "ticket" and self.casino.get_game(ctx.guild.id, normalize_slug(value)) is None:
            await ctx.send(
                f"❌ No `{normalize_slug(value)}` game: a ticket must point to an existing game."
            )
            return
        try:
            self.shop.create_item(
                ctx.guild.id, slug, display_name or slug, resolved,
                normalize_slug(value) if resolved == "ticket" else value, price,
            )
        except ShopError as exc:
            await ctx.send(f"❌ {exc}")
            return
        await ctx.send(
            f"✅ **{display_name or slug}** for sale at "
            f"{self.money(ctx.guild.id, price)} — `,buy {normalize_slug(slug)}`"
        )

    @commands.command()
    async def shopedit(self, ctx, slug: str = None, field: str = None, *, value: str = None):
        """,shopedit <item> <field> <value>: without a field, lists the settings."""
        if slug is None:
            await ctx.send("Usage: `,shopedit <item> <field> <value>`")
            return
        item = self.shop.get_item(ctx.guild.id, normalize_slug(slug))
        if item is None:
            await ctx.send("❌ This item does not exist.")
            return
        if field is None:
            current = {key: item[column] for key, column in ITEM_FIELD_COLUMNS.items()}
            await ctx.send(embed=discord.Embed(
                title=f"Settings — {item['display_name']}",
                description=describe_fields(ITEM_FIELDS, current),
                color=discord.Color.blurple(),
            ))
            return
        try:
            key, parsed = apply_field(ITEM_FIELDS, field, value)
        except FieldError as exc:
            await ctx.send(f"❌ {exc}")
            return
        try:
            self.shop.update_item(item["id"], **{ITEM_FIELD_COLUMNS[key]: parsed})
        except ShopError as exc:
            await ctx.send(f"❌ {exc}")
            return
        await ctx.send(f"✅ **{item['display_name']}** — `{key}` = **{parsed}**")

    @commands.command()
    async def shopdel(self, ctx, *, slug: str):
        if self.shop.delete_item(ctx.guild.id, normalize_slug(slug)):
            await ctx.send("✅ Item removed from the shop.")
        else:
            await ctx.send("❌ This item does not exist.")

    @commands.command()
    async def shopstats(self, ctx):
        """What the shop has sold."""
        overall = self.shop.sales_stats(ctx.guild.id)
        embed = discord.Embed(
            title="🛒 Ventes",
            description=f"**{overall['orders']}** purchase(s) · {overall['units']} item(s) · "
                        f"{self.money(ctx.guild.id, overall['revenue'])} taken out of the economy",
            color=discord.Color.gold(),
        )
        for item in self.shop.list_items(ctx.guild.id, include_disabled=True)[:15]:
            stats = self.shop.sales_stats(ctx.guild.id, item["slug"])
            if not stats["units"]:
                continue
            embed.add_field(
                name=item["display_name"],
                value=f"{stats['units']} vendu(s) · "
                      f"{self.money(ctx.guild.id, stats['revenue'])}",
                inline=True,
            )
        await ctx.send(embed=embed)


def setup(bot, db):
    bot.add_cog(cmdboutique(bot, db))

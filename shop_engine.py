"""Shop: catalogue, purchase rules and sales log.

Without discord.py, like casino_engine: the rules can be tested on their own
and the dashboard uses them to validate an item before saving it.

An item sells one of the three things the casino already handles (a game entry
(ticket), a rank (role) or an item), so the shop plugs into the existing
inventory instead of adding a parallel stock.
"""

from embed_utils import NAME_LIMIT

ITEM_KINDS = ("ticket", "role", "item")

UNLIMITED_STOCK = -1


class ShopError(Exception):
    """Purchase refusal, the message is meant for the player."""


class ShopEngine:
    def __init__(self, db):
        self.db = db

    # ── Catalogue ────────────────────────────────────────────────────────────

    def list_items(self, guild_id: int, include_disabled: bool = False) -> list:
        sql = "SELECT * FROM shop_items WHERE guild_id = ?"
        if not include_disabled:
            sql += " AND enabled = 1"
        sql += " ORDER BY position, price, slug"
        return [dict(r) for r in self.db.fetchall(sql, (guild_id,))]

    def get_item(self, guild_id: int, slug: str):
        row = self.db.fetchone(
            "SELECT * FROM shop_items WHERE guild_id = ? AND LOWER(slug) = LOWER(?)",
            (guild_id, slug),
        )
        return dict(row) if row else None

    def create_item(self, guild_id: int, slug: str, display_name: str, kind: str,
                    value: str, price: float, description: str = "",
                    stock: int = UNLIMITED_STOCK, per_user_limit: int = 0,
                    required_role_id=None, category: str = "") -> int:
        from casino_engine import normalize_slug
        slug = normalize_slug(slug)
        if not slug:
            raise ShopError("The item name cannot be empty.")
        if kind not in ITEM_KINDS:
            raise ShopError(f"Unknown item type: {kind}")
        if kind == "role" and not str(value).isdigit():
            raise ShopError("A role item needs a role id.")
        if not str(value).strip():
            raise ShopError("Say what the item gives.")
        if price < 0:
            raise ShopError("The price cannot be negative.")
        self.db.execute(
            "INSERT INTO shop_items (guild_id, slug, display_name, description, kind, "
            "value, price, stock, per_user_limit, required_role_id, category) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?) "
            "ON CONFLICT(guild_id, slug) DO UPDATE SET display_name=excluded.display_name, "
            "description=excluded.description, kind=excluded.kind, value=excluded.value, "
            "price=excluded.price, stock=excluded.stock, "
            "per_user_limit=excluded.per_user_limit, "
            "required_role_id=excluded.required_role_id, category=excluded.category",
            (guild_id, slug, (display_name or slug)[:NAME_LIMIT], description, kind, str(value),
             price, stock, max(0, per_user_limit), required_role_id, category),
        )
        # lastrowid is another row's id when the conflict clause updated a row
        return self.db.fetchone(
            "SELECT id FROM shop_items WHERE guild_id = ? AND slug = ?", (guild_id, slug)
        )["id"]

    def update_item(self, item_id: int, **fields):
        allowed = {"display_name", "description", "kind", "value", "price", "stock",
                   "per_user_limit", "required_role_id", "category", "enabled", "position"}
        unknown = set(fields) - allowed
        if unknown:
            raise ShopError(f"Unknown fields: {sorted(unknown)}")
        if not fields:
            return
        if "display_name" in fields:
            fields["display_name"] = fields["display_name"][:NAME_LIMIT]
        sets = ", ".join(f"{k} = ?" for k in fields)
        self.db.execute(
            f"UPDATE shop_items SET {sets} WHERE id = ?", list(fields.values()) + [item_id]
        )

    def delete_item(self, guild_id: int, slug: str) -> bool:
        cur = self.db.execute(
            "DELETE FROM shop_items WHERE guild_id = ? AND LOWER(slug) = LOWER(?)",
            (guild_id, slug),
        )
        return bool(cur.rowcount)

    # ── Purchases ───────────────────────────────────────────────────────────────

    def bought_by(self, guild_id: int, user_id: int, slug: str) -> int:
        row = self.db.fetchone(
            "SELECT COALESCE(SUM(quantity), 0) AS n FROM shop_purchases "
            "WHERE guild_id = ? AND user_id = ? AND item_slug = ?",
            (guild_id, user_id, slug),
        )
        return row["n"] if row else 0

    def check_purchase(self, item: dict, guild_id: int, user_id: int, quantity: int,
                       *, balance: float, role_ids=None):
        """Purchase refusal, if any, as a message. None if the purchase is possible."""
        if quantity < 1:
            return "The quantity must be at least 1."
        if not item["enabled"]:
            return f"**{item['display_name']}** is not for sale."

        required = item["required_role_id"]
        if required and int(required) not in set(role_ids or []):
            return f"**{item['display_name']}** is reserved for a role you do not have."

        stock = item["stock"]
        if stock != UNLIMITED_STOCK:
            if stock <= 0:
                return f"**{item['display_name']}** is out of stock."
            if quantity > stock:
                return f"Only {stock} **{item['display_name']}** left."

        limit = item["per_user_limit"]
        if limit:
            already = self.bought_by(guild_id, user_id, item["slug"])
            if already + quantity > limit:
                remaining = max(0, limit - already)
                if remaining == 0:
                    return f"You have reached the limit on **{item['display_name']}**."
                return f"You can only buy {remaining} more."

        total = float(item["price"]) * quantity
        if balance < total:
            return f"You do not have enough to pay **{total:,.0f}**.".replace(",", " ")
        return None

    def record_purchase(self, guild_id: int, user_id: int, item: dict, quantity: int):
        """Record the sale and decrease the limited stock."""
        total = float(item["price"]) * quantity
        self.db.execute(
            "INSERT INTO shop_purchases (guild_id, user_id, item_slug, quantity, total_price) "
            "VALUES (?, ?, ?, ?, ?)",
            (guild_id, user_id, item["slug"], quantity, total),
        )
        if item["stock"] != UNLIMITED_STOCK:
            self.db.execute(
                "UPDATE shop_items SET stock = MAX(0, stock - ?) WHERE id = ?",
                (quantity, item["id"]),
            )
        return total

    def sales_stats(self, guild_id: int, slug: str = None) -> dict:
        sql = ("SELECT COALESCE(SUM(quantity), 0) AS units, "
               "COALESCE(SUM(total_price), 0) AS revenue, COUNT(*) AS orders "
               "FROM shop_purchases WHERE guild_id = ?")
        params = [guild_id]
        if slug:
            sql += " AND item_slug = ?"
            params.append(slug)
        row = self.db.fetchone(sql, params)
        return {"units": row["units"], "revenue": row["revenue"], "orders": row["orders"]}


def describe_item(item: dict, currency: str = "", role_names: dict = None) -> str:
    """What the item gives, in plain words."""
    role_names = role_names or {}
    kind, value = item["kind"], item["value"]
    if kind == "ticket":
        return f"🎟️ one entry for **{value}**"
    if kind == "role":
        try:
            name = role_names.get(int(value), f"role {value}")
        except (TypeError, ValueError):
            name = f"role {value}"
        return f"🛡️ the **{name}** role"
    return f"📦 **{value}**"


def stock_label(item: dict) -> str:
    return "∞" if item["stock"] == UNLIMITED_STOCK else str(item["stock"])

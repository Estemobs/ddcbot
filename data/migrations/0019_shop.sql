-- Real shop.
--
-- `,shop` listed the games without selling anything: the only possible "purchase"
-- was to play. A ticket could only be obtained in a box, so a game reserved for
-- tickets had no paid way in, and a role such as VIP could not be bought although
-- it was used as a prize.
--
-- An item sells one of the three things that the casino already handles:
--   ticket: an entry for a game, put in the inventory
--   role  : a role assigned immediately
--   item  : a decorative object in the inventory
CREATE TABLE IF NOT EXISTS shop_items (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    guild_id INTEGER NOT NULL,
    slug TEXT NOT NULL,
    display_name TEXT NOT NULL,
    description TEXT NOT NULL DEFAULT '',
    kind TEXT NOT NULL DEFAULT 'ticket',
    value TEXT NOT NULL DEFAULT '',        -- slug of the game, id of the role, or name of the object
    price REAL NOT NULL DEFAULT 0,
    stock INTEGER NOT NULL DEFAULT -1,     -- -1 = unlimited
    per_user_limit INTEGER NOT NULL DEFAULT 0,  -- 0 = unlimited
    required_role_id INTEGER,              -- purchase reserved for the holders of this role
    category TEXT NOT NULL DEFAULT '',
    position INTEGER NOT NULL DEFAULT 0,
    enabled INTEGER NOT NULL DEFAULT 1,
    created_at REAL NOT NULL DEFAULT (unixepoch()),
    UNIQUE (guild_id, slug)
);

-- Log of the purchases: used for the limits per player and to follow the sales.
CREATE TABLE IF NOT EXISTS shop_purchases (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    guild_id INTEGER NOT NULL,
    user_id INTEGER NOT NULL,
    item_slug TEXT NOT NULL,
    quantity INTEGER NOT NULL DEFAULT 1,
    total_price REAL NOT NULL DEFAULT 0,
    bought_at REAL NOT NULL DEFAULT (unixepoch())
);
CREATE INDEX IF NOT EXISTS idx_shop_purchases_user
    ON shop_purchases(guild_id, user_id, item_slug);

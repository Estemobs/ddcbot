-- Configurable game engine.
--
-- A box, a machine, a lottery and a lucky die are the same object: a bet, a
-- draw, a reward. Only the way of drawing changes, hence the `kind` column.
-- The game master creates as many games as they want of each type without
-- touching the code: everything (price, prizes, weights, cooldown) lives here.

CREATE TABLE IF NOT EXISTS casino_games (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    guild_id INTEGER NOT NULL DEFAULT 0,
    slug TEXT NOT NULL,                        -- short name typed by the players
    display_name TEXT NOT NULL,
    -- 'weighted'   : weighted draw in casino_lots (box, machine)
    -- 'dice_sum'   : sum of N dice, winnings indexed on the sum (gold lottery)
    -- 'dice_guess' : the player bets on a value, wins if the die lands on it
    kind TEXT NOT NULL DEFAULT 'weighted',
    category TEXT NOT NULL DEFAULT '',         -- free: 'box', 'machine'... used by the quests
    price REAL NOT NULL DEFAULT 0,
    cooldown_seconds INTEGER NOT NULL DEFAULT 0,
    enabled INTEGER NOT NULL DEFAULT 1,
    description TEXT NOT NULL DEFAULT '',
    config_json TEXT NOT NULL DEFAULT '{}',    -- settings specific to the kind
    created_at REAL NOT NULL DEFAULT (unixepoch()),
    UNIQUE (guild_id, slug)
);

-- Prizes of a game. `weight` holds the rarity (a uniform draw makes most of the
-- prize grids profitable for the player, so ruinous for the server).
-- `outcome` is only used by 'dice_sum': the sum of dice concerned.
CREATE TABLE IF NOT EXISTS casino_lots (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    game_id INTEGER NOT NULL REFERENCES casino_games(id) ON DELETE CASCADE,
    position INTEGER NOT NULL DEFAULT 0,
    reward_kind TEXT NOT NULL DEFAULT 'money', -- 'money' | 'role' | 'ticket' | 'item' | 'nothing'
    reward_value TEXT NOT NULL DEFAULT '0',
    label TEXT NOT NULL DEFAULT '',
    weight REAL NOT NULL DEFAULT 1,
    outcome INTEGER
);
CREATE INDEX IF NOT EXISTS idx_casino_lots_game ON casino_lots(game_id);

-- Log of the games played. Single source of the cooldowns, the counters per
-- player, the progress of the quests and the real RTP.
CREATE TABLE IF NOT EXISTS casino_plays (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    guild_id INTEGER NOT NULL,
    user_id INTEGER NOT NULL,
    game_slug TEXT NOT NULL,
    category TEXT NOT NULL DEFAULT '',
    cost REAL NOT NULL DEFAULT 0,
    payout REAL NOT NULL DEFAULT 0,
    detail TEXT NOT NULL DEFAULT '',
    played_at REAL NOT NULL DEFAULT (unixepoch())
);
CREATE INDEX IF NOT EXISTS idx_casino_plays_user ON casino_plays(guild_id, user_id, game_slug);
CREATE INDEX IF NOT EXISTS idx_casino_plays_time ON casino_plays(guild_id, played_at);

-- Inventory: tickets for a free opening and purely decorative items.
CREATE TABLE IF NOT EXISTS casino_inventory (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    guild_id INTEGER NOT NULL DEFAULT 0,
    user_id INTEGER NOT NULL,
    item_kind TEXT NOT NULL DEFAULT 'ticket',  -- 'ticket' (to a game slug) | 'item'
    item_name TEXT NOT NULL,
    acquired_at REAL NOT NULL DEFAULT (unixepoch())
);
CREATE INDEX IF NOT EXISTS idx_casino_inv_user ON casino_inventory(guild_id, user_id);

-- Quests and tiers: "do X N times -> reward", evaluated PER PLAYER.
CREATE TABLE IF NOT EXISTS casino_quests (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    guild_id INTEGER NOT NULL DEFAULT 0,
    name TEXT NOT NULL,
    description TEXT NOT NULL DEFAULT '',
    -- 'game': a given slug | 'category': 'box', 'machine'... | 'any': any game
    target_kind TEXT NOT NULL DEFAULT 'any',
    target_value TEXT NOT NULL DEFAULT '',
    goal INTEGER NOT NULL DEFAULT 1,
    reward_kind TEXT NOT NULL DEFAULT 'money',
    reward_value TEXT NOT NULL DEFAULT '0',
    repeatable INTEGER NOT NULL DEFAULT 0,
    enabled INTEGER NOT NULL DEFAULT 1,
    UNIQUE (guild_id, name)
);

CREATE TABLE IF NOT EXISTS casino_quest_claims (
    quest_id INTEGER NOT NULL REFERENCES casino_quests(id) ON DELETE CASCADE,
    user_id INTEGER NOT NULL,
    claimed_count INTEGER NOT NULL DEFAULT 0,
    last_claim_at REAL NOT NULL DEFAULT 0,
    PRIMARY KEY (quest_id, user_id)
);

-- Income per role: the cooldown was stored in role_income.last_collect, so it
-- was shared by all the holders of the role: the first one to collect blocked
-- the others. The state becomes (role, player).
CREATE TABLE IF NOT EXISTS role_income_state (
    role_id INTEGER NOT NULL,
    user_id INTEGER NOT NULL,
    last_collect REAL NOT NULL DEFAULT 0,
    PRIMARY KEY (role_id, user_id)
);

-- Reward tiers for invitations, fully configurable.
CREATE TABLE IF NOT EXISTS invite_rewards (
    guild_id INTEGER NOT NULL,
    threshold INTEGER NOT NULL,
    amount REAL NOT NULL,
    PRIMARY KEY (guild_id, threshold)
);

CREATE TABLE IF NOT EXISTS invite_reward_claims (
    guild_id INTEGER NOT NULL,
    user_id INTEGER NOT NULL,
    threshold INTEGER NOT NULL,
    claimed_at REAL NOT NULL DEFAULT (unixepoch()),
    PRIMARY KEY (guild_id, user_id, threshold)
);

-- Presentation and animation effects of the casino, per server. The cog makes
-- symbols spin by editing its message before revealing the result; everything
-- can be configured, including turning it off completely.
CREATE TABLE IF NOT EXISTS casino_config (
    guild_id INTEGER PRIMARY KEY,
    animations_enabled INTEGER NOT NULL DEFAULT 1,
    frame_count INTEGER NOT NULL DEFAULT 4,
    frame_delay_ms INTEGER NOT NULL DEFAULT 650,
    reel_symbols TEXT NOT NULL DEFAULT '🍒,🍋,🍇,🔔,💎,7️⃣',
    reel_width INTEGER NOT NULL DEFAULT 3,
    suspense_text TEXT NOT NULL DEFAULT 'Drawing…',
    win_emoji TEXT NOT NULL DEFAULT '🎉',
    lose_emoji TEXT NOT NULL DEFAULT '💸',
    win_color TEXT NOT NULL DEFAULT '#57F287',
    lose_color TEXT NOT NULL DEFAULT '#ED4245',
    jackpot_threshold REAL NOT NULL DEFAULT 0,
    jackpot_text TEXT NOT NULL DEFAULT '💥 JACKPOT 💥',
    announce_channel_id INTEGER,
    currency_symbol TEXT NOT NULL DEFAULT '$'
);

-- Balance credited on arrival on the server (0 = disabled).
ALTER TABLE economy_config ADD COLUMN starting_balance REAL NOT NULL DEFAULT 0;

-- Taking over the existing data. games/quests/inventory_tickets were global (no
-- guild_id): they land under guild_id = 0, which the engine treats as "all
-- servers", as for the inherited notes.
INSERT INTO casino_games (guild_id, slug, display_name, kind, category, price, description)
SELECT 0, name, name, 'weighted', 'box', game_price, 'Repris de l''ancien systeme'
FROM games
WHERE NOT EXISTS (SELECT 1 FROM casino_games c WHERE c.guild_id = 0 AND c.slug = games.name);

-- The prizes lived in a JSON blob [{"argent": "150"}, {"grade": "42"}]:
-- json_each flattens it into rows. Uniform weights at first, like the original
-- draw: the game master adjusts them afterwards.
INSERT INTO casino_lots (game_id, position, reward_kind, reward_value, weight)
SELECT c.id, l.key,
       CASE k.key
           WHEN 'argent' THEN 'money'
           WHEN 'grade'  THEN 'role'
           WHEN 'ticket' THEN 'ticket'
           ELSE k.key
       END,
       k.value, 1
FROM games g
JOIN casino_games c ON c.guild_id = 0 AND c.slug = g.name
JOIN json_each(g.lots_json) l
JOIN json_each(l.value) k
WHERE NOT EXISTS (SELECT 1 FROM casino_lots cl WHERE cl.game_id = c.id);

INSERT INTO casino_inventory (guild_id, user_id, item_kind, item_name)
SELECT 0, user_id, 'ticket', item_name FROM inventory_tickets;

INSERT INTO casino_quests (guild_id, name, description, target_kind, target_value, goal, reward_kind, reward_value, repeatable)
SELECT 0, name, 'Repris de l''ancien systeme', 'game', name, lot_count, 'money', '0', 1
FROM quests
WHERE NOT EXISTS (SELECT 1 FROM casino_quests q WHERE q.guild_id = 0 AND q.name = quests.name);

-- Reward of the quests taken over (lot_json = {"argent": "1000"}).
UPDATE casino_quests SET
    reward_kind = COALESCE((
        SELECT CASE k.key WHEN 'argent' THEN 'money' WHEN 'grade' THEN 'role'
                          WHEN 'ticket' THEN 'ticket' ELSE k.key END
        FROM quests q, json_each(q.lot_json) k
        WHERE q.name = casino_quests.name LIMIT 1), reward_kind),
    reward_value = COALESCE((
        SELECT k.value FROM quests q, json_each(q.lot_json) k
        WHERE q.name = casino_quests.name LIMIT 1), reward_value)
WHERE guild_id = 0 AND EXISTS (SELECT 1 FROM quests q WHERE q.name = casino_quests.name);

-- Taking over the last collections: each holder starts from the timestamp of the
-- role, which avoids an immediate double payment right after the migration.
INSERT OR IGNORE INTO role_income_state (role_id, user_id, last_collect)
SELECT role_id, 0, last_collect FROM role_income;

-- 1) Member activity: counters needed by the achievements.
-- Nothing existed: `levels` only stores the XP, without the number of messages
-- or the time in voice channels, and is not even scoped per server.
CREATE TABLE IF NOT EXISTS member_activity (
    guild_id INTEGER NOT NULL,
    user_id INTEGER NOT NULL,
    messages INTEGER NOT NULL DEFAULT 0,
    voice_seconds INTEGER NOT NULL DEFAULT 0,
    reactions INTEGER NOT NULL DEFAULT 0,
    first_seen REAL NOT NULL DEFAULT (unixepoch()),
    last_seen REAL NOT NULL DEFAULT (unixepoch()),
    PRIMARY KEY (guild_id, user_id)
);

-- 2) Achievements: "reach N on a counter -> reward", evaluated per player.
CREATE TABLE IF NOT EXISTS achievements (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    guild_id INTEGER NOT NULL,
    name TEXT NOT NULL,
    description TEXT NOT NULL DEFAULT '',
    icon TEXT NOT NULL DEFAULT '🏅',
    -- messages | voice_minutes | reactions | level | invites | balance |
    -- casino_plays | seniority_days
    metric TEXT NOT NULL DEFAULT 'messages',
    goal INTEGER NOT NULL DEFAULT 1,
    reward_kind TEXT NOT NULL DEFAULT 'none',   -- none | money | role
    reward_value TEXT NOT NULL DEFAULT '',
    announce INTEGER NOT NULL DEFAULT 1,
    enabled INTEGER NOT NULL DEFAULT 1,
    UNIQUE (guild_id, name)
);

CREATE TABLE IF NOT EXISTS achievement_unlocks (
    achievement_id INTEGER NOT NULL REFERENCES achievements(id) ON DELETE CASCADE,
    user_id INTEGER NOT NULL,
    unlocked_at REAL NOT NULL DEFAULT (unixepoch()),
    PRIMARY KEY (achievement_id, user_id)
);

CREATE TABLE IF NOT EXISTS achievement_config (
    guild_id INTEGER PRIMARY KEY,
    channel_id INTEGER,
    enabled INTEGER NOT NULL DEFAULT 1
);

-- 3) Automations: event -> condition -> actions.
-- The actions are a JSON list because their shape depends on the type; the rest
-- is normalised so that it can be filtered in SQL.
CREATE TABLE IF NOT EXISTS automations (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    guild_id INTEGER NOT NULL,
    name TEXT NOT NULL,
    event TEXT NOT NULL,                    -- member_join | member_leave | message |
                                            -- reaction_add | boost | achievement
    match_type TEXT NOT NULL DEFAULT 'any', -- any | contains | equals | regex | role | channel
    match_value TEXT NOT NULL DEFAULT '',
    actions_json TEXT NOT NULL DEFAULT '[]',
    cooldown_seconds INTEGER NOT NULL DEFAULT 0,
    enabled INTEGER NOT NULL DEFAULT 1,
    runs INTEGER NOT NULL DEFAULT 0,
    last_run REAL NOT NULL DEFAULT 0,
    UNIQUE (guild_id, name)
);

-- 4) Welcome channel: a saved embed, kept at the top of a channel, under which
-- the new members are greeted.
CREATE TABLE IF NOT EXISTS welcome_panel (
    guild_id INTEGER PRIMARY KEY,
    channel_id INTEGER,
    embed_name TEXT NOT NULL DEFAULT '',
    greet_template TEXT NOT NULL DEFAULT 'Bienvenue {user} sur {server} ! Tu es le membre n°{count}.',
    message_id INTEGER,
    enabled INTEGER NOT NULL DEFAULT 0
);

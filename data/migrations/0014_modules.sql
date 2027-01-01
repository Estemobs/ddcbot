-- Three server modules, all without external dependency.

-- 1) Birthdays. The date is stored without a required year: many members give
-- their day/month without wanting to reveal their age.
CREATE TABLE IF NOT EXISTS birthday_config (
    guild_id INTEGER PRIMARY KEY,
    channel_id INTEGER,
    role_id INTEGER,                       -- role given on the day, removed the next day
    message TEXT NOT NULL DEFAULT 'Happy birthday {user}! 🎂',
    announce_hour INTEGER NOT NULL DEFAULT 9,
    enabled INTEGER NOT NULL DEFAULT 1
);

CREATE TABLE IF NOT EXISTS birthdays (
    guild_id INTEGER NOT NULL,
    user_id INTEGER NOT NULL,
    day INTEGER NOT NULL,
    month INTEGER NOT NULL,
    year INTEGER,
    PRIMARY KEY (guild_id, user_id)
);
CREATE INDEX IF NOT EXISTS idx_birthdays_date ON birthdays(guild_id, month, day);

-- Log of the announcements: avoids announcing the same birthday again if the
-- loop runs again in the day, and is used to remove the role the next day.
CREATE TABLE IF NOT EXISTS birthday_announced (
    guild_id INTEGER NOT NULL,
    user_id INTEGER NOT NULL,
    announced_on TEXT NOT NULL,            -- YYYY-MM-DD
    PRIMARY KEY (guild_id, user_id, announced_on)
);

-- 2) Temporary voice channels. Joining the "hub" channel creates a channel of
-- your own, deleted as soon as it is empty.
CREATE TABLE IF NOT EXISTS tempvoice_config (
    guild_id INTEGER PRIMARY KEY,
    hub_channel_id INTEGER,
    category_id INTEGER,
    name_template TEXT NOT NULL DEFAULT '{user}''s channel',
    user_limit INTEGER NOT NULL DEFAULT 0, -- 0 = unlimited
    enabled INTEGER NOT NULL DEFAULT 1
);

CREATE TABLE IF NOT EXISTS tempvoice_channels (
    channel_id INTEGER PRIMARY KEY,
    guild_id INTEGER NOT NULL,
    owner_id INTEGER NOT NULL,
    created_at REAL NOT NULL DEFAULT (unixepoch())
);

-- 3) Statistics channels: channels whose name shows a counter.
-- Discord strongly limits channel renames (2 per 10 min and per channel), hence
-- the default interval of 10 minutes.
CREATE TABLE IF NOT EXISTS stats_channels (
    channel_id INTEGER PRIMARY KEY,
    guild_id INTEGER NOT NULL,
    kind TEXT NOT NULL,                    -- members | humans | bots | online | boosts | roles | channels | role
    template TEXT NOT NULL DEFAULT '{label} : {value}',
    role_id INTEGER,                       -- for kind = 'role'
    last_value TEXT,
    last_update REAL NOT NULL DEFAULT 0
);

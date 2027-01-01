-- Twitch without an API key.
--
-- The old version required a Twitch client_id and client_secret per server
-- (api.twitch.tv + id.twitch.tv/oauth2). The cog now uses the public GraphQL
-- endpoint of the twitch.tv website, which needs neither an account nor a key.
-- The client_id / client_secret / access_token / refresh_token columns stay in
-- the database to avoid breaking existing installs, but are no longer read.

-- Followed channels. twitch_notifications mixed the list of channels and the log
-- of the announcements, which recreated a row at each pass of the loop.
CREATE TABLE IF NOT EXISTS twitch_watch (
    guild_id INTEGER NOT NULL,
    user_login TEXT NOT NULL,
    added_by INTEGER,
    added_at REAL NOT NULL DEFAULT (unixepoch()),
    PRIMARY KEY (guild_id, user_login)
);

-- Taking over the channels already followed.
INSERT OR IGNORE INTO twitch_watch (guild_id, user_login, added_by)
SELECT DISTINCT guild_id, LOWER(user_login), user_id FROM twitch_notifications
WHERE user_login IS NOT NULL AND user_login <> '';

-- Id of the stream already announced: avoids announcing the same stream again at
-- each turn of the loop.
ALTER TABLE twitch_notifications ADD COLUMN stream_id TEXT;

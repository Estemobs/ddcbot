-- Server metadata (name, icon, number of members).
-- The web dashboard has no Discord connection: the bot fills this table
-- (on_ready / on_guild_join / on_guild_update), and the dashboard reads it.
CREATE TABLE IF NOT EXISTS guild_meta (
    guild_id INTEGER PRIMARY KEY,
    name TEXT NOT NULL DEFAULT '',
    icon_url TEXT,
    member_count INTEGER NOT NULL DEFAULT 0,
    updated_at REAL NOT NULL DEFAULT (unixepoch())
);

-- Notes are now scoped per server (they were global: title alone as the key).
-- The existing notes are kept under guild_id = 0: they stay readable from
-- any server (fallback in cmdnotes.get_note), but every new write is
-- attached to the current server.
CREATE TABLE IF NOT EXISTS notes_per_guild (
    guild_id INTEGER NOT NULL DEFAULT 0,
    title TEXT NOT NULL,
    content TEXT NOT NULL,
    PRIMARY KEY (guild_id, title)
);

INSERT OR IGNORE INTO notes_per_guild (guild_id, title, content)
SELECT 0, title, content FROM notes;

DROP TABLE notes;
ALTER TABLE notes_per_guild RENAME TO notes;

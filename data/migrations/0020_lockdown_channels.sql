-- Channels locked by the bot, with the previous @everyone write permission.
--
-- Without this memory, `,unlockdown` allowed writing everywhere: the announcement
-- channels, read-only before the emergency, became open to everyone.
CREATE TABLE IF NOT EXISTS lockdown_channels (
    channel_id INTEGER PRIMARY KEY,
    guild_id INTEGER NOT NULL,
    previous INTEGER              -- 1 allows, 0 denies, NULL inherits
);

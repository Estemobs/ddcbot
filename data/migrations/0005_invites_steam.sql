-- Invitation tracking (integrates ProjetsDivers/invitation.py):
-- per user, per server. `invited` = total, `left` = departures,
-- `remained` = guests still present (computed). SQLite persistence.
CREATE TABLE IF NOT EXISTS invites (
    guild_id INTEGER NOT NULL,
    user_id INTEGER NOT NULL,
    invited INTEGER NOT NULL DEFAULT 0,
    left INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (guild_id, user_id)
);

-- Steam configuration (integrates ProjetsDivers/CSGO.py): API key per server.
CREATE TABLE IF NOT EXISTS steam_config (
    guild_id INTEGER PRIMARY KEY,
    api_key TEXT
);

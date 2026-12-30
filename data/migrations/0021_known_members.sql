-- Members who already came to the server: only the first arrival counts for the
-- inviter, otherwise a friend who leaves and comes back unlocks every paid tier.
CREATE TABLE IF NOT EXISTS known_members (
    guild_id INTEGER NOT NULL,
    user_id INTEGER NOT NULL,
    PRIMARY KEY (guild_id, user_id)
);

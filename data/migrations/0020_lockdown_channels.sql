-- Salons verrouilles par le bot, avec le droit d'ecriture de @everyone d'avant.
--
-- Sans cette memoire, `,unlockdown` autorisait l'ecriture partout : les salons
-- d'annonces, en lecture seule avant l'urgence, devenaient ouverts a tous.
CREATE TABLE IF NOT EXISTS lockdown_channels (
    channel_id INTEGER PRIMARY KEY,
    guild_id INTEGER NOT NULL,
    previous INTEGER              -- 1 autorise, 0 refuse, NULL herite
);

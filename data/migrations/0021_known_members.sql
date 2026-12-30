-- Membres deja venus sur le serveur : seule la premiere arrivee compte pour
-- l'inviteur, sinon un ami qui part et revient debloque chaque palier paye.
CREATE TABLE IF NOT EXISTS known_members (
    guild_id INTEGER NOT NULL,
    user_id INTEGER NOT NULL,
    PRIMARY KEY (guild_id, user_id)
);

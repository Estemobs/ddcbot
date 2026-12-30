-- Social alerts, all without an API key.
--
-- kind:
--   youtube  official Atom feed /feeds/videos.xml?channel_id=UC...
--   reddit   Atom feed /r/<sub>/new.rss (Reddit's .json returns 403 from a
--            hosting provider, the RSS feed does not)
--   rss      any RSS 2.0 or Atom feed, which covers podcasts
--   kick     kick.com/api/v2/channels/<slug>, public
--
-- last_uid holds the last item seen. It is NULL at creation: the first pass only
-- records it, otherwise the whole source would be announced at
-- once.
CREATE TABLE IF NOT EXISTS social_feeds (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    guild_id INTEGER NOT NULL,
    kind TEXT NOT NULL,
    target TEXT NOT NULL,
    label TEXT NOT NULL DEFAULT '',
    channel_id INTEGER NOT NULL,
    mention TEXT NOT NULL DEFAULT '',      -- @everyone, a role, or empty
    last_uid TEXT,
    last_check REAL NOT NULL DEFAULT 0,
    failures INTEGER NOT NULL DEFAULT 0,
    enabled INTEGER NOT NULL DEFAULT 1,
    created_at REAL NOT NULL DEFAULT (unixepoch()),
    UNIQUE (guild_id, kind, target)
);
CREATE INDEX IF NOT EXISTS idx_social_feeds_guild ON social_feeds(guild_id);

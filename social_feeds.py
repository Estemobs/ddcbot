"""Parsing of the social alert sources, with no API key nor external dependency.

Four sources, all publicly accessible:

- ``youtube``  official Atom feed ``/feeds/videos.xml?channel_id=UC...``
- ``reddit``   Atom feed ``/r/<sub>/new.rss`` (Reddit's ``.json`` returns 403
               from a hosting provider, unlike the RSS feed)
- ``rss``      any RSS 2.0 or Atom feed, which covers podcasts
- ``kick``     ``kick.com/api/v2/channels/<slug>``, public and without a token

The parsing lives here, without discord.py nor network: it is tested on frozen
feeds. The HTTP calls and the display stay in the cog.
"""

import re
import xml.etree.ElementTree as ET  # types et ParseError uniquement

from defusedxml import DefusedXmlException
from defusedxml.ElementTree import fromstring as safe_fromstring

ATOM_NS = "http://www.w3.org/2005/Atom"
YT_NS = "http://www.youtube.com/xml/schemas/2015"
MEDIA_NS = "http://search.yahoo.com/mrss/"

KINDS = ("youtube", "reddit", "rss", "kick")

# A YouTube channel id always starts with UC and is 24 characters long.
YT_CHANNEL_ID_RE = re.compile(r"^UC[\w-]{22}$")

# On a channel page, several places contain an id, but only one points to the
# displayed channel. "channelId" also appears in the recommended videos, often
# EARLIER in the document: trusting it returns someone else's channel. So the
# link of the RSS feed is read first, then externalId.
YT_CHANNEL_ID_PATTERNS = (
    re.compile(r"channel_id=(UC[\w-]{22})"),          # <link rel="alternate"> of the feed
    re.compile(r'"externalId":"(UC[\w-]{22})"'),      # channel metadata
    re.compile(r'"browseId":"(UC[\w-]{22})"'),
    re.compile(r"youtube\.com/channel/(UC[\w-]{22})"),
)


class FeedItem:
    """Published item, normalised whatever the source."""

    __slots__ = ("uid", "title", "url", "author", "published", "thumbnail")

    def __init__(self, uid, title="", url="", author="", published="", thumbnail=""):
        self.uid = str(uid)
        self.title = title or ""
        self.url = url or ""
        self.author = author or ""
        self.published = published or ""
        self.thumbnail = thumbnail or ""

    def __repr__(self):
        return f"FeedItem({self.uid!r}, {self.title!r})"

    def __eq__(self, other):
        return isinstance(other, FeedItem) and other.uid == self.uid


def _text(node, path, ns=None):
    found = node.find(path, ns or {})
    return (found.text or "").strip() if found is not None and found.text else ""


def feed_url(kind: str, target: str) -> str:
    """URL to query for a given source."""
    target = (target or "").strip()
    if kind == "youtube":
        return f"https://www.youtube.com/feeds/videos.xml?channel_id={target}"
    if kind == "reddit":
        sub = target.lstrip("/").removeprefix("r/")
        return f"https://www.reddit.com/r/{sub}/new.rss?limit=10"
    if kind == "kick":
        return f"https://kick.com/api/v2/channels/{target.lower()}"
    return target  # 'rss': the URL is given as is


def extract_youtube_channel_id(text: str):
    """Channel id, from an already valid ID or the HTML of a page.

    YouTube offers no @handle -> UC... resolution without a key, but the public
    page of the channel contains the id in plain text.
    """
    text = (text or "").strip()
    if YT_CHANNEL_ID_RE.match(text):
        return text
    for pattern in YT_CHANNEL_ID_PATTERNS:
        match = pattern.search(text)
        if match:
            return match.group(1)
    return None


def parse_atom(body: str) -> list:
    """Atom feed (YouTube, Reddit). Returns the items from newest to oldest."""
    root = safe_fromstring(body)
    ns = {"a": ATOM_NS, "yt": YT_NS, "m": MEDIA_NS}
    items = []
    for entry in root.findall("a:entry", ns):
        video_id = _text(entry, "yt:videoId", ns)
        uid = video_id or _text(entry, "a:id", ns)
        if not uid:
            continue
        link = entry.find("a:link", ns)
        thumbnail = ""
        media = entry.find("m:group/m:thumbnail", ns)
        if media is not None:
            thumbnail = media.get("url") or ""
        items.append(FeedItem(
            uid=uid,
            title=_text(entry, "a:title", ns),
            url=(link.get("href") if link is not None else ""),
            author=_text(entry, "a:author/a:name", ns),
            published=_text(entry, "a:published", ns) or _text(entry, "a:updated", ns),
            thumbnail=thumbnail,
        ))
    return items


def parse_rss(body: str) -> list:
    """RSS 2.0 feed (podcasts and most blogs)."""
    root = safe_fromstring(body)
    channel = root.find("channel")
    if channel is None:
        return []
    items = []
    for item in channel.findall("item"):
        uid = _text(item, "guid") or _text(item, "link") or _text(item, "title")
        if not uid:
            continue
        thumbnail = ""
        image = item.find("{http://www.itunes.com/dtds/podcast-1.0.dtd}image")
        if image is not None:
            thumbnail = image.get("href") or ""
        items.append(FeedItem(
            uid=uid,
            title=_text(item, "title"),
            url=_text(item, "link"),
            author=_text(item, "author") or _text(channel, "title"),
            published=_text(item, "pubDate"),
            thumbnail=thumbnail,
        ))
    return items


def parse_feed(body: str) -> list:
    """Detect Atom or RSS and delegate. Returns [] if the body is not a feed."""
    try:
        root = safe_fromstring(body)
    except (ET.ParseError, DefusedXmlException):
        # Invalid body, or booby-trapped XML (entities, DTD): the feed is ignored.
        return []
    tag = root.tag.rsplit("}", 1)[-1].lower()
    if tag == "feed":
        return parse_atom(body)
    if tag == "rss":
        return parse_rss(body)
    return []


def parse_kick(payload: dict):
    """Current Kick stream, or None if the channel is offline or unknown."""
    if not isinstance(payload, dict):
        return None
    livestream = payload.get("livestream")
    if not livestream or not livestream.get("is_live"):
        return None
    slug = payload.get("slug") or ""
    user = payload.get("user") or {}
    thumbnail = ""
    raw_thumbnail = livestream.get("thumbnail")
    if isinstance(raw_thumbnail, dict):
        thumbnail = raw_thumbnail.get("url") or ""
    elif isinstance(raw_thumbnail, str):
        thumbnail = raw_thumbnail
    return FeedItem(
        uid=str(livestream.get("id") or slug),
        title=livestream.get("session_title") or "En direct",
        url=f"https://kick.com/{slug}",
        author=user.get("username") or slug,
        published=str(livestream.get("start_time") or ""),
        thumbnail=thumbnail,
    )


def new_items(items: list, last_uid, limit: int = 3) -> list:
    """Items published since `last_uid`, from oldest to newest.

    Without a known marker nothing is returned: on the first pass on a source,
    announcing the whole history would flood the channel.
    """
    if not items:
        return []
    if last_uid is None:
        return []
    fresh = []
    for item in items:
        if item.uid == last_uid:
            break
        fresh.append(item)
    return list(reversed(fresh[:limit]))

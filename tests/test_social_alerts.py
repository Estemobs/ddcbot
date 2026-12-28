import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import conftest  # noqa: F401

import unittest
from unittest.mock import AsyncMock, MagicMock

from casino_engine import CasinoEngine
from cogs.achievements import cmdachievements
from cogs.socialalerts import MAX_FAILURES, cmdsocialalerts
from data.db import Database
from shop_engine import ShopEngine

GUILD = 111

OFFLINE = {"slug": "xqc", "livestream": None}
LIVE = {"slug": "xqc", "livestream": {"id": 7, "is_live": True, "session_title": "Salut"}}


class _Response:
    def __init__(self, status, payload):
        self.status, self.payload = status, payload

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return False

    async def json(self, content_type=None):
        return self.payload

    async def text(self):
        return self.payload


class TestKickAlerts(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.cog = cmdsocialalerts(MagicMock(), Database(path=":memory:"))
        self.cog.announce = AsyncMock(return_value=True)
        self.feed_id = self.cog.add_feed(GUILD, "kick", "xqc", 5, "xqc")

    async def poll(self, status, payload):
        session = MagicMock()
        session.get = MagicMock(return_value=_Response(status, payload))
        self.cog._http = AsyncMock(return_value=session)
        return await self.cog.poll_feed(self.cog.get_feed(self.feed_id))

    async def test_offline_channel_stays_enabled(self):
        for _ in range(MAX_FAILURES + 1):
            await self.poll(200, OFFLINE)
        feed = self.cog.get_feed(self.feed_id)
        self.assertEqual((feed["enabled"], feed["failures"]), (1, 0))

    async def test_first_stream_after_offline_is_announced_once(self):
        await self.poll(200, OFFLINE)
        self.assertEqual(await self.poll(200, LIVE), 1)
        self.assertEqual(await self.poll(200, LIVE), 0)
        await self.poll(200, OFFLINE)
        self.assertEqual(await self.poll(200, LIVE), 0)

    async def test_dead_source_is_still_disabled(self):
        for _ in range(MAX_FAILURES):
            await self.poll(404, None)
        self.assertEqual(self.cog.get_feed(self.feed_id)["enabled"], 0)
        self.cog.add_feed(GUILD, "kick", "xqc", 5, "xqc")
        feed = self.cog.get_feed(self.feed_id)
        self.assertEqual((feed["enabled"], feed["failures"]), (1, 0))


class TestIdsAfterAnUpdate(unittest.TestCase):
    """Creating something that exists updates it, and gives back its own id."""

    def check(self, create):
        first = create("un")
        self.assertNotEqual(create("deux"), first)
        self.assertEqual(create("un"), first)

    def test_all(self):
        db = Database(path=":memory:")
        casino, shop = CasinoEngine(db), ShopEngine(db)
        alerts, achievements = cmdsocialalerts(MagicMock(), db), cmdachievements(MagicMock(), db)
        for create in (
            lambda n: casino.create_game(GUILD, n),
            lambda n: casino.create_quest(GUILD, n, 3, "money", 10),
            lambda n: shop.create_item(GUILD, n, n, "ticket", "x", 5),
            lambda n: alerts.add_feed(GUILD, "reddit", n, 5),
            lambda n: achievements.create_achievement(GUILD, n, "messages", 3),
        ):
            with self.subTest():
                self.check(create)


if __name__ == "__main__":
    unittest.main()

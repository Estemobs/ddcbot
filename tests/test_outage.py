"""A Discord outage delays reminders, results and alerts instead of losing them."""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import conftest  # noqa: F401

import datetime
import time
import types
import unittest
from unittest.mock import AsyncMock, MagicMock, patch

import aiohttp

from command_errors import RETRY_WINDOW_SECONDS, is_outage
from data.db import Database

GUILD = 111


class _Http(Exception):
    """Stands for discord.HTTPException, which the stub does not define as a class."""

    def __init__(self, status):
        super().__init__(status)
        self.status = status


class _Case(unittest.IsolatedAsyncioTestCase):
    module = None

    def setUp(self):
        for name in ("Forbidden", "HTTPException", "NotFound", "DiscordException"):
            patcher = patch(f"{self.module}.discord.{name}", _Http, create=True)
            patcher.start()
            self.addCleanup(patcher.stop)
        self.channel = MagicMock(send=AsyncMock())
        self.guild = MagicMock(unavailable=False)
        self.guild.get_channel.return_value = self.channel
        self.user = MagicMock(send=AsyncMock(), mention="<@9>")
        self.bot = MagicMock(fetch_user=AsyncMock(return_value=self.user))
        self.bot.get_guild.return_value = self.guild
        self.bot.get_channel.return_value = self.channel
        self.bot.get_user.return_value = self.user
        self.db = Database(path=":memory:")


class TestIsOutage(unittest.TestCase):
    def test_only_what_may_work_later(self):
        for error in (_Http(500), _Http(503), _Http(429), TimeoutError(),
                      aiohttp.ServerDisconnectedError(), OSError()):
            self.assertTrue(is_outage(error), repr(error))
        for error in (_Http(400), _Http(403), _Http(404), ValueError(), KeyError("x")):
            self.assertFalse(is_outage(error), repr(error))


class TestReminders(_Case):
    module = "cogs.utility"

    def setUp(self):
        super().setUp()
        from cogs.utility import cmdutility
        self.cog = cmdutility(self.bot, self.db)

    def pending(self):
        return [row["id"] for row in self.cog.list_due_reminders(time.time())]

    async def test_sent_once_discord_is_back(self):
        first = self.cog.add_reminder(9, GUILD, 5, "tea", time.time() - 2)
        self.cog.add_reminder(9, GUILD, 5, "cake", time.time() - 1)
        self.channel.send.side_effect = [_Http(503), None]
        await self.cog._fire_due_reminders()
        self.assertEqual(self.pending(), [first])
        self.channel.send.side_effect = None
        await self.cog._fire_due_reminders()
        self.assertEqual(self.pending(), [])
        self.assertIn("tea", self.channel.send.call_args.args[0])

    async def test_refused_channel_falls_back_to_a_private_message(self):
        self.cog.add_reminder(9, GUILD, 5, "tea", time.time() - 1)
        self.channel.send.side_effect = _Http(403)
        await self.cog._fire_due_reminders()
        self.user.send.assert_awaited_once()
        self.assertEqual(self.pending(), [])

    async def test_given_up_when_refused_or_too_old(self):
        self.cog.add_reminder(9, None, 5, "refused", time.time() - 1)
        self.user.send.side_effect = _Http(403)
        await self.cog._fire_due_reminders()
        self.cog.add_reminder(9, None, 5, "old", time.time() - RETRY_WINDOW_SECONDS - 1)
        self.user.send.side_effect = _Http(503)
        await self.cog._fire_due_reminders()
        self.assertEqual(self.pending(), [])


class TestGiveaways(_Case):
    module = "cogs.animations"

    def setUp(self):
        super().setUp()
        from cogs.animations import cmdanim
        self.cog = cmdanim(self.bot, self.db)

    def giveaway(self, message_id=7):
        self.cog.create_giveaway(GUILD, 5, message_id, f"prize{message_id}", time.time() - 1, 1)
        row = self.cog.get_active_giveaway_by_message(message_id)
        for user_id in range(100, 150):
            self.cog.add_entry(row["id"], user_id)

    def pending(self):
        return len(self.cog.list_expired_giveaways(time.time()))

    async def test_result_announced_later_with_the_same_winner(self):
        self.giveaway()
        self.channel.send.side_effect = _Http(500)
        for _ in range(3):
            await self.cog._finish_expired()
        self.assertEqual(self.pending(), 1)
        self.channel.send.side_effect = None
        await self.cog._finish_expired()
        self.assertEqual(self.pending(), 0)
        self.assertEqual(len({call.args[0] for call in self.bot.fetch_user.call_args_list}), 1)
        self.assertEqual(self.cog._drawn, {})

    async def test_a_refused_result_does_not_hold_the_others(self):
        self.giveaway(7)
        self.giveaway(8)
        self.channel.send.side_effect = [_Http(403), None]
        await self.cog._finish_expired()
        self.assertEqual(self.channel.send.await_count, 2)
        self.assertEqual(self.pending(), 0)

    async def test_ended_by_hand_is_retried_at_once(self):
        self.cog.create_giveaway(GUILD, 5, 7, "prize", time.time() + 99999, 1)
        self.channel.send.side_effect = _Http(500)
        with self.assertRaises(_Http):
            await self.cog._finish_giveaway(self.cog.get_active_giveaway_by_message(7))
        self.assertEqual(self.pending(), 1)

    async def test_waits_for_a_server_in_outage(self):
        self.giveaway()
        self.guild.unavailable = True
        await self.cog._finish_expired()
        self.assertEqual(self.pending(), 1)


class TestSocialAlerts(_Case):
    module = "cogs.socialalerts"

    async def test_unsent_items_are_announced_next_time(self):
        from cogs.socialalerts import cmdsocialalerts
        cog = cmdsocialalerts(self.bot, self.db)
        cog.build_embed = lambda feed, item: item.uid
        feed_id = cog.add_feed(GUILD, "reddit", "x", 5, "x")
        cog.update_feed(feed_id, last_uid="a")
        cog.fetch_items = AsyncMock(return_value=[types.SimpleNamespace(uid=u) for u in "cba"])
        self.channel.send.side_effect = [None, _Http(503)]
        self.assertEqual(await cog.poll_feed(cog.get_feed(feed_id)), 1)
        self.assertEqual(cog.get_feed(feed_id)["last_uid"], "b")
        self.channel.send.side_effect = None
        self.assertEqual(await cog.poll_feed(cog.get_feed(feed_id)), 1)
        self.assertEqual([c.kwargs["embed"] for c in self.channel.send.call_args_list],
                         ["b", "c", "c"])
        self.channel.send.side_effect = _Http(403)
        cog.update_feed(feed_id, last_uid="a")
        await cog.poll_feed(cog.get_feed(feed_id))
        self.assertEqual(cog.get_feed(feed_id)["last_uid"], "c")


class TestEpisodes(_Case):
    module = "cogs.Notifrss"

    async def test_unsent_episode_is_sent_next_time(self):
        from cogs.Notifrss import cmdrss
        cog = cmdrss(self.bot, self.db)
        cog._get_next_episode = AsyncMock(return_value=None)
        cog.list_notifications = MagicMock(return_value=[{
            "id": 1, "user_id": 9, "show_name": "Show", "season": 1, "number": 2,
            "airdate": datetime.date.today().isoformat()}])
        self.user.send.side_effect = _Http(503)
        await cog.check_notifications()
        cog.list_notifications.return_value = []
        self.user.send.side_effect = None
        await cog.check_notifications()
        self.assertEqual(self.user.send.await_count, 2)
        self.assertIn("Show", self.user.send.call_args.args[0])
        await cog.check_notifications()
        self.assertEqual(self.user.send.await_count, 2)

    async def test_a_long_backlog_is_split_and_only_the_rest_is_kept(self):
        from cogs.Notifrss import MESSAGE_LIMIT, cmdrss
        cog = cmdrss(self.bot, self.db)
        cog.list_notifications = MagicMock(return_value=[])
        lines = [f"{n:03}" + "x" * 97 for n in range(50)]
        cog._unsent = {9: list(lines)}
        self.user.send.side_effect = [None, _Http(503)]
        await cog.check_notifications()
        self.user.send.side_effect = None
        await cog.check_notifications()
        texts = [call.args[0] for call in self.user.send.call_args_list]
        self.assertTrue(all(len(text) <= MESSAGE_LIMIT for text in texts))
        del texts[1]  # the refused attempt
        self.assertEqual("\n".join(texts).split("\n"), lines)


if __name__ == "__main__":
    unittest.main()

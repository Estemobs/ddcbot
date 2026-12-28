import sys
import types
import unittest
from datetime import date, timedelta
from unittest.mock import AsyncMock, MagicMock, patch


def _install_discord_stubs():
    if "discord" in sys.modules:
        return

    discord_module = types.ModuleType("discord")

    class _FakeIntents:
        @staticmethod
        def all():
            return object()

    class _FakeColour:
        @staticmethod
        def green():
            return object()

        @staticmethod
        def red():
            return object()

    class _FakeEmbed:
        def __init__(self, *args, **kwargs):
            self.colour = None

        def add_field(self, *args, **kwargs):
            return None

    discord_module.Intents = _FakeIntents
    discord_module.Colour = _FakeColour
    discord_module.Embed = _FakeEmbed
    discord_module.File = object
    discord_module.DiscordException = Exception

    ext_module = types.ModuleType("discord.ext")
    commands_module = types.ModuleType("discord.ext.commands")

    class _FakeCog:
        @classmethod
        def listener(cls):
            def decorator(func):
                return func

            return decorator

    def _command(*args, **kwargs):
        def decorator(func):
            return func

        return decorator

    commands_module.Cog = _FakeCog
    commands_module.command = _command
    ext_module.commands = commands_module

    sys.modules["discord"] = discord_module
    sys.modules["discord.ext"] = ext_module
    sys.modules["discord.ext.commands"] = commands_module


_install_discord_stubs()

from data.db import Database  # noqa: E402
from cogs.Notifrss import cmdrss  # noqa: E402


def _make_cog():
    bot = MagicMock()
    bot.fetch_user = AsyncMock()
    db = Database(path=":memory:")
    return cmdrss(bot, db)


class TestNotifRssHelpers(unittest.TestCase):
    def test_delete_user_notifications_for_show_removes_every_matching_entry(self):
        cog = _make_cog()
        cog.add_notification("The Boys", 5, 1, "2026-05-20T00:00:00", 1)
        cog.add_notification("The Boys", 5, 2, "2026-05-27T00:00:00", 1)
        cog.add_notification("Another Show", 1, 1, "2026-05-20T00:00:00", 1)
        cog.add_notification("The Boys", 5, 1, "2026-05-20T00:00:00", 2)

        cog.delete_user_notifications_for_show(1, "The Boys")

        remaining = cog.list_notifications()
        self.assertEqual(len(remaining), 2)
        remaining_keys = sorted((n["show_name"], n["user_id"]) for n in remaining)
        self.assertEqual(remaining_keys, [("Another Show", 1), ("The Boys", 2)])


class TestNotifRssCheckNotifications(unittest.IsolatedAsyncioTestCase):
    async def test_check_notifications_advances_to_next_unreleased_episode(self):
        cog = _make_cog()
        cog.add_notification("The Boys", 5, 1, "2020-01-01T00:00:00", 123)
        cog._get_next_episode = AsyncMock(
            return_value={
                "show_name": "The Boys",
                "season": 5,
                "number": 9,
                "airdate": "2026-06-01",
                "user_id": 123,
            }
        )

        user = MagicMock()
        user.send = AsyncMock()
        cog.bot.fetch_user = AsyncMock(return_value=user)

        await cog.check_notifications()

        yesterday = date.today() - timedelta(days=1)
        cog._get_next_episode.assert_awaited_once_with("The Boys", 123, after_date=yesterday)
        remaining = cog.list_notifications()
        self.assertEqual(len(remaining), 1)
        self.assertEqual(remaining[0]["season"], 5)
        self.assertEqual(remaining[0]["number"], 9)
        self.assertEqual(remaining[0]["airdate"], "2026-06-01")
        user.send.assert_not_awaited()

    async def test_episode_of_the_day_is_announced_once(self):
        cog = _make_cog()
        today = date.today()
        user = MagicMock(send=AsyncMock())
        cog.bot.fetch_user = AsyncMock(return_value=user)
        cog.add_notification("Tom & Jerry", 1, 1, today.isoformat(), 123)
        episodes = [
            {"season": 1, "number": 1, "airdate": today.isoformat()},
            {"season": 1, "number": 2, "airdate": (today + timedelta(days=7)).isoformat()},
        ]
        with patch("cogs.Notifrss.get_json", AsyncMock(return_value={"_embedded": {"episodes": episodes}})) as get:
            await cog.check_notifications()
            await cog.check_notifications()
        self.assertIn("q=Tom%20%26%20Jerry&", get.await_args.args[0])
        user.send.assert_awaited_once()
        self.assertEqual([n["number"] for n in cog.list_notifications()], [2])

    async def test_tvmaze_outage_keeps_the_subscription(self):
        cog = _make_cog()
        user = MagicMock(send=AsyncMock())
        cog.bot.fetch_user = AsyncMock(return_value=user)
        cog.add_notification("The Boys", 5, 1, date.today().isoformat(), 123)
        with patch("cogs.Notifrss.get_json", AsyncMock(side_effect=OSError("down"))):
            await cog.check_notifications()
        self.assertEqual(len(cog.list_notifications()), 1)
        user.send.assert_not_awaited()

    async def test_episode_missed_during_an_outage_is_announced_the_day_after(self):
        cog = _make_cog()
        user = MagicMock(send=AsyncMock())
        cog.bot.fetch_user = AsyncMock(return_value=user)
        cog.add_notification("The Boys", 5, 1, (date.today() - timedelta(days=1)).isoformat(), 123)
        with patch("cogs.Notifrss.get_json", AsyncMock(return_value={"_embedded": {"episodes": []}})):
            await cog.check_notifications()
            await cog.check_notifications()
        user.send.assert_awaited_once()


if __name__ == "__main__":
    unittest.main()

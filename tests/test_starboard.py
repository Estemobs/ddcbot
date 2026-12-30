import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import conftest  # noqa: F401

import asyncio
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

from cogs.starboard import cmdstarboard, count_stars
from data.db import Database

GUILD = 1
BOARD = 50
SOURCE = 60


def _reaction(emoji, count, me=False):
    return SimpleNamespace(emoji=emoji, count=count, me=me)


def _message(stars, emoji="⭐", bot=False, pinned=False, msg_id=1000):
    guild = MagicMock()
    guild.id = GUILD
    board = MagicMock()
    board.id = BOARD
    forwarded = MagicMock()
    forwarded.id = 9000
    forwarded.edit = AsyncMock()
    forwarded.delete = AsyncMock()
    board.send = AsyncMock(return_value=forwarded)
    board.fetch_message = AsyncMock(return_value=forwarded)
    guild.get_channel = MagicMock(side_effect=lambda cid: board if cid == BOARD else None)
    author = MagicMock()
    author.bot = bot
    author.display_name = "Alice"
    msg = MagicMock()
    msg.id = msg_id
    msg.guild = guild
    msg.author = author
    msg.pinned = pinned
    msg.content = "A great message"
    msg.attachments = []
    msg.created_at = None
    msg.jump_url = "https://discord.com/channels/1/60/1000"
    msg.channel = SimpleNamespace(id=SOURCE, name="general")
    msg.reactions = [_reaction(emoji, stars)]
    return msg, board, forwarded


class TestStarboard(unittest.TestCase):
    def setUp(self):
        self.db = Database(path=":memory:")
        self.bot = MagicMock()
        self.cog = cmdstarboard(self.bot, self.db)

    def run_async(self, coro):
        return asyncio.run(coro)

    def test_count_stars_ignores_the_bot_reaction(self):
        msg = SimpleNamespace(reactions=[_reaction("⭐", 4, me=True), _reaction("👍", 9)])
        self.assertEqual(count_stars(msg, "⭐"), 3)
        self.assertEqual(count_stars(msg, "🌟"), 0)

    def test_partial_update_keeps_the_other_fields(self):
        self.cog.update_starboard_config(GUILD, channel_id=BOARD, min_stars=3)
        self.cog.update_starboard_config(GUILD, emoji="⭐")
        cfg = self.cog.get_starboard_config(GUILD)
        self.assertEqual((cfg["channel_id"], cfg["min_stars"], cfg["emoji"]), (BOARD, 3, "⭐"))

    def test_unknown_field_is_refused(self):
        with self.assertRaises(ValueError):
            self.cog.update_starboard_config(GUILD, inconnu=1)

    def test_reaching_the_threshold_posts_then_updates(self):
        self.cog.update_starboard_config(GUILD, channel_id=BOARD, emoji="⭐", min_stars=2)
        cfg = self.cog.get_starboard_config(GUILD)

        msg, board, forwarded = _message(stars=1)
        self.run_async(self.cog.sync_message(msg, cfg))
        board.send.assert_not_called()

        msg, board, forwarded = _message(stars=2)
        self.run_async(self.cog.sync_message(msg, cfg))
        board.send.assert_awaited_once()
        self.assertEqual(self.cog.get_entry(GUILD, msg.id)["forwarded_message_id"], 9000)

        msg, board, forwarded = _message(stars=3)
        self.run_async(self.cog.sync_message(msg, cfg))
        board.send.assert_not_called()
        forwarded.edit.assert_awaited_once()
        self.assertEqual(self.cog.get_entry(GUILD, msg.id)["stars"], 3)

    def test_simultaneous_reactions_post_only_once(self):
        self.cog.update_starboard_config(GUILD, channel_id=BOARD, emoji="⭐", min_stars=2)
        cfg = self.cog.get_starboard_config(GUILD)
        msg, board, forwarded = _message(stars=2)

        async def slow_send(**kwargs):
            await asyncio.sleep(0.01)
            return forwarded
        board.send = AsyncMock(side_effect=slow_send)

        async def both():
            await asyncio.gather(self.cog.sync_message(msg, cfg), self.cog.sync_message(msg, cfg))
        self.run_async(both())
        board.send.assert_awaited_once()
        forwarded.edit.assert_awaited_once()
        self.assertEqual(self.cog._sync_locks, {})

    def test_transient_http_error_does_not_repost(self):
        from unittest.mock import patch

        import cogs.starboard as sb

        # The conftest stub does not provide real exception classes.
        not_found = type("NotFound", (Exception,), {})
        http_error = type("HTTPException", (Exception,), {})
        with patch.object(sb.discord, "NotFound", not_found), \
                patch.object(sb.discord, "HTTPException", http_error):
            self._check_transient_error(http_error)

    def _check_transient_error(self, http_error):
        self.cog.update_starboard_config(GUILD, channel_id=BOARD, emoji="⭐", min_stars=2)
        cfg = self.cog.get_starboard_config(GUILD)
        msg, board, _ = _message(stars=2)
        self.run_async(self.cog.sync_message(msg, cfg))
        msg, board, _ = _message(stars=3)
        board.fetch_message = AsyncMock(side_effect=http_error("503"))
        with self.assertRaises(http_error):
            self.run_async(self.cog.sync_message(msg, cfg))
        board.send.assert_not_called()

    def test_falling_below_the_threshold_removes_the_entry(self):
        self.cog.update_starboard_config(GUILD, channel_id=BOARD, emoji="⭐", min_stars=2)
        cfg = self.cog.get_starboard_config(GUILD)
        self.cog.save_entry(GUILD, 1000, 2, 9000)
        msg, board, forwarded = _message(stars=1)
        self.run_async(self.cog.sync_message(msg, cfg))
        forwarded.delete.assert_awaited_once()
        self.assertIsNone(self.cog.get_entry(GUILD, 1000))

    def test_bot_and_pinned_messages_are_excluded_by_default(self):
        self.cog.update_starboard_config(GUILD, channel_id=BOARD, emoji="⭐", min_stars=1)
        cfg = self.cog.get_starboard_config(GUILD)
        for kwargs in ({"bot": True}, {"pinned": True}):
            msg, board, _ = _message(stars=5, **kwargs)
            self.run_async(self.cog.sync_message(msg, cfg))
            board.send.assert_not_called()

    def test_reaction_with_another_emoji_is_ignored(self):
        self.cog.update_starboard_config(GUILD, channel_id=BOARD, emoji="⭐", min_stars=1)
        self.bot.user.id = 999
        payload = SimpleNamespace(guild_id=GUILD, user_id=1, emoji="🌟", channel_id=SOURCE, message_id=1000)
        self.run_async(self.cog._handle_reaction(payload))
        self.bot.get_guild.assert_not_called()


if __name__ == "__main__":
    unittest.main()

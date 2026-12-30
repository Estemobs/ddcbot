"""Reaction roles and the starboard keep working when an emoji is renamed."""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import conftest  # noqa: F401

import types
import unittest
from unittest.mock import AsyncMock, MagicMock

from cogs.reactroles import cmdreactroles
from cogs.starboard import count_stars
from data.db import Database
from emoji_utils import emoji_key

GUILD, MESSAGE = 111, 7


class TestEmojiKey(unittest.TestCase):
    def test_same_emoji(self):
        self.assertEqual(emoji_key("<:old:123>"), emoji_key("<a:new:123>"))
        self.assertEqual(emoji_key("❤"), emoji_key("❤\ufe0f"))

    def test_different_emojis(self):
        self.assertNotEqual(emoji_key("<:same:123>"), emoji_key("<:same:124>"))
        self.assertNotEqual(emoji_key("⭐"), emoji_key("🌟"))


class TestReactionRoles(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.member = MagicMock(roles=[], add_roles=AsyncMock(), remove_roles=AsyncMock())
        self.guild = MagicMock()
        self.guild.get_member.return_value = self.member
        bot = MagicMock()
        bot.get_guild.return_value = self.guild
        self.cog = cmdreactroles(bot, Database(path=":memory:"))
        self.cog.add_binding(GUILD, 5, MESSAGE, "<:old:123>", 42)

    async def test_role_given_and_removed_after_a_rename(self):
        payload = types.SimpleNamespace(
            user_id=9, guild_id=GUILD, message_id=MESSAGE, emoji="<:new:123>")
        await self.cog.on_raw_reaction_add(payload)
        self.member.add_roles.assert_awaited_once()
        self.member.roles.append(self.guild.get_role.return_value)
        await self.cog.on_raw_reaction_remove(payload)
        self.member.remove_roles.assert_awaited_once()

    def test_linking_again_replaces_the_former_name(self):
        self.cog.add_binding(GUILD, 5, MESSAGE, "<:new:123>", 43)
        self.assertEqual([(r["emoji"], r["role_id"]) for r in self.cog.list_bindings(GUILD)],
                         [("<:new:123>", 43)])

    def test_unlinking_with_the_new_name(self):
        self.assertFalse(self.cog.remove_binding(GUILD, MESSAGE, "<:old:999>"))
        self.assertTrue(self.cog.remove_binding(GUILD, MESSAGE, "<:new:123>"))
        self.assertEqual(self.cog.list_bindings(GUILD), [])

    def test_duplicates_saved_before_this_rule(self):
        self.cog.db.execute(
            "INSERT INTO reaction_roles (guild_id, channel_id, message_id, emoji, role_id) "
            "VALUES (?, 5, ?, '<:new:123>', 43)", (GUILD, MESSAGE))
        self.assertEqual(self.cog.get_binding(GUILD, MESSAGE, "<:newer:123>")["role_id"], 43)
        self.assertTrue(self.cog.remove_binding(GUILD, MESSAGE, "<:newer:123>"))
        self.assertEqual(self.cog.list_bindings(GUILD), [])


class TestStarboard(unittest.TestCase):
    def test_stars_counted_after_a_rename(self):
        message = MagicMock(reactions=[MagicMock(emoji="<:new:123>", count=4, me=False)])
        self.assertEqual(count_stars(message, "<:old:123>"), 4)


if __name__ == "__main__":
    unittest.main()

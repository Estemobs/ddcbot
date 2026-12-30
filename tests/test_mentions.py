import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import conftest  # noqa: F401

import types
import unittest
from unittest.mock import AsyncMock, MagicMock, patch

from data.db import Database

GUILD = 111


class TestMentions(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        patcher = patch("mentions.discord.AllowedMentions", types.SimpleNamespace)
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_only_what_the_template_contains(self):
        from mentions import asked_by
        for template, everyone, roles in (
            (None, False, False), ("Hi {name}", False, False), ("@here", True, False),
            ("@everyone <@&5>", True, True), ("<@5>", False, False),
        ):
            allowed = asked_by(template)
            self.assertEqual((allowed.everyone, allowed.roles), (everyone, roles), template)

    async def _welcome(self, template):
        from cogs.guild_settings import cmdguildsettings
        cog = cmdguildsettings(MagicMock(), Database(path=":memory:"))
        cog.get_settings = lambda _: {
            "welcome_enabled": True, "welcome_channel_id": 1, "welcome_message": template,
        }
        member = MagicMock(bot=False, mention="<@9>")
        member.guild.id = GUILD
        member.guild.name = "@everyone"
        channel = member.guild.get_channel.return_value
        channel.send = AsyncMock()
        await cog.on_member_join(member)
        return channel.send.await_args.kwargs["allowed_mentions"]

    async def test_a_replaced_name_cannot_ping(self):
        self.assertFalse((await self._welcome("Hi {user}, this is {server}")).everyone)
        self.assertTrue((await self._welcome("@everyone say hi to {user}")).everyone)


if __name__ == "__main__":
    unittest.main()

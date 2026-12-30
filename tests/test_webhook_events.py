import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import conftest  # noqa: F401

import unittest
from unittest.mock import AsyncMock, MagicMock, patch

from cogs import webhooks
from cogs.webhooks import DEFAULT_WEBHOOK_EVENTS, MAX_QUOTE, cmdwebhooks, quote
from data.db import Database

GUILD = 111


class TestWebhookEvents(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        # Missing from the discord stub
        patcher = patch.object(webhooks.discord, "AuditLogAction", MagicMock(kick="kick"), create=True)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.cog = cmdwebhooks(MagicMock(), Database(path=":memory:"))
        self.cog.send_webhook = AsyncMock(return_value=True)
        self.guild = MagicMock(id=GUILD)

    def _message(self, content="hello", bot=False):
        message = MagicMock(guild=self.guild, content=content)
        message.author.bot = bot
        return message

    def _calls(self):
        """One listener call per event that used to be ignored."""
        thing = MagicMock(guild=self.guild)
        return {
            "member_warn": lambda: self.cog.on_member_warn(thing, "mod", "spam"),
            "member_kick": lambda: self.cog.on_audit_log_entry_create(
                MagicMock(guild=self.guild, action="kick", reason=None)),
            "message_delete": lambda: self.cog.on_message_delete(self._message()),
            "message_edit": lambda: self.cog.on_message_edit(self._message("a"), self._message("b")),
            "channel_create": lambda: self.cog.on_guild_channel_create(thing),
            "channel_delete": lambda: self.cog.on_guild_channel_delete(thing),
            "role_create": lambda: self.cog.on_guild_role_create(thing),
            "role_delete": lambda: self.cog.on_guild_role_delete(thing),
        }

    async def test_each_event_follows_its_switch(self):
        for event, call in self._calls().items():
            for enabled in (True, False):
                with self.subTest(event=event, enabled=enabled):
                    events = {**dict.fromkeys(DEFAULT_WEBHOOK_EVENTS, not enabled), event: enabled}
                    self.cog.save_config(GUILD, events_json=events)
                    self.cog.send_webhook.reset_mock()
                    await call()
                    self.assertEqual(self.cog.send_webhook.await_count, int(enabled))

    async def test_kicked_member_known_only_by_id(self):
        entry = MagicMock(guild=self.guild, action="kick", target=MagicMock(spec=["id"], id=42), reason=None)
        with patch.object(webhooks.discord, "Embed") as embed:
            await self.cog.on_audit_log_entry_create(entry)
        self.assertIn("<@42>", embed.call_args.kwargs["description"])

    async def test_noise_is_ignored(self):
        self.cog.save_config(GUILD, events_json=dict.fromkeys(DEFAULT_WEBHOOK_EVENTS, True))
        private = self._message()
        private.guild = None
        await self.cog.on_message_delete(private)
        await self.cog.on_message_delete(self._message(bot=True))
        await self.cog.on_message_edit(self._message("same"), self._message("same"))
        await self.cog.on_audit_log_entry_create(MagicMock(guild=self.guild, action="ban"))
        self.cog.send_webhook.assert_not_awaited()

    def test_long_messages_fit_in_a_field(self):
        self.assertLessEqual(len(quote("x" * 4000)), MAX_QUOTE + 1)
        self.assertTrue(quote(""))


if __name__ == "__main__":
    unittest.main()

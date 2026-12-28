import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import conftest  # noqa: F401

import unittest
from unittest.mock import AsyncMock, MagicMock, patch

from cogs.tempvoice import cmdtempvoice
from cogs.tickets import cmdtickets
from data.db import Database

GUILD = 111
HUB = 5
CREATED = 6


class _Refused(Exception):
    """Stands for discord.HTTPException, which the stub does not define as a class."""


def _channel(channel_id, members=()):
    return MagicMock(id=channel_id, members=list(members),
                     voice_states=dict.fromkeys(members), delete=AsyncMock())


class TestTempVoice(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        for name in ("Forbidden", "HTTPException"):
            patcher = patch(f"cogs.tempvoice.discord.{name}", _Refused, create=True)
            patcher.start()
            self.addCleanup(patcher.stop)
        patcher = patch("cogs.tempvoice.discord.NotFound", type("NotFound", (_Refused,), {}))
        patcher.start()
        self.addCleanup(patcher.stop)
        self.cog = cmdtempvoice(MagicMock(), Database(path=":memory:"))
        self.cog.set_config(GUILD, enabled=1, hub_channel_id=HUB)
        self.created = _channel(CREATED)
        self.member = MagicMock(bot=False, id=9, display_name="Ana", move_to=AsyncMock())
        self.member.guild.id = GUILD
        self.member.guild.create_voice_channel = AsyncMock(return_value=self.created)

    async def enter_hub(self):
        await self.cog.on_voice_state_update(
            self.member, MagicMock(channel=None), MagicMock(channel=_channel(HUB))
        )

    async def test_channel_is_kept_when_the_member_is_moved(self):
        await self.enter_hub()
        self.assertEqual(self.cog.owner_of(CREATED), 9)
        self.created.delete.assert_not_awaited()

    async def test_channel_is_deleted_when_the_member_left_meanwhile(self):
        self.member.move_to.side_effect = _Refused()
        await self.enter_hub()
        self.created.delete.assert_awaited_once()
        self.assertFalse(self.cog.is_temp(CREATED))

    async def test_startup_deletes_only_empty_registered_channels(self):
        empty, busy, other = _channel(1), _channel(2, ["someone"]), _channel(4)
        channels = {1: empty, 2: busy, 4: other}
        guild = MagicMock(id=GUILD, unavailable=False, get_channel=channels.get)
        self.cog.bot.guilds = [guild]
        for channel_id in (1, 2, 3):
            self.cog.register(channel_id, GUILD, 9)
        await self.cog.on_ready()
        empty.delete.assert_awaited_once()
        busy.delete.assert_not_awaited()
        other.delete.assert_not_awaited()
        self.assertEqual([c["channel_id"] for c in self.cog.list_channels(GUILD)], [2])

    async def test_a_failed_deletion_is_tried_again_at_the_next_start(self):
        channel = _channel(1)
        channel.delete.side_effect = _Refused()
        self.cog.bot.guilds = [MagicMock(id=GUILD, unavailable=False, get_channel=lambda _: channel)]
        self.cog.register(1, GUILD, 9)
        await self.cog.on_ready()
        self.assertTrue(self.cog.is_temp(1))

    async def test_an_unavailable_server_keeps_its_records(self):
        self.cog.bot.guilds = [MagicMock(id=GUILD, unavailable=True, get_channel=lambda _: None)]
        self.cog.register(1, GUILD, 9)
        await self.cog.on_ready()
        self.assertTrue(self.cog.is_temp(1))


class TestTicketDeletedByHand(unittest.IsolatedAsyncioTestCase):
    async def test_it_no_longer_counts_as_open(self):
        cog = cmdtickets(MagicMock(), Database(path=":memory:"))
        cog.create_ticket_record(GUILD, 9, 1)
        cog.create_ticket_record(GUILD, 9, 2)
        await cog.on_guild_channel_delete(MagicMock(id=1))
        self.assertEqual(cog.get_open_count(GUILD, 9), 1)


if __name__ == "__main__":
    unittest.main()

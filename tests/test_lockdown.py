import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import conftest  # noqa: F401

import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

from cogs.lockdown import cmdlockdown
from data.db import Database

GUILD = 111


class _Refused(Exception):
    """Stands for discord.HTTPException, which the stub does not define as a class."""


class _Channel:
    """Text channel that remembers @everyone's send_messages overwrite."""

    def __init__(self, channel_id, guild, value):
        self.id, self.guild, self.value = channel_id, guild, value
        self.name = self.mention = f"c{channel_id}"
        self.refuses = False

    def overwrites_for(self, _role):
        return SimpleNamespace(send_messages=self.value)

    async def set_permissions(self, _role, overwrite, reason):
        if self.refuses:
            raise _Refused()
        self.value = overwrite.send_messages


class TestLockdownRestore(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        for name in ("Forbidden", "HTTPException"):
            patcher = patch(f"cogs.lockdown.discord.errors.{name}", _Refused, create=True)
            patcher.start()
            self.addCleanup(patcher.stop)
        self.cog = cmdlockdown(MagicMock(), Database(path=":memory:"))
        self.guild = MagicMock(id=GUILD)
        self.open, self.read_only, self.allowed = (
            _Channel(i, self.guild, value) for i, value in ((1, None), (2, False), (3, True))
        )
        self.channels = [self.open, self.read_only, self.allowed]
        self.guild.text_channels = self.channels
        self.ctx = MagicMock(guild=self.guild, send=AsyncMock())

    def values(self):
        return [c.value for c in self.channels]

    async def test_unlock_restores_each_channel(self):
        await self.cog.lockdown(self.ctx)
        self.assertEqual(self.values(), [False] * 3)
        await self.cog.unlockdown(self.ctx)
        self.assertEqual(self.values(), [None, False, True])

    async def test_locking_twice_keeps_the_first_state(self):
        await self.cog.lockdown(self.ctx)
        await self.cog.lockdown(self.ctx)
        await self.cog.unlockdown(self.ctx)
        self.assertEqual(self.values(), [None, False, True])

    async def test_unlock_leaves_channels_it_did_not_lock(self):
        await self.cog.unlockdown(self.ctx)
        self.assertEqual(self.values(), [None, False, True])

    async def test_channel_unlocked_by_hand_records_its_new_state(self):
        await self.cog.lockdownchannel(self.ctx, self.open)
        self.open.value = True
        await self.cog.lockdownchannel(self.ctx, self.open)
        await self.cog.unlockdownchannel(self.ctx, self.open)
        self.assertIs(self.open.value, True)

    async def test_mass_join_lock_can_be_undone(self):
        self.cog.save_config(GUILD, auto_lockon_mass_join=True, mass_join_threshold=1)
        await self.cog.on_member_join(MagicMock(guild=self.guild))
        self.assertEqual(self.values(), [False] * 3)
        await self.cog.unlockdown(self.ctx)
        self.assertEqual(self.values(), [None, False, True])

    async def test_refused_lock_is_reported_and_not_recorded(self):
        self.open.refuses = True
        await self.cog.lockdownchannel(self.ctx, self.open)
        self.assertIn("❌", self.ctx.send.await_args.args[0])
        self.assertFalse(self.cog._is_locked(1))

    async def test_refused_unlock_can_be_tried_again(self):
        await self.cog.lockdown(self.ctx)
        self.open.refuses = True
        await self.cog.unlockdown(self.ctx)
        self.assertIn("❌", self.ctx.send.await_args.args[0])
        self.open.refuses = False
        await self.cog.unlockdown(self.ctx)
        self.assertEqual(self.values(), [None, False, True])

    async def test_single_unlock_without_record_goes_back_to_inherited(self):
        await self.cog.unlockdownchannel(self.ctx, self.read_only)
        self.assertIsNone(self.read_only.value)


if __name__ == "__main__":
    unittest.main()

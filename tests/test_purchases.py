import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import conftest  # noqa: F401

import asyncio
import time
import unittest
from unittest.mock import AsyncMock, MagicMock, patch

from casino_engine import CasinoEngine
from cogs.achievements import cmdachievements
from cogs.boutique import cmdboutique
from cogs.income import cmdincome
from cogs.jeu import cmdjeu
from cogs.work import cmdwork
from data.db import Database
from embed_utils import FIELD_LIMIT, chunk_lines

GUILD, OTHER = 111, 222
PLAYER = 9


class _Forbidden(Exception):
    """Stands for discord.Forbidden, which the stub does not define as a class."""


def _ctx(guild_id=GUILD):
    ctx = MagicMock(send=AsyncMock())
    ctx.guild.id = guild_id
    ctx.author.id = PLAYER
    ctx.author.roles = []
    ctx.author.add_roles = AsyncMock()
    return ctx


class TestBuyRole(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        patcher = patch("cogs.boutique.discord.Forbidden", _Forbidden, create=True)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.cog = cmdboutique(MagicMock(), Database(path=":memory:"))
        self.cog.shop.create_item(GUILD, "vip", "VIP", "role", "42", 100)
        self.cog.add_balance(PLAYER, 150)
        self.ctx = _ctx()

    def units(self):
        return self.cog.shop.sales_stats(GUILD, "vip")["units"]

    async def test_role_is_paid_once_delivered(self):
        await self.cog.buy(self.ctx, "vip")
        self.assertEqual((self.cog.get_balance(PLAYER), self.units()), (50, 1))

    async def test_refused_role_is_refunded(self):
        for error in (_Forbidden(), OSError()):
            self.ctx.author.add_roles.side_effect = error
            await self.cog.buy(self.ctx, "vip")
            self.assertEqual((self.cog.get_balance(PLAYER), self.units()), (150, 0))

    async def test_two_purchases_at_once_cannot_overspend(self):
        async def slow(*_, **__):
            await asyncio.sleep(0.01)
        self.ctx.author.add_roles.side_effect = slow
        await asyncio.gather(self.cog.buy(self.ctx, "vip"), self.cog.buy(self.ctx, "vip"))
        self.assertEqual((self.cog.get_balance(PLAYER), self.units()), (50, 1))

    async def test_money_is_reserved_while_discord_answers(self):
        seen = []

        async def look(*_, **__):
            seen.append(self.cog.get_balance(PLAYER))
        self.ctx.author.add_roles.side_effect = look
        await self.cog.buy(self.ctx, "vip")
        self.assertEqual(seen, [50])


class TestCasino(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.db = Database(path=":memory:")
        self.cog = cmdjeu(MagicMock(), self.db)
        self.engine = CasinoEngine(self.db)

    async def test_lot_of_another_server_cannot_be_deleted(self):
        game = self.engine.create_game(OTHER, "theirs", display_name="Theirs", price=1)
        self.engine.add_lot(game, "money", "5")
        lot = self.engine.list_lots(game)[0]["id"]
        await self.cog.rmlot(_ctx(GUILD), lot)
        self.assertEqual(len(self.engine.list_lots(game)), 1)
        await self.cog.rmlot(_ctx(OTHER), lot)
        self.assertEqual(self.engine.list_lots(game), [])

    async def test_quest_is_not_paid_again_when_its_message_fails(self):
        quest = {"id": 1, "name": "q", "goal": 1, "reward_kind": "money", "reward_value": "10"}
        ctx = _ctx()
        ctx.send.side_effect = OSError()
        self.engine.create_quest(GUILD, "q", 1, "money", "10")
        quest["id"] = self.engine.list_quests(GUILD)[0]["id"]
        with patch.object(self.cog.engine, "claimable_quests", return_value=[(quest, 2, 2)]):
            with self.assertRaises(OSError):
                await self.cog._settle_quests(ctx, self.engine.get_style(GUILD))
        self.assertEqual(self.engine.claimed_count(quest["id"], PLAYER), 1)


class TestEarnings(unittest.IsolatedAsyncioTestCase):
    async def test_first_income_does_not_need_an_account(self):
        cog = cmdincome(MagicMock(), Database(path=":memory:"))
        cog.add_role_income(42, "VIP", 30, 3600)
        ctx = _ctx()
        role = ctx.guild.get_role.return_value
        ctx.author.roles = [role]
        await cog.collect_income(ctx)
        self.assertEqual(cog.get_balance(PLAYER), 30)

    async def test_work_without_bonus_tiers(self):
        cog = cmdwork(MagicMock(), Database(path=":memory:"))
        cog.set_work_settings(GUILD, 10, 11, 0, 3600, [])
        cog.record_work(GUILD, PLAYER, 0)
        await cog.work(_ctx())
        self.assertIn(cog.get_balance(PLAYER), (10, 11))

    async def test_short_wait_is_not_shown_as_zero_hours(self):
        cog = cmdwork(MagicMock(), Database(path=":memory:"))
        cog.set_work_settings(GUILD, 10, 11, 1, 3600, [0])
        cog.record_work(GUILD, PLAYER, time.time() - 3000)
        ctx = _ctx()
        await cog.work(ctx)
        self.assertIn("min", ctx.send.await_args.args[0])


class TestVoiceTime(unittest.IsolatedAsyncioTestCase):
    async def test_members_already_in_voice_at_startup_are_counted(self):
        cog = cmdachievements(MagicMock(), Database(path=":memory:"))
        guild = MagicMock(id=GUILD)
        guild.voice_channels = [MagicMock(members=[MagicMock(id=1, bot=False),
                                                   MagicMock(id=2, bot=True)])]
        cog.bot.guilds = [guild]
        await cog.on_ready()
        self.assertEqual(list(cog._voice_since), [(GUILD, 1)])


class TestChunkLines(unittest.TestCase):
    def test_long_lists_are_split_without_losing_a_line(self):
        lines = [f"line {i} " + "x" * 90 for i in range(30)]
        chunks = chunk_lines(lines)
        self.assertGreater(len(chunks), 1)
        self.assertTrue(all(len(c) <= FIELD_LIMIT for c in chunks))
        self.assertEqual("\n".join(chunks).split("\n"), lines)


if __name__ == "__main__":
    unittest.main()

import asyncio
import unittest
from datetime import datetime, timezone
from unittest.mock import AsyncMock, MagicMock, patch

from data.db import Database
from cogs.invitations import cmdinvitations


def _make_cog():
    bot = MagicMock()
    db = Database(path=":memory:")
    return cmdinvitations(bot, db)


class TestInvitationsDB(unittest.TestCase):
    def setUp(self):
        self.cog = _make_cog()

    def test_stats_default_to_zero(self):
        self.assertEqual(self.cog.get_stats(1, 100), {"invited": 0, "left": 0})

    def test_add_invite_roundtrip(self):
        self.cog.add_invite(1, 100)
        self.cog.add_invite(1, 100)
        self.assertEqual(self.cog.get_stats(1, 100)["invited"], 2)

    def test_stats_are_per_guild(self):
        self.cog.add_invite(1, 100)
        self.assertEqual(self.cog.get_stats(2, 100)["invited"], 0)

    def test_add_left(self):
        self.cog.add_invite(1, 100, delta=3)
        self.cog.add_left(1, 100)
        self.assertEqual(self.cog.get_stats(1, 100)["left"], 1)

    def test_top_inviters_sorted(self):
        self.cog.add_invite(1, 100)
        self.cog.add_invite(1, 200, delta=5)
        self.cog.add_invite(1, 300, delta=2)
        top = self.cog.top_inviters(1, 3)
        self.assertEqual([uid for uid, _ in top], [200, 300, 100])

    def test_top_inviters_limited(self):
        self.cog.add_invite(1, 100)
        self.cog.add_invite(1, 200)
        self.assertEqual(len(self.cog.top_inviters(1, 1)), 1)

    def test_invites_table_exists(self):
        row = self.cog.db.fetchone(
            "SELECT name FROM sqlite_master WHERE type='table' AND name = 'invites'"
        )
        self.assertIsNotNone(row)


class TestInvitationsEvents(unittest.TestCase):
    def setUp(self):
        self.cog = _make_cog()

    def test_on_member_join_credits_inviter(self):
        inviter = MagicMock()
        inviter.bot = False
        inviter.id = 100
        invite = MagicMock()
        invite.code = "abc"
        invite.uses = 2
        invite.inviter = inviter

        guild = MagicMock()
        guild.id = 1
        guild.invites = AsyncMock(return_value=[invite])

        member = MagicMock(id=500)
        member.guild = guild

        self.cog._invite_cache[1] = {"abc": 1}
        asyncio.run(self.cog.on_member_join(member))
        self.assertEqual(self.cog.get_stats(1, 100)["invited"], 1)

    def _join(self, member_id, uses):
        inviter = MagicMock(id=100, bot=False)
        invite = MagicMock(code="abc", uses=uses, inviter=inviter)
        guild = MagicMock(id=1, invites=AsyncMock(return_value=[invite]), system_channel=None)
        member = MagicMock(id=member_id, guild=guild)
        asyncio.run(self.cog.on_member_join(member))
        return member

    def test_joining_again_does_not_count(self):
        self.cog._invite_cache[1] = {"abc": 0}
        self._join(500, 1)
        self._join(500, 2)
        self.assertEqual(self.cog.get_stats(1, 100)["invited"], 1)
        self._join(501, 3)
        self.assertEqual(self.cog.get_stats(1, 100)["invited"], 2)

    def test_member_from_before_the_tracking_does_not_count(self):
        self.cog._invite_cache[1] = {"abc": 0}
        asyncio.run(self.cog.on_member_remove(MagicMock(id=500, guild=MagicMock(id=1))))
        self._join(500, 1)
        self.assertEqual(self.cog.get_stats(1, 100)["invited"], 0)

    def _single_use(self, code="once", inviter_id=100, **fields):
        invite = MagicMock(
            code=code, uses=0, max_uses=1, inviter=MagicMock(id=inviter_id, bot=False),
            guild=MagicMock(id=1), **{"expires_at": None, "max_age": 0, **fields},
        )
        asyncio.run(self.cog.on_invite_create(invite))
        return invite

    def _join_without_invites(self, member_id):
        guild = MagicMock(id=1, invites=AsyncMock(return_value=[]), system_channel=None)
        asyncio.run(self.cog.on_member_join(MagicMock(id=member_id, guild=guild)))

    def test_single_use_invite_counts_when_the_arrival_comes_first(self):
        invite = self._single_use()
        self._join_without_invites(500)
        asyncio.run(self.cog.on_invite_delete(invite))
        self._join_without_invites(501)  # must not be credited to the same invite
        self.assertEqual(self.cog.get_stats(1, 100)["invited"], 1)

    def test_single_use_invite_counts_when_the_deletion_comes_first(self):
        asyncio.run(self.cog.on_invite_delete(self._single_use()))
        self._join_without_invites(500)
        self._join_without_invites(501)
        self.assertEqual(self.cog.get_stats(1, 100)["invited"], 1)

    def test_simultaneous_arrival_by_another_invite_keeps_the_single_use_one(self):
        self.cog._invite_cache[1] = {"abc": 0}
        self._single_use("once", 200)
        self._join(500, 1)  # by "abc", while "once" has just been used by 501
        self._join(501, 1)
        self.assertEqual(self.cog.get_stats(1, 100)["invited"], 1)
        self.assertEqual(self.cog.get_stats(1, 200)["invited"], 1)

    def test_invite_deleted_long_before_the_arrival_does_not_count(self):
        with patch("cogs.invitations.time.monotonic", return_value=100.0):
            asyncio.run(self.cog.on_invite_delete(self._single_use()))
        with patch("cogs.invitations.time.monotonic", return_value=200.0):
            self._join_without_invites(500)
        self.assertEqual(self.cog.get_stats(1, 100)["invited"], 0)

    def test_expired_or_ambiguous_invites_do_not_count(self):
        past = datetime(2020, 1, 1, tzinfo=timezone.utc)
        self._single_use(expires_at=past)
        self._join_without_invites(500)
        self._single_use(created_at=past, max_age=3600)
        self._join_without_invites(502)
        self._single_use("one", 100)
        self._single_use("two", 200)
        self._join_without_invites(501)
        self.assertEqual(self.cog.top_inviters(1), [])

    def test_last_use_of_a_limited_invite_counts(self):
        invite = MagicMock(code="abc", uses=1, max_uses=2, expires_at=None, max_age=0,
                           inviter=MagicMock(id=100, bot=False))
        guild = MagicMock(id=1, invites=AsyncMock(return_value=[invite]))
        self.cog.bot.guilds = [guild]
        asyncio.run(self.cog.on_ready())
        self._join_without_invites(500)
        self.assertEqual(self.cog.get_stats(1, 100)["invited"], 1)

    def test_on_member_join_ignores_bot_inviter(self):
        inviter = MagicMock()
        inviter.bot = True
        inviter.id = 100
        invite = MagicMock()
        invite.code = "abc"
        invite.uses = 2
        invite.inviter = inviter

        guild = MagicMock()
        guild.id = 1
        guild.invites = AsyncMock(return_value=[invite])

        member = MagicMock(id=500)
        member.guild = guild

        self.cog._invite_cache[1] = {"abc": 1}
        asyncio.run(self.cog.on_member_join(member))
        self.assertEqual(self.cog.get_stats(1, 100)["invited"], 0)

    def test_on_member_join_without_cache(self):
        member = MagicMock(id=500)
        member.guild = MagicMock(id=1, invites=AsyncMock(return_value=[]))
        self.cog._invite_cache = {}
        asyncio.run(self.cog.on_member_join(member))
        self.assertEqual(self.cog.get_stats(1, 100)["invited"], 0)


if __name__ == "__main__":
    unittest.main()

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import conftest  # noqa: F401

import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

from cogs.custom import cmdcustom, split_definition
from cogs.logs_cmd import error_report
from cogs.poll import EMOJIS, POLL_DURATION, cmdpoll, result_line
from data.db import Database

GUILD = 111
OTHER_GUILD = 222
MESSAGE = 999


def _run(command, *args, **kwargs):
    """The command's function: conftest's stub leaves it bare, discord.py wraps it."""
    return getattr(command, "callback", command)(*args, **kwargs)


class _Embed(SimpleNamespace):
    def set_footer(self, **kwargs):
        self.footer = kwargs


def _ctx(message=None):
    ctx = MagicMock()
    ctx.guild.id = GUILD
    ctx.message.created_at = None
    ctx.send = AsyncMock(return_value=message)
    ctx.fetch_message = AsyncMock(return_value=message)
    return ctx


class TestPoll(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.db = Database(path=":memory:")
        self.cog = cmdpoll(MagicMock(), self.db)
        embed = patch("cogs.poll.discord.Embed", _Embed)
        embed.start()
        self.addCleanup(embed.stop)

    async def test_poll_shows_its_options_and_is_stored(self):
        message = MagicMock(id=MESSAGE, add_reaction=AsyncMock())
        ctx = _ctx(message)
        await _run(cmdpoll.poll, self.cog, ctx, poll_data='"Pizza ?" oui | non')
        description = ctx.send.await_args.kwargs["embed"].description
        self.assertIn(f"{EMOJIS[0]} oui", description)
        self.assertIn(f"{EMOJIS[1]} non", description)
        self.assertEqual(message.add_reaction.await_count, 2)
        self.assertEqual(self.cog.get_poll(GUILD, MESSAGE)["options"], ["oui", "non"])

    async def test_results_leave_out_the_bot_reaction(self):
        self.cog.create_poll(GUILD, MESSAGE, "Pizza ?", ["oui", "non"])
        message = MagicMock(reactions=[
            SimpleNamespace(emoji=EMOJIS[0], count=4, me=True),
            SimpleNamespace(emoji=EMOJIS[1], count=2, me=True),
        ])
        ctx = _ctx(message)
        await _run(cmdpoll.pollresults, self.cog, ctx, MESSAGE)
        embed = ctx.send.await_args.kwargs["embed"]
        self.assertIn("oui : 3 vote(s) (75.0%)", embed.description)
        self.assertIn("non : 1 vote(s) (25.0%)", embed.description)
        self.assertIn("En cours", embed.title)

    async def test_close_ends_only_the_polls_of_the_server(self):
        self.cog.create_poll(OTHER_GUILD, MESSAGE, "?", ["a", "b"])
        ctx = _ctx()
        await _run(cmdpoll.pollclose, self.cog, ctx, MESSAGE)
        self.assertIn("introuvable", ctx.send.await_args.args[0])
        self.assertFalse(self.cog.get_poll(OTHER_GUILD, MESSAGE)["ended"])

        self.cog.create_poll(GUILD, MESSAGE + 1, "?", ["a", "b"])
        await _run(cmdpoll.pollclose, self.cog, ctx, MESSAGE + 1)
        self.assertIn("clôturé", ctx.send.await_args.args[0])
        self.assertTrue(self.cog.get_poll(GUILD, MESSAGE + 1)["ended"])

    def test_poll_ends_after_a_day_without_any_task(self):
        self.cog.create_poll(GUILD, MESSAGE, "?", ["a", "b"])
        self.assertFalse(self.cog.get_poll(GUILD, MESSAGE)["ended"])
        self.db.execute("UPDATE polls SET created_at = created_at - ?", (POLL_DURATION,))
        self.assertTrue(self.cog.get_poll(GUILD, MESSAGE)["ended"])
        self.assertFalse(self.cog.end_poll(GUILD, MESSAGE))

    def test_bar_is_always_ten_wide(self):
        for votes, filled in ((0, 0), (1, 3), (3, 10)):
            line = result_line("x", votes, 3)
            self.assertEqual((line.count("▓"), line.count("░")), (filled, 10 - filled))
        self.assertIn("0 vote(s) (0%)", result_line("x", 0, 0))


class TestCustomCommands(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.cog = cmdcustom(MagicMock(), Database(path=":memory:"))

    def test_first_separator_wins(self):
        self.assertEqual(split_definition("site -> https://x.org/?a=b"), ("site", "https://x.org/?a=b"))
        self.assertEqual(split_definition("fleche = a -> b"), ("fleche", "a -> b"))
        self.assertIsNone(split_definition("rien"))

    async def test_edit_drops_the_documented_arrow(self):
        await _run(cmdcustom.cmdedit, self.cog, _ctx(), "regles", new_response="-> Soyez sympas")
        self.assertEqual(self.cog.get_custom_command(GUILD, "regles"), "Soyez sympas")

    async def test_empty_answer_is_refused(self):
        await _run(cmdcustom.cmdadd, self.cog, _ctx(), command_and_response="vide =")
        self.assertIsNone(self.cog.get_custom_command(GUILD, "vide"))


class TestErrorReport(unittest.TestCase):
    def test_long_traceback_fits_and_keeps_its_end(self):
        report = error_report("Erreur", "x" * 5000 + "ValueError: boum")
        self.assertLessEqual(len(report), 2000)
        self.assertTrue(report.endswith("ValueError: boum```"))
        self.assertLessEqual(len(error_report("h" * 5000, "y" * 5000)), 2000)

    def test_short_traceback_is_whole(self):
        self.assertEqual(error_report("Erreur", "court"), "Erreur\n```court```")


if __name__ == "__main__":
    unittest.main()

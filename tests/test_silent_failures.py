"""Failures that members saw as « nothing happens »."""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import conftest  # noqa: F401

import asyncio
import json
import threading
import types
import unittest
from unittest.mock import AsyncMock, MagicMock, patch

from data.db import Database

GUILD, OTHER = 111, 222


class _Refused(Exception):
    """Stands for discord.Forbidden, which the stub does not define as a class."""


def _db():
    return Database(path=":memory:")


def _ctx():
    ctx = MagicMock(send=AsyncMock())
    ctx.guild.id = GUILD
    ctx.author.id = 9
    return ctx


def _patch_errors(case, module):
    for name in ("Forbidden", "HTTPException", "NotFound"):
        patcher = patch(f"{module}.discord.{name}", _Refused, create=True)
        patcher.start()
        case.addCleanup(patcher.stop)


class TestAutomod(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        from cogs.automod import cmdautomod
        _patch_errors(self, "cogs.automod")
        self.cog = cmdautomod(MagicMock(), _db())

    def test_expressions_of_several_words(self):
        words = ["free nitro"]
        self.assertTrue(self.cog._matches("Get FREE  nitro, now", words))
        self.assertFalse(self.cog._matches("nitro is free", words))
        self.assertFalse(self.cog._matches("carefree nitrogen", words))

    async def test_log_written_when_the_warning_is_refused(self):
        self.cog.save_config(GUILD, enabled=True, log_channel_id=5)
        self.cog.add_word(GUILD, "bad")
        message = MagicMock(content="bad", delete=AsyncMock())
        message.author.id = 9
        message.author.bot = False
        message.guild.id = GUILD
        message.channel.send = AsyncMock(side_effect=_Refused())
        log = MagicMock(send=AsyncMock())
        message.guild.get_channel.return_value = log
        await self.cog.on_message(message)
        log.send.assert_awaited_once()


class TestAiModeration(unittest.IsolatedAsyncioTestCase):
    async def test_the_model_is_not_called_on_the_event_loop(self):
        from cogs.ai_moderation import cmdaimoderation
        cog = cmdaimoderation(MagicMock(), _db())
        cog.save_config(GUILD, enabled=True)
        cog._enforce = AsyncMock()
        seen = []

        def create(**kwargs):
            seen.append(threading.current_thread())
            reply = MagicMock()
            reply.choices[0].message.content = json.dumps({"toxic": True, "score": 1.0})
            return reply

        client = MagicMock()
        client.chat.completions.create = create
        module = types.SimpleNamespace(Client=lambda: client)
        message = MagicMock(content="hello")
        message.guild.id = GUILD
        message.author.bot = False
        message.author.guild_permissions.administrator = False
        message.author.roles = []
        with patch.dict(sys.modules, {"g4f": MagicMock(), "g4f.client": module}):
            await cog._check_message(message)
        self.assertEqual(len(seen), 1)
        self.assertIsNot(seen[0], threading.main_thread())
        cog._enforce.assert_awaited_once()


class TestNotes(unittest.TestCase):
    def test_renaming_to_the_same_title_keeps_the_note(self):
        from cogs.notes import cmdnotes
        cog = cmdnotes(MagicMock(), _db())
        cog.set_note(GUILD, "rules", "be nice")
        self.assertTrue(cog.rename_note(GUILD, "rules", "rules"))
        self.assertEqual(cog.get_note(GUILD, "rules"), "be nice")


class TestTranslate(unittest.IsolatedAsyncioTestCase):
    async def test_answers_discord_before_translating(self):
        from cogs.translation import cmdtranslation
        interaction = MagicMock()
        interaction.response.defer = AsyncMock()
        interaction.followup.send = AsyncMock()

        async def slow(text, lang):
            interaction.response.defer.assert_awaited_once()
            return "Hello"

        with patch("cogs.translation.translate_text", slow):
            await cmdtranslation(MagicMock(), _db()).translate(interaction, "en Bonjour")
        interaction.followup.send.assert_awaited_once()


class TestSteam(unittest.IsolatedAsyncioTestCase):
    async def test_a_slow_steam_is_not_an_unexpected_error(self):
        from cogs.steam import cmdsteam
        cog = cmdsteam(MagicMock(), _db())
        cog._http = AsyncMock(return_value=MagicMock(get=MagicMock(side_effect=TimeoutError())))
        self.assertIsNone(await cog.resolve_vanity("someone"))
        self.assertEqual(await cog.fetch_inventory("1"), [])


class TestReminders(unittest.IsolatedAsyncioTestCase):
    async def test_member_out_of_cache_still_gets_the_reminder(self):
        from cogs.utility import cmdutility
        user = MagicMock(send=AsyncMock())
        bot = MagicMock(fetch_user=AsyncMock(return_value=user))
        bot.get_user.return_value = None
        cog = cmdutility(bot, _db())
        cog.add_reminder(9, None, 1, "tea", 0)
        await cog._fire_due_reminders()
        user.send.assert_awaited_once()


class TestLevels(unittest.IsolatedAsyncioTestCase):
    async def test_members_of_other_servers_do_not_push_ours_out(self):
        from cogs.leveling import cmdleveling
        cog = cmdleveling(MagicMock(), _db())
        cog.set_config(GUILD, enabled=True)
        for user_id in range(100, 112):
            cog.add_xp(user_id, 1000)
        cog.add_xp(9, 5)
        ctx = _ctx()
        ctx.guild.get_member = lambda uid: MagicMock(display_name="Ours") if uid == 9 else None
        embed = MagicMock()
        with patch("cogs.leveling.discord.Embed", return_value=embed):
            await cog.levels(ctx)
        embed.add_field.assert_called_once()
        self.assertEqual(embed.add_field.call_args.kwargs["name"], "1. Ours")


class TestStatsChannels(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        from cogs.statschannels import cmdstatschannels
        self.cog = cmdstatschannels(MagicMock(), _db())
        self.cog.add_channel(GUILD, 900, "members")

    def test_another_server_cannot_remove_it(self):
        self.assertFalse(self.cog.remove_channel(OTHER, 900))
        self.assertEqual(len(self.cog.list_channels(GUILD)), 1)

    async def test_kept_during_an_outage(self):
        guild = MagicMock(id=GUILD, unavailable=True)
        guild.get_channel.return_value = None
        await self.cog.refresh_guild(guild)
        self.assertEqual(len(self.cog.list_channels(GUILD)), 1)


class TestInvitations(unittest.IsolatedAsyncioTestCase):
    async def test_server_joined_after_the_start_is_followed(self):
        from cogs.invitations import cmdinvitations
        cog = cmdinvitations(MagicMock(), _db())
        inviter = MagicMock(id=7, bot=False)
        guild = MagicMock(id=GUILD, system_channel=None)
        for uses in (1, 2):
            guild.invites = AsyncMock(return_value=[MagicMock(code="a", uses=uses, inviter=inviter)])
            await cog.on_member_join(MagicMock(id=uses, guild=guild))
        self.assertEqual(cog.get_stats(GUILD, 7)["invited"], 1)


class TestWebhook(unittest.IsolatedAsyncioTestCase):
    async def test_a_refused_message_is_reported(self):
        from cogs.webhooks import cmdwebhooks
        cog = cmdwebhooks(MagicMock(), _db())
        cog.save_config(GUILD, enabled=True, webhook_url="not a webhook")
        cog.send_webhook = AsyncMock(return_value=False)
        ctx = _ctx()
        await cog.webhooksend(ctx, message="hi")
        self.assertIn("❌", ctx.send.await_args.args[0])


class TestReactRole(unittest.IsolatedAsyncioTestCase):
    async def test_unknown_emoji_is_explained_and_not_saved(self):
        from cogs.reactroles import cmdreactroles
        _patch_errors(self, "cogs.reactroles")
        cog = cmdreactroles(MagicMock(), _db())
        ctx = _ctx()
        message = MagicMock(add_reaction=AsyncMock(side_effect=_Refused()))
        ctx.guild.get_channel.return_value.fetch_message = AsyncMock(return_value=message)
        await cog.reactrole(ctx, "https://discord.com/channels/1/2/3", "nope", MagicMock(id=4))
        self.assertIn("❌", ctx.send.await_args.args[0])
        self.assertEqual(len(cog.list_bindings(GUILD)), 0)


class TestSubscribe(unittest.IsolatedAsyncioTestCase):
    async def test_duplicates_do_not_shift_the_numbers(self):
        from cogs.Notifrss import cmdrss
        shows = [{"show": {"name": n, "network": None, "image": None}} for n in ("A", "A", "B")]
        bot = MagicMock(wait_for=AsyncMock(side_effect=[MagicMock(content="x"), MagicMock(content="2")]))
        cog = cmdrss(bot, _db())
        cog._get_next_episode = AsyncMock(return_value=None)
        ctx = _ctx()
        with patch("cogs.Notifrss.get_json", AsyncMock(side_effect=[shows, {}])):
            await cog.subscribe(ctx)
        sent = [c.args[0] for c in ctx.send.await_args_list]
        self.assertIn("2. B (N/A)", sent)
        self.assertIn("Prochains épisodes de B:", sent)

    async def test_gives_up_when_nobody_answers(self):
        from cogs.Notifrss import cmdrss
        cog = cmdrss(MagicMock(wait_for=AsyncMock(side_effect=asyncio.TimeoutError())), _db())
        ctx = _ctx()
        await cog.subscribe(ctx)
        self.assertIn("temps imparti", ctx.send.await_args.args[0])


if __name__ == "__main__":
    unittest.main()

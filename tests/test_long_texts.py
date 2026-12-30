"""One oversized text must not make a whole list unreadable: Discord refuses the entire message."""
import os
import sys
import unittest
from unittest.mock import AsyncMock, MagicMock, patch

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import conftest  # noqa: F401

from casino_engine import CasinoEngine, normalize_slug
from cogs.achievements import cmdachievements
from cogs.custom import cmdcustom
from cogs.guild_settings import cmdguildsettings
from data.db import Database
from embed_utils import FIELD_LIMIT, NAME_LIMIT
from shop_engine import ShopEngine

GUILD = 1
LONG = "Name" * 600


class TestLongNames(unittest.TestCase):
    def setUp(self):
        self.db = Database(path=":memory:")

    def test_games(self):
        casino = CasinoEngine(self.db)
        game_id = casino.create_game(GUILD, LONG, display_name=LONG)
        game = casino.get_game(GUILD, LONG.lower()[:NAME_LIMIT])
        self.assertEqual((game["id"], len(game["display_name"])), (game_id, NAME_LIMIT))
        casino.update_game(game_id, display_name=LONG)
        self.assertEqual(len(casino.get_game(GUILD, game["slug"])["display_name"]), NAME_LIMIT)

    def test_a_cut_slug_can_be_typed_again(self):
        slug = normalize_slug("a" * (NAME_LIMIT - 1) + "-b")
        self.assertEqual(normalize_slug(slug), slug)

    def test_quests(self):
        casino = CasinoEngine(self.db)
        first = casino.create_quest(GUILD, LONG, 1, "money", 5)
        self.assertEqual(casino.create_quest(GUILD, LONG, 2, "money", 5), first)
        self.assertEqual(len(casino.list_quests(GUILD)[0]["name"]), NAME_LIMIT)

    def test_shop_items(self):
        shop = ShopEngine(self.db)
        item_id = shop.create_item(GUILD, LONG, LONG, "item", "x", 1)
        shop.update_item(item_id, display_name=LONG)
        self.assertEqual(len(shop.list_items(GUILD)[0]["display_name"]), NAME_LIMIT)

    def test_achievements_can_still_be_deleted_by_their_full_name(self):
        cog = cmdachievements(MagicMock(), self.db)
        cog.create_achievement(GUILD, LONG, "messages", 1)
        self.assertEqual(len(self.db.fetchone("SELECT name FROM achievements")["name"]), NAME_LIMIT)
        self.assertTrue(cog.delete_achievement(GUILD, LONG))


class TestLongMessages(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.db = Database(path=":memory:")
        self.ctx = MagicMock(send=AsyncMock())
        self.ctx.guild.id, self.ctx.author.id = GUILD, 2

    async def test_welcomeconfig(self):
        cog = cmdguildsettings(MagicMock(), self.db)
        cog.save_settings(GUILD, welcome_message="a" * 1900)
        with patch("cogs.guild_settings.discord.Embed") as embed:
            await cog.welcomeconfig(self.ctx)
        for call in embed.return_value.add_field.call_args_list:
            self.assertLessEqual(len(call.kwargs["value"]), FIELD_LIMIT)

    async def test_cmdlist(self):
        cog = cmdcustom(MagicMock(), self.db)
        for index in range(10):
            self.db.execute("INSERT INTO custom_commands (guild_id, command_name, response) VALUES (?, ?, ?)",
                            (GUILD, f"{index}{LONG}", LONG))
        await cog.cmdlist(self.ctx)
        self.assertLessEqual(len(self.ctx.send.call_args.args[0]), 2000)


if __name__ == "__main__":
    unittest.main()

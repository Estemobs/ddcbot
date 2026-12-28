import asyncio
import os
import struct
import tempfile
import unittest
from unittest.mock import AsyncMock, MagicMock, patch

from data.db import Database
from cogs.minecraft import cmdminecraft, RCONClient, RCONError, sanitize_minecraft_input


def _make_cog():
    bot = MagicMock()
    db = Database(path=":memory:")
    return cmdminecraft(bot, db)


class TestMinecraftConfig(unittest.TestCase):
    def setUp(self):
        self.cog = _make_cog()

    def test_get_config_returns_empty_when_unconfigured(self):
        self.assertEqual(self.cog.get_config(123), {})

    def test_save_and_get_config_roundtrip(self):
        self.cog.save_config(123, log_path="/tmp/latest.log", channel_id=456, method="rcon")
        cfg = self.cog.get_config(123)
        self.assertEqual(cfg["log_path"], "/tmp/latest.log")
        self.assertEqual(cfg["channel_id"], 456)
        self.assertEqual(cfg["method"], "rcon")
        self.assertFalse(cfg["enabled"])

    def test_save_config_merges_fields(self):
        self.cog.save_config(123, log_path="/tmp/latest.log")
        self.cog.save_config(123, tmux_session="mc")
        cfg = self.cog.get_config(123)
        self.assertEqual(cfg["log_path"], "/tmp/latest.log")
        self.assertEqual(cfg["tmux_session"], "mc")

    def test_minecraft_config_table_exists(self):
        row = self.cog.db.fetchone(
            "SELECT name FROM sqlite_master WHERE type='table' AND name = 'minecraft_config'"
        )
        self.assertIsNotNone(row)


class TestSanitize(unittest.TestCase):
    def test_strips_newlines_and_nulls(self):
        self.assertEqual(sanitize_minecraft_input("salut\n\r\x00 le monde"), "salut le monde")

    def test_strips_mentions(self):
        self.assertEqual(sanitize_minecraft_input("<@123456> coucou"), "@<123456> coucou")

    def test_truncates_long_input(self):
        self.assertEqual(len(sanitize_minecraft_input("a" * 1000)), 500)


class TestRCONClient(unittest.TestCase):
    def test_sanitize_command_injection(self):
        # Les sauts de ligne ne doivent pas permettre d'injecter une 2e commande.
        cleaned = sanitize_minecraft_input("truc\nsay X")
        self.assertNotIn("\n", cleaned)

    def test_rcon_error_raises_when_not_connected(self):
        client = RCONClient("localhost", 25575, "pass")
        with self.assertRaises(RCONError):
            asyncio.run(client.command("list"))


class _FakeServer:
    """Speaks RCON the way Minecraft does: login answered with type 2, id -1 if refused."""

    def __init__(self, password="S3cret"):
        self.password, self.commands, self.writers, self.logins = password, [], [], 0

    async def __aenter__(self):
        self.server = await asyncio.start_server(self._serve, "127.0.0.1", 0)
        self.port = self.server.sockets[0].getsockname()[1]
        return self

    async def __aexit__(self, *_):
        self.drop_clients()
        self.server.close()

    def drop_clients(self):
        for writer in self.writers:
            writer.close()
        self.writers.clear()

    async def _serve(self, reader, writer):
        self.writers.append(writer)
        try:
            while True:
                size, = struct.unpack("<i", await reader.readexactly(4))
                body = await reader.readexactly(size)
                request_id, kind = struct.unpack("<ii", body[:8])
                text = body[8:-2].decode()
                if kind == 3:
                    self.logins += 1
                    answer = (request_id if text == self.password else -1, 2)
                else:
                    self.commands.append(text)
                    answer = (request_id, 0)
                writer.write(struct.pack("<iii", 10, *answer) + b"\x00\x00")
                await writer.drain()
        except (asyncio.IncompleteReadError, ConnectionError):
            pass


class TestRCONExchange(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.cog = _make_cog()

    def configure(self, server, password="S3cret"):
        self.cog.save_config(1, method="rcon", rcon_host="127.0.0.1",
                             rcon_port=server.port, rcon_password=password)

    async def test_message_reaches_the_server(self):
        async with _FakeServer() as server:
            self.configure(server)
            await self.cog.send_to_minecraft(1, "hello")
            self.assertEqual(server.commands, ["say hello"])
            await self.cog._drop_rcon(1)

    async def test_wrong_password_is_refused(self):
        async with _FakeServer() as server:
            self.configure(server, "nope")
            with self.assertRaisesRegex(RuntimeError, "authentification"):
                await self.cog.send_to_minecraft(1, "hello")

    async def test_reconnects_after_a_server_restart(self):
        async with _FakeServer() as server:
            self.configure(server)
            await self.cog.send_to_minecraft(1, "one")
            server.drop_clients()
            await self.cog.send_to_minecraft(1, "two")
            self.assertEqual(server.commands, ["say one", "say two"])
            await self.cog._drop_rcon(1)

    async def test_simultaneous_messages_share_one_connection(self):
        async with _FakeServer() as server:
            self.configure(server)
            await asyncio.gather(*(self.cog.send_to_minecraft(1, str(i)) for i in range(5)))
            self.assertEqual(sorted(server.commands), [f"say {i}" for i in range(5)])
            self.assertEqual(server.logins, 1)
            await self.cog._drop_rcon(1)


class TestBridge(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.cog = _make_cog()
        self.ctx = MagicMock(send=AsyncMock())
        self.ctx.guild.id = 1
        self.ctx.author.id = 9

    async def test_config_keeps_the_case_of_paths_and_passwords(self):
        await self.cog.mcconfig(self.ctx, "LOG", "/srv/MC/latest.log")
        await self.cog.mcconfig(self.ctx, "rcon", "10.0.0.5", "25575", "PassWord")
        cfg = self.cog.get_config(1)
        self.assertEqual(cfg["log_path"], "/srv/MC/latest.log")
        self.assertEqual(cfg["rcon_password"], "PassWord")

    async def test_bad_port_shows_the_usage(self):
        await self.cog.mcconfig(self.ctx, "rcon", "host", "abc", "pw")
        self.assertIsNone(self.cog.get_config(1).get("rcon_host"))
        self.ctx.send.assert_awaited_once()

    async def test_startup_starts_only_enabled_bridges(self):
        self.cog.save_config(1, enabled=True)
        self.cog.save_config(2, enabled=False)
        self.cog.bot.guilds = [MagicMock(id=1), MagicMock(id=2)]
        with patch.object(self.cog, "_start_reader") as start:
            await self.cog.on_ready()
        start.assert_called_once_with(1)

    async def test_players_are_relayed_but_not_the_bot_itself(self):
        received = asyncio.Event()
        channel = MagicMock()
        channel.send = AsyncMock(side_effect=lambda *_, **__: received.set())
        self.cog.bot.get_channel.return_value = channel
        with tempfile.TemporaryDirectory() as folder:
            path = os.path.join(folder, "latest.log")
            open(path, "w").close()
            self.cog.save_config(1, log_path=path, channel_id=7, enabled=True)
            self.cog._start_reader(1)
            await asyncio.sleep(0.5)  # tail starts at the end of the file
            with open(path, "a") as log:
                log.write("[12:00:00] [Server thread/INFO]: [Not Secure] [Rcon] <Ana> from Discord\n"
                          "[12:00:01] [Server thread/INFO]: <Steve> hello [Rcon] <you>\n")
            await asyncio.wait_for(received.wait(), 5)
            task = self.cog._log_tasks[1]
            self.cog._stop_reader(1)
            await task
        self.assertEqual([c.args[0] for c in channel.send.await_args_list], ["**Steve** : hello [Rcon] <you>"])


if __name__ == "__main__":
    unittest.main()

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import conftest  # noqa: F401

import unittest
from unittest.mock import AsyncMock, MagicMock, patch

from cogs import ai_assistant
from cogs.ai_assistant import cmdai, download_image, is_discord_file

GOOD = "https://cdn.discordapp.com/attachments/1/2/a.png?ex=1&is=2"


class TestLinks(unittest.TestCase):
    def test_only_discord_files(self):
        self.assertTrue(is_discord_file(GOOD))
        self.assertTrue(is_discord_file("https://media.discordapp.net/attachments/1/2/a.png"))
        for url in (
            "http://cdn.discordapp.com/a.png",
            "http://192.168.1.1/",
            "https://localhost/a.png",
            "https://cdn.discordapp.com.evil.test/a.png",
            "https://cdn.discordapp.com@10.0.0.1/a.png",
            "https://user@cdn.discordapp.com/a.png",
            "https://10.0.0.1\\@cdn.discordapp.com/a.png",
            "https://cdn.discordapp.com:8443/a.png",
            "https://cdn.discordapp.com:x/a.png",
            "https://[oops/a.png",
            "file:///etc/passwd",
            "hello",
        ):
            self.assertFalse(is_discord_file(url), url)

    def _response(self, status=200, chunks=(b"ab", b"c")):
        response = MagicMock(status_code=status)
        response.__enter__.return_value = response
        response.iter_content.return_value = chunks
        return response

    def test_download(self):
        with patch.object(ai_assistant.requests, "get", return_value=self._response()) as get:
            self.assertEqual(download_image(GOOD), b"abc")
        self.assertIs(get.call_args.kwargs["allow_redirects"], False)

    def test_redirects_and_big_files_are_refused(self):
        big = [b"x" * ai_assistant.MAX_IMAGE_BYTES, b"x"]
        for response in (self._response(302), self._response(chunks=big)):
            with patch.object(ai_assistant.requests, "get", return_value=response):
                with self.assertRaises(ValueError):
                    download_image(GOOD)


class TestCommand(unittest.IsolatedAsyncioTestCase):
    async def test_a_local_address_is_never_requested(self):
        message = MagicMock(attachments=[], content="http://192.168.1.1/")
        cog = cmdai(MagicMock(wait_for=AsyncMock(return_value=message)))
        ctx = MagicMock(send=AsyncMock())
        with patch.object(ai_assistant.requests, "get") as get:
            await cog.homework(ctx)
        get.assert_not_called()
        self.assertIn("pièce jointe", ctx.send.await_args.args[0])


if __name__ == "__main__":
    unittest.main()

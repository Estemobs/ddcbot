import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import conftest  # noqa: F401

import re
import unittest
from pathlib import Path

COGS_DIR = Path(__file__).resolve().parent.parent / "cogs"
ROOT = Path(__file__).resolve().parent.parent


class TestNoDoubleCommandDispatch(unittest.TestCase):
    """A Cog listener adds to the default on_message, it does not replace it.

    Calling bot.process_commands from a @commands.Cog.listener() therefore
    dispatches again: every bot command ran twice. Symptoms
    seen: duplicate logs, double charges, and 404 Unknown Channel on
    ,closeticket, whose second run found the channel already deleted.
    """

    def test_no_cog_calls_process_commands(self):
        offenders = []
        for path in sorted(COGS_DIR.glob("*.py")):
            for num, line in enumerate(path.read_text().splitlines(), 1):
                if "process_commands" in line and not line.strip().startswith("#"):
                    offenders.append(f"{path.name}:{num}")
        self.assertEqual(offenders, [], "process_commands dispatches again")

    def test_main_does_not_override_on_message(self):
        """A @bot.event on_message would replace the default and cut off commands."""
        source = (ROOT / "main.py").read_text()
        self.assertNotRegex(source, r"@bot\.event\s*\n\s*async def on_message")

    def test_cog_on_message_listeners_are_listeners(self):
        """Every on_message in a cog must be declared with @commands.Cog.listener()."""
        for path in sorted(COGS_DIR.glob("*.py")):
            lines = path.read_text().splitlines()
            for num, line in enumerate(lines):
                if re.match(r"\s*async def on_message\(", line):
                    with self.subTest(cog=path.name, line=num + 1):
                        preceding = "\n".join(lines[max(0, num - 3):num])
                        self.assertIn("Cog.listener", preceding)

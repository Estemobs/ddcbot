import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import conftest  # noqa: F401

import re
import unittest
from pathlib import Path

COGS_DIR = Path(__file__).resolve().parent.parent / "cogs"

# French fragments that have no place in a command NAME. French lives in
# the translation dictionaries, not in what
# the user types.
FRENCH_FRAGMENTS = (
    "anniv", "vocal", "achet", "boutique", "succes", "quete", "accueil",
    "alerte", "inventaire", "paye", "devoir", "jeux", "aide", "langue",
    "argent", "travail", "supprim", "ajout", "parametre",
)

# English words that contain a French fragment: false positives.
ALLOWED = {"games", "game", "gameaccess", "gamelots", "gamepanel", "addgame",
           "deletegame", "leaderboard", "clean_leaderboard"}

COMMAND_RE = re.compile(
    r"@commands\.(?:command|group|hybrid_command)\(([^)]*)\)\s*\n"
    r"(?:\s*@[^\n]*\n)*\s*async def (\w+)"
)


def declared_commands():
    """(file, effective name, aliases) for every command of the bot."""
    found = []
    for path in sorted(COGS_DIR.glob("*.py")):
        source = path.read_text()
        for match in COMMAND_RE.finditer(source):
            args, function = match.group(1), match.group(2)
            explicit = re.search(r"""name=["']([\w-]+)["']""", args)
            name = explicit.group(1) if explicit else function
            aliases = []
            alias_match = re.search(r"aliases=\[([^\]]*)\]", args)
            if alias_match:
                aliases = re.findall(r"""["']([\w-]+)["']""", alias_match.group(1))
            found.append((path.name, name, aliases))
    return found


class TestCommandNamesAreEnglish(unittest.TestCase):
    def setUp(self):
        self.commands = declared_commands()

    def test_the_bot_actually_declares_commands(self):
        """Safeguard: if the parsing breaks, the following tests would pass on nothing."""
        self.assertGreater(len(self.commands), 100)

    def test_no_command_name_is_french(self):
        offenders = []
        for filename, name, _ in self.commands:
            if name in ALLOWED:
                continue
            for fragment in FRENCH_FRAGMENTS:
                if fragment in name.lower():
                    offenders.append(f"{filename}: ,{name}")
                    break
        self.assertEqual(offenders, [], "command names in French")

    def test_no_alias_is_french(self):
        offenders = []
        for filename, name, aliases in self.commands:
            for alias in aliases:
                if alias in ALLOWED:
                    continue
                for fragment in FRENCH_FRAGMENTS:
                    if fragment in alias.lower():
                        offenders.append(f"{filename}: ,{name} (alias {alias})")
                        break
        self.assertEqual(offenders, [], "command aliases in French")

    def test_expected_commands_matches_what_is_declared(self):
        """EXPECTED_COMMANDS must follow renames, otherwise selftest lies."""
        from cogs.diagnostics import EXPECTED_COMMANDS
        declared = {name for _, name, _ in self.commands}
        # Group subcommands have a qualified name, out of scope for this test.
        missing = declared - EXPECTED_COMMANDS - {"list", "enable", "disable", "reload"}
        self.assertEqual(missing, set(), "commands declared but not expected")

    def test_admin_commands_all_exist(self):
        from admin import ADMIN_COMMANDS
        from cogs.diagnostics import EXPECTED_COMMANDS
        unknown = {n for n in ADMIN_COMMANDS if " " not in n} - EXPECTED_COMMANDS
        self.assertEqual(unknown, set())


class TestRepliesAreInEnglish(unittest.TestCase):
    """Inline replies and docstrings are in English; French comes from i18n."""

    def test_replies_are_in_english(self):
        source = (COGS_DIR / "boutique.py").read_text()
        self.assertIn("Purchase completed", source)
        self.assertNotIn("Achat", source)

    def test_docstrings_are_in_english(self):
        source = (COGS_DIR / "birthdays.py").read_text()
        self.assertIn("birthday", source.lower())
        self.assertNotIn("anniversaire", source.lower())


if __name__ == "__main__":
    unittest.main()

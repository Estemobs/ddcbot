import os
import sys
import unittest
from datetime import timedelta

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import conftest  # noqa: F401

from command_errors import REFUSALS, UNEXPECTED, failure_answer
from data.db import Database


class FakeHTTPError(Exception):
    def __init__(self, status):
        super().__init__("refused")
        self.status = status


class TestFailureAnswer(unittest.TestCase):
    def test_discord_refusals_are_explained(self):
        for status in (400, 403, 404):
            with self.subTest(status=status):
                self.assertEqual(failure_answer(FakeHTTPError(status), FakeHTTPError), REFUSALS[status])

    def test_a_discord_outage_stays_unexpected(self):
        self.assertEqual(failure_answer(FakeHTTPError(503), FakeHTTPError), UNEXPECTED)

    def test_a_status_from_another_library_is_not_discord(self):
        class OtherError(Exception):
            status = 403
        self.assertEqual(failure_answer(OtherError(), FakeHTTPError), UNEXPECTED)

    def test_numbers_too_big_for_the_database_or_a_date(self):
        db = Database(path=":memory:")
        for action in (lambda: db.fetchone("SELECT ?", (10 ** 20,)), lambda: timedelta(minutes=10 ** 20)):
            with self.assertRaises(OverflowError) as caught:
                action()
            self.assertIn("trop grand", failure_answer(caught.exception, FakeHTTPError))


if __name__ == "__main__":
    unittest.main()

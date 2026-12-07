import os
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone

import recall_ledger as rl

NOW = datetime(2026, 1, 1, tzinfo=timezone.utc)
APP = Path(rl.__file__).resolve()


class Schedule(unittest.TestCase):
    def test_initial(self):
        for rating, days in (("hard", 1), ("good", 2), ("easy", 4)):
            with self.subTest(rating=rating):
                self.assertEqual(rl.next_review(0, rating, NOW), (days, NOW + timedelta(days=days)))

    def test_again(self):
        self.assertEqual(rl.next_review(90, "again", NOW), (0, NOW + timedelta(minutes=10)))

    def test_cap_and_rounding(self):
        for interval, rating, expected in ((4, "hard", 5), (200, "good", 365), (5, "easy", 15)):
            with self.subTest(rating=rating):
                self.assertEqual(rl.next_review(interval, rating, NOW)[0], expected)

    def test_invalid_rating(self):
        with self.assertRaises(ValueError):
            rl.next_review(0, "perfect", NOW)

    def test_normalize_utc(self):
        self.assertEqual(rl.stamp(NOW), rl.stamp(NOW.astimezone(timezone(timedelta(hours=5, minutes=30)))))


class Database(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.path = Path(temp.name) / "nested" / "test.sqlite3"

    def test_queue_order_and_boundary(self):
        with rl.database(self.path) as conn:
            newer = rl.add(conn, "A", "a", NOW)
            older = rl.add(conn, "B", "b", NOW - timedelta(seconds=1))
            self.assertEqual([row["id"] for row in rl.due(conn, NOW, 2)], [older, newer])
            self.assertEqual(len(rl.due(conn, NOW - timedelta(microseconds=1), 2)), 1)
            self.assertEqual(len(rl.due(conn, NOW, 1)), 1)

    def test_persistence(self):
        with rl.database(self.path) as conn:
            card = rl.add(conn, "A", "a", NOW)
            expected = rl.review(conn, card, "good", NOW)
        with rl.database(self.path) as conn:
            self.assertEqual(rl.card_by_id(conn, card)["due_at"], expected)
            self.assertEqual(conn.execute("SELECT rating FROM reviews").fetchone()[0], "good")

    def test_early_review_rejected(self):
        with rl.database(self.path) as conn:
            card = rl.add(conn, "A", "a", NOW)
            rl.review(conn, card, "again", NOW)
            with self.assertRaisesRegex(ValueError, "isn't due"):
                rl.review(conn, card, "good", NOW + timedelta(minutes=1))
            rl.review(conn, card, "good", NOW + timedelta(minutes=10))
            self.assertEqual(conn.execute("SELECT count(*) FROM reviews").fetchone()[0], 2)

    def test_failed_history_write_rolls_back(self):
        with rl.database(self.path) as conn:
            card = rl.add(conn, "A", "a", NOW)
            conn.execute("CREATE TRIGGER fail BEFORE INSERT ON reviews "
                         "BEGIN SELECT RAISE(ABORT, 'simulated error'); END")
            with self.assertRaises(sqlite3.IntegrityError):
                rl.review(conn, card, "good", NOW)
            self.assertEqual(rl.card_by_id(conn, card)["due_at"], rl.stamp(NOW))

    def test_future_schema_rejected(self):
        with rl.database(self.path) as conn:
            conn.execute("PRAGMA user_version = 99")
        with self.assertRaisesRegex(ValueError, "Unsupported database schema"):
            with rl.database(self.path):
                self.fail("Future database must not be opened.")


class CLI(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.path = Path(temp.name) / "cli.sqlite3"

    def cli(self, *args, explicit=True):
        options = ["--db", str(self.path)] if explicit else []
        return subprocess.run(
            [sys.executable, str(APP), *options, *args],
            capture_output=True, text=True, timeout=10,
            env={**os.environ, "RECALL_LEDGER_DB": str(self.path)},
        )

    def test_full_workflow(self):
        for args, expected in (
            (("add", "Capital of Japan?", "Tokyo"), "Added card #1."),
            (("due",), "Capital of Japan?"),
            (("show", "1"), "Answer: Tokyo"),
            (("review", "1", "good"), "Next due:"),
            (("due",), "No cards due."),
            (("history", "1"), "good"),
            (("stats",), "Cards: 1 | Due: 0 | Reviews: 1"),
        ):
            with self.subTest(args=args):
                result = self.cli(*args)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertIn(expected, result.stdout)
                if args == ("due",):
                    self.assertNotIn("Tokyo", result.stdout)

    def test_environment_path(self):
        result = self.cli("add", "A", "a", explicit=False)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertTrue(self.path.is_file())

    def test_clean_errors(self):
        for args, code in ((("show", "99"), 1), (("due", "--limit", "0"), 2), (("add", " ", "a"), 1)):
            with self.subTest(args=args):
                result = self.cli(*args)
                self.assertEqual(result.returncode, code)
                self.assertNotIn("Traceback", result.stderr)


if __name__ == "__main__":
    unittest.main()

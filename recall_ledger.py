"""A local spaced-repetition flashcard tracker."""
import argparse
from contextlib import closing, contextmanager
from datetime import datetime, timedelta, timezone
import os
from pathlib import Path
import sqlite3
import sys

RATINGS = ("again", "hard", "good", "easy")
SCHEMA = (
    """CREATE TABLE cards (
        id INTEGER PRIMARY KEY, front TEXT NOT NULL, back TEXT NOT NULL,
        due_at TEXT NOT NULL, interval_days INTEGER NOT NULL DEFAULT 0
        CHECK(interval_days BETWEEN 0 AND 365))""",
    """CREATE TABLE reviews (
        id INTEGER PRIMARY KEY, card_id INTEGER NOT NULL REFERENCES cards(id),
        rating TEXT NOT NULL CHECK(rating IN ('again','hard','good','easy')),
        reviewed_at TEXT NOT NULL, next_due_at TEXT NOT NULL)""",
    "CREATE INDEX cards_due ON cards(due_at, id)",
    "CREATE INDEX reviews_card ON reviews(card_id, id)",
)


def stamp(moment):
    if moment.utcoffset() is None:
        raise ValueError("Timezone-aware timestamp required.")
    return moment.astimezone(timezone.utc).isoformat(timespec="microseconds")


def next_review(interval, rating, now):
    if not 0 <= interval <= 365:
        raise ValueError("Invalid interval.")
    if rating == "again":
        return 0, now + timedelta(minutes=10)
    if rating == "hard":
        days = max(1, (interval * 6 + 4) // 5)
    elif rating == "good":
        days = max(2, interval * 2)
    elif rating == "easy":
        days = max(4, interval * 3)
    else:
        raise ValueError("Unknown rating.")
    days = min(365, days)
    return days, now + timedelta(days=days)


@contextmanager
def database(path):
    path.parent.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3.connect(path)) as conn:
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON")
        with conn:
            conn.execute("BEGIN IMMEDIATE")
            version = conn.execute("PRAGMA user_version").fetchone()[0]
            if version == 0:
                for statement in SCHEMA:
                    conn.execute(statement)
                conn.execute("PRAGMA user_version = 1")
            elif version != 1:
                raise ValueError(f"Unsupported database schema version: {version}.")
        yield conn


def card_by_id(conn, card_id):
    row = conn.execute("SELECT * FROM cards WHERE id = ?", (card_id,)).fetchone()
    if row is None:
        raise ValueError(f"Card #{card_id} not found.")
    return row


def add(conn, front, back, now):
    front, back = front.strip(), back.strip()
    if not front or not back:
        raise ValueError("Both sides of a card need text.")
    with conn:
        return conn.execute(
            "INSERT INTO cards(front, back, due_at) VALUES (?, ?, ?)",
            (front, back, stamp(now)),
        ).lastrowid


def due(conn, now, limit):
    if limit < 1:
        raise ValueError("Limit must be positive.")
    return conn.execute(
        "SELECT id, front, due_at FROM cards WHERE due_at <= ? ORDER BY due_at, id LIMIT ?",
        (stamp(now), limit),
    ).fetchall()


def review(conn, card_id, rating, now):
    with conn:
        conn.execute("BEGIN IMMEDIATE")
        card = card_by_id(conn, card_id)
        at = stamp(now)
        if card["due_at"] > at:
            raise ValueError(f"Card #{card_id} isn't due yet.")
        interval, next_at = next_review(card["interval_days"], rating, now)
        next_due = stamp(next_at)
        conn.execute("UPDATE cards SET interval_days = ?, due_at = ? WHERE id = ?",
                     (interval, next_due, card_id))
        conn.execute("INSERT INTO reviews(card_id, rating, reviewed_at, next_due_at) VALUES (?, ?, ?, ?)",
                     (card_id, rating, at, next_due))
    return next_due


def positive(value):
    number = int(value)
    if not 1 <= number <= 2**63 - 1:
        raise argparse.ArgumentTypeError("enter a positive integer up to 2^63 - 1")
    return number


def cli_parser():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--db", type=Path, metavar="PATH",
                        default=os.environ.get("RECALL_LEDGER_DB") or
                        Path.home() / ".recall-ledger" / "cards.sqlite3",
                        help="database file path (default: ~/.recall-ledger/cards.sqlite3)")
    commands = parser.add_subparsers(dest="command", required=True)
    create = commands.add_parser("add", help="add a card, due immediately")
    create.add_argument("front")
    create.add_argument("back")
    commands.add_parser("due", help="list due prompts").add_argument("--limit", type=positive, default=20)
    commands.add_parser("show", help="reveal an answer").add_argument("id", type=positive)
    rate = commands.add_parser("review", help="rate a due card and reschedule it")
    rate.add_argument("id", type=positive)
    rate.add_argument("rating", choices=RATINGS)
    history = commands.add_parser("history", help="show recent reviews")
    history.add_argument("id", type=positive)
    history.add_argument("--limit", type=positive, default=20)
    commands.add_parser("stats", help="show card counts and reviews by rating")
    return parser


def display_time(value):
    return datetime.fromisoformat(value).strftime("%Y-%m-%d %H:%M:%S UTC")


def main(argv=None):
    args = cli_parser().parse_args(argv)
    now = datetime.now(timezone.utc)
    try:
        with database(args.db.expanduser()) as conn:
            if args.command == "add":
                print(f"Added card #{add(conn, args.front, args.back, now)}.")
            elif args.command == "due":
                queue = due(conn, now, args.limit)
                if not queue:
                    print("No cards due.")
                for row in queue:
                    print(f'#{row["id"]}  {row["front"]}  (due {display_time(row["due_at"])})')
            elif args.command == "show":
                row = card_by_id(conn, args.id)
                print(f'#{row["id"]}  {row["front"]}\nAnswer: {row["back"]}')
            elif args.command == "review":
                next_due = review(conn, args.id, args.rating, now)
                print(f"Reviewed card #{args.id}. Next due: {display_time(next_due)}.")
            elif args.command == "history":
                card_by_id(conn, args.id)
                rows = conn.execute(
                    "SELECT * FROM reviews WHERE card_id = ? ORDER BY id DESC LIMIT ?",
                    (args.id, args.limit),
                ).fetchall()
                if not rows:
                    print("No reviews yet.")
                for row in rows:
                    print(f'{display_time(row["reviewed_at"])}  {row["rating"]}'
                          f'  ->  {display_time(row["next_due_at"])}')
            elif args.command == "stats":
                with conn:
                    conn.execute("BEGIN")
                    total, due_count = conn.execute(
                        "SELECT count(*), count(CASE WHEN due_at <= ? THEN 1 END) FROM cards",
                        (stamp(now),),
                    ).fetchone()
                    counts = dict(conn.execute("SELECT rating, count(*) FROM reviews GROUP BY rating"))
                print(f"Cards: {total} | Due: {due_count} | Reviews: {sum(counts.values())}")
                print(" | ".join(f"{rating}: {counts.get(rating, 0)}" for rating in RATINGS))
    except (OSError, sqlite3.Error, ValueError) as error:
        print(f"Error: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

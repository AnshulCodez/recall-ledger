# Recall Ledger

A terminal-based flashcard tracker built with Python and SQLite. It schedules your next review based on how well you remembered the answer, and stores cards and review history locally. No dependencies beyond Python 3.10+.

## Quick start

From the project directory, use a fresh database filename:

```sh
python recall_ledger.py --db demo.sqlite3 add "What does HTTP 404 mean?" "Not Found"
python recall_ledger.py --db demo.sqlite3 due
python recall_ledger.py --db demo.sqlite3 show 1
python recall_ledger.py --db demo.sqlite3 review 1 good
python recall_ledger.py --db demo.sqlite3 history 1
python recall_ledger.py --db demo.sqlite3 stats
```

Expected stats:

```text
Cards: 1 | Due: 0 | Reviews: 1
again: 0 | hard: 0 | good: 1 | easy: 0
```

The review is recorded in history; the card will reappear in the queue in two days. Use `python3` or `py` if that's the command on your machine. Omit `--db` to use `~/.recall-ledger/cards.sqlite3`, or set `RECALL_LEDGER_DB`. The flag takes priority.

## Review rules

| Rating | Next review |
| --- | --- |
| `again` | 10 minutes; resets the day interval |
| `hard` | At least 1 day; 1.2× the old interval, rounded up |
| `good` | At least 2 days; 2× the old interval |
| `easy` | At least 4 days; 3× the old interval |

Day intervals are capped at 365 days. New cards are due immediately. Use `due --limit 5` for a short queue. Prompts are shown oldest due first without revealing answers. Only due cards can be reviewed.

## Design and tests

The scheduler takes an explicit timestamp so test cases are deterministic. UTC timestamps keep time comparisons consistent across devices. A SQLite write transaction updates the schedule and history together, preventing simultaneous reviews from silently overwriting each other or a failed insert from advancing the card. The app uses a single deck and doesn't sync between devices.

```sh
python -m unittest discover -s tests -v
```

GitHub Actions is configured to test on Python 3.10 and 3.12.

"""Manual academic research journal. No model, network, or agent integration."""
import argparse
import datetime as dt
import json
import math
from pathlib import Path
import sqlite3
from contextlib import closing

SCHEMA = """
CREATE TABLE IF NOT EXISTS revisions (
    id INTEGER PRIMARY KEY,
    project TEXT NOT NULL,
    recorded_at TEXT NOT NULL,
    hypothesis TEXT NOT NULL,
    supporting TEXT NOT NULL,
    contradicting TEXT NOT NULL,
    questions TEXT NOT NULL,
    confidence REAL,
    reason TEXT NOT NULL,
    outcome TEXT,
    supersedes INTEGER REFERENCES revisions(id)
);
CREATE INDEX IF NOT EXISTS revisions_project ON revisions(project, id);
"""


def open_journal(path):
    conn = sqlite3.connect(path)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys=ON")
    conn.executescript(SCHEMA)
    return conn


def record(conn, *, project, hypothesis, supporting=(), contradicting=(),
           questions=(), confidence=None, reason, outcome=None):
    """Append a human-authored academic hypothesis snapshot; never overwrite."""
    for name, value in (("project", project), ("hypothesis", hypothesis), ("reason", reason)):
        if not isinstance(value, str) or not value.strip() or len(value) > 4000:
            raise ValueError(f"Invalid {name}")
    if confidence is not None and (isinstance(confidence, bool)
            or not isinstance(confidence, (int, float))
            or not math.isfinite(confidence) or not 0 <= confidence <= 100):
        raise ValueError("Confidence must be 0 to 100")
    if outcome is not None and (not isinstance(outcome, str) or not outcome.strip()
                               or len(outcome) > 4000):
        raise ValueError("Invalid outcome")
    def pack(values):
        if not isinstance(values, (tuple, list)) or len(values) > 50:
            raise ValueError("Expected at most 50 human-entered notes")
        if any(not isinstance(v, str) or not v.strip() or len(v) > 2000 for v in values):
            raise ValueError("Invalid evidence or question")
        return json.dumps(list(values), ensure_ascii=False)
    supporting, contradicting, questions = map(pack, (supporting, contradicting, questions))
    try:
        conn.execute("BEGIN IMMEDIATE")
        prior = conn.execute(
            "SELECT id FROM revisions WHERE project=? ORDER BY id DESC LIMIT 1",
            (project,)).fetchone()
        now = dt.datetime.now(dt.timezone.utc).isoformat()
        cursor = conn.execute(
            """INSERT INTO revisions(project, recorded_at, hypothesis, supporting,
               contradicting, questions, confidence, reason, outcome, supersedes)
               VALUES(?,?,?,?,?,?,?,?,?,?)""",
            (project, now, hypothesis, supporting, contradicting, questions,
             confidence, reason, outcome, prior["id"] if prior else None))
        result = cursor.lastrowid
        conn.commit()
        return result
    except BaseException:
        conn.rollback()
        raise


def history(conn, project, *, as_of=None):
    """Return historical versions. Optional cutoff is an aware ISO timestamp."""
    params = [project]
    clause = ""
    if as_of is not None:
        cutoff = dt.datetime.fromisoformat(as_of)
        if cutoff.tzinfo is None or cutoff.utcoffset() is None:
            raise ValueError("Cutoff needs a timezone")
        clause = " AND recorded_at<=?"
        params.append(cutoff.astimezone(dt.timezone.utc).isoformat())
    rows = conn.execute("SELECT * FROM revisions WHERE project=?" + clause
                        + " ORDER BY id", params).fetchall()
    result = []
    for row in rows:
        item = dict(row)
        for key in ("supporting", "contradicting", "questions"):
            item[key] = json.loads(item[key])
        result.append(item)
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--db", type=Path, required=True, help="Local private SQLite file")
    commands = parser.add_subparsers(dest="command", required=True)
    add = commands.add_parser("record")
    add.add_argument("project")
    add.add_argument("hypothesis")
    add.add_argument("--support", action="append", default=[])
    add.add_argument("--contradict", action="append", default=[])
    add.add_argument("--question", action="append", default=[])
    add.add_argument("--confidence", type=float)
    add.add_argument("--reason", required=True)
    add.add_argument("--outcome", help="Human-reported observed outcome")
    for command in ("history", "current"):
        sub = commands.add_parser(command)
        sub.add_argument("project")
        sub.add_argument("--as-of")
    args = parser.parse_args()
    try:
        with closing(open_journal(args.db)) as conn:
            if args.command == "record":
                result = {"id": record(conn, project=args.project, hypothesis=args.hypothesis,
                    supporting=args.support, contradicting=args.contradict,
                    questions=args.question, confidence=args.confidence,
                    reason=args.reason, outcome=args.outcome)}
            else:
                result = history(conn, args.project, as_of=args.as_of)
                if args.command == "current":
                    result = result[-1] if result else None
            print(json.dumps(result, indent=2, ensure_ascii=True))
    except (ValueError, sqlite3.Error, OSError) as exc:
        parser.exit(2, f"{exc}\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

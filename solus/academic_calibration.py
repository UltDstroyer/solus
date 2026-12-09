"""Manual binary academic forecast calibration; no model or agent integration."""
import argparse
from contextlib import closing
from datetime import datetime, timezone
import json
import math
import sqlite3

from .academic_journal import open_journal


def open_calibration(path):
    conn = open_journal(path)
    conn.executescript("""
        CREATE TABLE IF NOT EXISTS academic_forecasts (
            event TEXT PRIMARY KEY NOT NULL,
            revision_id INTEGER UNIQUE NOT NULL REFERENCES revisions(id),
            probability REAL NOT NULL CHECK(probability BETWEEN 0 AND 1),
            registered_at TEXT NOT NULL,
            outcome INTEGER CHECK(outcome IN (0,1)),
            resolved_at TEXT,
            outcome_source TEXT
        );
    """)
    return conn


def now():
    return datetime.now(timezone.utc).isoformat(timespec="microseconds")


def register(conn, event, revision_id):
    """Freeze one pre-outcome forecast per academic event."""
    if not isinstance(event, str) or not event.strip() or len(event) > 200:
        raise ValueError("Provide a unique academic event identifier")
    with conn:
        conn.execute("BEGIN IMMEDIATE")
        row = conn.execute("SELECT confidence, outcome FROM revisions WHERE id=?",
                           (revision_id,)).fetchone()
        if row is None or row["confidence"] is None or row["outcome"] is not None:
            raise ValueError("An unresolved journal revision with confidence is required")
        p = row["confidence"] / 100
        if not math.isfinite(p) or not 0 <= p <= 1:
            raise ValueError("Invalid confidence")
        conn.execute("INSERT INTO academic_forecasts(event,revision_id,probability,registered_at) VALUES(?,?,?,?)",
                     (event, revision_id, p, now()))


def resolve(conn, event, outcome, source):
    """Manually report a binary outcome; never change the original forecast."""
    if type(outcome) is not int or outcome not in (0, 1):
        raise ValueError("Outcome must be 0 or 1")
    if not isinstance(source, str) or not source.strip() or len(source) > 2000:
        raise ValueError("Provide an academic outcome source")
    with conn:
        cursor = conn.execute("""UPDATE academic_forecasts
            SET outcome=?,resolved_at=?,outcome_source=?
            WHERE event=? AND outcome IS NULL""", (outcome, now(), source, event))
        if cursor.rowcount != 1:
            raise ValueError("Forecast is missing or already resolved")


def report(conn, *, as_of=None, project=None):
    filters, params = [], []
    if as_of is not None:
        cutoff = datetime.fromisoformat(as_of)
        if cutoff.tzinfo is None or cutoff.utcoffset() is None:
            raise ValueError("Cutoff needs a timezone")
        cutoff = cutoff.astimezone(timezone.utc).isoformat(timespec="microseconds")
        filters.append("f.registered_at<=?")
        params.append(cutoff)
    if project is not None:
        filters.append("r.project=?")
        params.append(project)
    sql = """SELECT f.* FROM academic_forecasts f
             JOIN revisions r ON r.id=f.revision_id"""
    if filters:
        sql += " WHERE " + " AND ".join(filters)
    rows = conn.execute(sql, params).fetchall()
    pairs = [(r["probability"], r["outcome"]) for r in rows
             if r["outcome"] is not None and (as_of is None or r["resolved_at"] <= cutoff)]
    n = len(pairs)
    bins = []
    for i in range(10):
        members = [(p, y) for p, y in pairs if min(9, int(p*10)) == i]
        count = len(members)
        mean = sum(p for p, _ in members)/count if count else None
        observed = sum(y for _, y in members)/count if count else None
        bins.append({"lower": i/10, "upper": (i+1)/10, "count": count,
                     "mean_probability": mean, "observed_frequency": observed,
                     "gap": mean-observed if count else None})
    return {"registered": len(rows), "resolved": n, "pending": len(rows)-n,
            "brier_score": sum((p-y)**2 for p,y in pairs)/n if n else None,
            "mean_probability": sum(p for p,_ in pairs)/n if n else None,
            "observed_frequency": sum(y for _,y in pairs)/n if n else None,
            "ece": sum(b["count"]*abs(b["gap"]) for b in bins if b["count"])/n if n else None,
            "bins": bins, "note": "Descriptive only; small samples are unreliable. Outcomes are human-reported."}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--db", required=True)
    sub = parser.add_subparsers(dest="command", required=True)
    add = sub.add_parser("register")
    add.add_argument("event")
    add.add_argument("revision_id", type=int)
    result = sub.add_parser("resolve")
    result.add_argument("event")
    result.add_argument("outcome", type=int, choices=(0,1))
    result.add_argument("--source", required=True)
    stats = sub.add_parser("report")
    stats.add_argument("--as-of")
    stats.add_argument("--project")
    args = parser.parse_args()
    try:
        with closing(open_calibration(args.db)) as conn:
            if args.command == "register":
                register(conn, args.event, args.revision_id)
                value = {"registered": args.event}
            elif args.command == "resolve":
                resolve(conn, args.event, args.outcome, args.source)
                value = {"resolved": args.event}
            else:
                value = report(conn, as_of=args.as_of, project=args.project)
            print(json.dumps(value, indent=2))
    except (ValueError, sqlite3.Error, OSError) as exc:
        parser.exit(2, str(exc) + "\n")


if __name__ == "__main__":
    main()

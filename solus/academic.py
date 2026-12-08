"""Local, auditable academic forecasts. No LLM-generated probabilities."""
from __future__ import annotations

import csv
from datetime import date
import hashlib
import json
import math
import statistics
from uuid import uuid4

LEDGER = "academic-v1.json"
KINDS = ("exam", "quiz", "assignment", "course", "practice")
TARGETS = KINDS[:-1]
FIELDS = ("date", "course", "topic", "kind", "score", "source")
MIN_CALIBRATION = 10


def _date(value):
    return date.fromisoformat(value).isoformat()


def _name(value):
    if not isinstance(value, str):
        raise ValueError("Expected text")
    value = " ".join(value.split()).casefold()
    if len(value) > 200:
        raise ValueError("Course/topic too long")
    return value


def _score(value):
    n = float(value)
    if not math.isfinite(n) or not 0 <= n <= 100:
        raise ValueError("Score must be a percentage from 0 to 100")
    return n


def state(store):
    data = store.read_json(LEDGER)
    if data is None:
        return {"version": 1, "grades": {}, "forecasts": {}}
    if (not isinstance(data, dict) or data.get("version") != 1
            or not isinstance(data.get("grades"), dict)
            or not isinstance(data.get("forecasts"), dict)):
        raise ValueError("Unrecognized academic ledger")
    return data


def grade(day, course, topic, kind, score, source):
    course, topic = _name(course), _name(topic)
    if not course or kind not in KINDS:
        raise ValueError("Course and valid grade kind required")
    if not isinstance(source, str) or not source.strip() or len(source) > 500:
        raise ValueError("Provide a source or assessment identifier")
    row = dict(date=_date(day), course=course, topic=topic, kind=kind,
               score=_score(score), source=source.strip())
    # The same source can be reimported idempotently; conflicting values require correction.
    identity = [row[key] for key in ("date", "course", "topic", "kind", "source")]
    row["id"] = hashlib.sha256(json.dumps(identity).encode()).hexdigest()[:24]
    return row


def _insert(data, row):
    previous = data["grades"].get(row["id"])
    if previous is not None and previous != row:
        raise ValueError("Conflicting score for existing assessment; correct it first")
    data["grades"][row["id"]] = row


def import_csv(store, stream):
    reader = csv.DictReader(stream)
    if not reader.fieldnames or set(reader.fieldnames) != set(FIELDS) or len(reader.fieldnames) != len(FIELDS):
        raise ValueError("CSV requires exactly: " + ",".join(FIELDS))
    # Validate the complete batch before writing anything.
    rows = []
    for line, row in enumerate(reader, 2):
        try:
            if None in row or any(row[k] is None for k in FIELDS):
                raise ValueError("Incorrect field count")
            rows.append(grade(*(row[k] for k in FIELDS)))
        except (ValueError, TypeError) as exc:
            raise ValueError(f"CSV line {line}: {exc}") from exc
    with store.lock():
        data = state(store)
        before = len(data["grades"])
        for row in rows:
            _insert(data, row)
        store.write_json(LEDGER, data)
        return {"read": len(rows), "added": len(data["grades"]) - before}


def record(store, row):
    with store.lock():
        data = state(store)
        _insert(data, row)
        store.write_json(LEDGER, data)
    return row


def correct(store, identifier, score):
    with store.lock():
        data = state(store)
        row = data["grades"].get(identifier)
        if row is None:
            raise ValueError("Unknown grade ID")
        row["score"] = _score(score)
        store.write_json(LEDGER, data)
        return row


def forget(store, identifier):
    with store.lock():
        data = state(store)
        if identifier not in data["grades"]:
            raise ValueError("Unknown grade ID")
        del data["grades"][identifier]
        # Delete predictions which incorporated this record, or were evaluated against it.
        # Historical calibration also depended on the full ledger; clear forecasts to
        # avoid retaining derived information about a forgotten grade.
        removed = len(data["forecasts"])
        data["forecasts"] = {}
        store.write_json(LEDGER, data)
        return {"forgotten": identifier, "forecasts_cleared": removed}


def _history(rows, before):
    return [r for r in rows if r["date"] < before]


def profile(rows, before=None):
    if before is not None:
        rows = _history(rows, _date(before))
    groups = {}
    for row in rows:
        key = (row["kind"], row["course"], row["topic"])
        groups.setdefault(key, []).append(row["score"])
    return [
        {"kind": k[0], "course": k[1], "topic": k[2], "count": len(v),
         "mean": round(statistics.mean(v), 2),
         "min": min(v), "max": max(v)}
        for k, v in sorted(groups.items())
    ]


def estimate(rows, course, topic, kind, before, practice=None):
    """Fixed baseline: equal weights within tier; closer history has more weight.
    A topic-specific forecast uses only matching topic marks, never a whole exam
    score as proof of mastery of an individual topic.
    """
    if kind not in TARGETS:
        raise ValueError("Invalid forecast kind")
    before = _date(before)
    course, topic = _name(course), _name(topic)
    if not course:
        raise ValueError("Course required")
    prior = _history(rows, before)
    matches = [r for r in prior if r["kind"] == kind and r["topic"] == topic]
    weighted = [(r, 4 if r["course"] == course else 1) for r in matches]
    practices = [r for r in prior if r["kind"] == "practice"
                 and r["course"] == course and r["topic"] == topic]
    # Use the latest prior practice only, and keep practice separate from actual grades.
    # If multiple scores share that date, average them rather than selecting arbitrarily.
    last = max((r["date"] for r in practices), default=None)
    latest = [r for r in practices if r["date"] == last]
    pscore = _score(practice) if practice is not None else (
        statistics.mean(r["score"] for r in latest) if latest else None)
    total = sum(w for _, w in weighted)
    weighted_sum = sum(r["score"] * w for r, w in weighted)
    # An explicit practice score is one provisional, high-relevance observation,
    # not a fitted coefficient or an independent actual grade.
    if pscore is not None:
        weighted_sum += 4 * pscore
        total += 4
    return {
        "estimate": round(weighted_sum / total, 2) if total else None,
        "actual_count": len(matches),
        "same_course_count": sum(r["course"] == course for r in matches),
        "practice_score": pscore,
        "practice_override": practice is not None,
        "grade_ids": [r["id"] for r in matches] + ([] if practice is not None else [r["id"] for r in latest]),
    }


def backtest(rows, *, before=None, course=None, topic=None, kind=None):
    """Walk forward in date order. Same-day results never leak into a forecast."""
    if before is not None:
        rows = _history(rows, _date(before))
    results = []
    for r in sorted(rows, key=lambda x: (x["date"], x["id"])):
        if r["kind"] not in TARGETS:
            continue
        if course is not None and r["course"] != _name(course):
            continue
        if topic is not None and r["topic"] != _name(topic):
            continue
        if kind is not None and r["kind"] != kind:
            continue
        pred = estimate(rows, r["course"], r["topic"], r["kind"], r["date"])
        if pred["estimate"] is None:
            continue
        results.append(dict(id=r["id"], date=r["date"], course=r["course"],
                            topic=r["topic"], kind=r["kind"], predicted=pred["estimate"],
                            actual=r["score"], error=round(pred["estimate"] - r["score"], 2),
                            has_practice=pred["practice_score"] is not None,
                            grade_ids=pred["grade_ids"]))
    return results


def metrics(results):
    errors = [abs(r["error"]) for r in results]
    n = len(errors)
    return {"count": n, "mae": round(statistics.mean(errors), 2) if n else None,
            "within_10_percent_points": round(100 * sum(e <= 10 for e in errors) / n, 2)
            if n else None}


def forecast(rows, course, topic, kind, before, practice=None):
    day, course, topic = _date(before), _name(course), _name(topic)
    baseline = estimate(rows, course, topic, kind, day, practice)
    history = backtest(rows, before=day, course=course, topic=topic, kind=kind)
    history = [r for r in history if r["has_practice"] == (baseline["practice_score"] is not None)]
    errors = sorted(abs(r["error"]) for r in history)
    n = len(errors)
    # Empirical reliability, not a guaranteed probability for the next assessment.
    # Explicit practice overrides have not been validated against this historical protocol.
    supported = baseline["estimate"] is not None and n >= MIN_CALIBRATION and practice is None
    interval = None
    if supported:
        # Conservative order statistic for an 80% target; temporal drift can reduce coverage.
        rank = min(n, math.ceil(0.8 * (n + 1)))
        radius = errors[rank - 1]
        p = baseline["estimate"]
        interval = [round(max(0, p - radius), 2), round(min(100, p + radius), 2)]
    return dict(baseline, date=day, course=course, topic=topic, kind=kind,
                interval_80_target=interval,
                confidence_within_10_points=metrics(history)["within_10_percent_points"] if supported else None,
                calibration_count=n, calibration_grade_ids=[r["id"] for r in history],
                calibration_mae=metrics(history)["mae"],
                method="fixed weighted historical mean; latest practice as provisional observation",
                confidence_note=("Historical hit rate within +/-10 percentage points; not a guarantee."
                                 if supported else "Insufficient comparable historical errors or unvalidated practice override; confidence unavailable."))


def save_forecast(store, course, topic, kind, before, practice=None, evidence=None):
    with store.lock():
        data = state(store)
        row = forecast(list(data["grades"].values()), course, topic, kind, before, practice)
        row["id"] = uuid4().hex
        row["evidence"] = evidence or {}
        row["outcome_id"] = None
        data["forecasts"][row["id"]] = row
        store.write_json(LEDGER, data)
        return row


def resolve(store, identifier, day, score, source):
    with store.lock():
        data = state(store)
        pred = data["forecasts"].get(identifier)
        if pred is None or pred["outcome_id"] is not None:
            raise ValueError("Unknown or already resolved forecast")
        row = grade(day, pred["course"], pred["topic"], pred["kind"], score, source)
        if row["date"] < pred["date"]:
            raise ValueError("Outcome predates forecast")
        if any(p["outcome_id"] == row["id"] for p in data["forecasts"].values()):
            raise ValueError("Outcome is already linked to another forecast")
        _insert(data, row)
        pred["outcome_id"] = row["id"]
        store.write_json(LEDGER, data)
        return {"forecast_id": identifier, "grade": row,
                "error": round(pred["estimate"] - row["score"], 2) if pred["estimate"] is not None else None}


def add_parser(commands):
    root = commands.add_parser("academic", help="private grade history and forecasts")
    subs = root.add_subparsers(dest="academic_command", required=True)
    add = subs.add_parser("record")
    add.add_argument("--date", required=True)
    add.add_argument("--course", required=True)
    add.add_argument("--topic", default="")
    add.add_argument("--kind", choices=KINDS, required=True)
    add.add_argument("--score", required=True, type=float)
    add.add_argument("--source", required=True)
    subs.add_parser("import", help="read CSV from stdin")
    subs.add_parser("list")
    p = subs.add_parser("profile")
    p.add_argument("--before")
    p = subs.add_parser("predict")
    p.add_argument("--course", required=True)
    p.add_argument("--topic", default="")
    p.add_argument("--kind", choices=TARGETS, default="exam")
    p.add_argument("--before", default=date.today().isoformat())
    p.add_argument("--practice-score", type=float)
    p.add_argument("--notes", action="store_true", help="retrieve related notes as contextual evidence, not measured mastery")
    p = subs.add_parser("backtest")
    p.add_argument("--before")
    p.add_argument("--course")
    p.add_argument("--topic")
    p.add_argument("--kind", choices=TARGETS)
    p = subs.add_parser("resolve")
    p.add_argument("id")
    p.add_argument("--date", required=True)
    p.add_argument("--score", type=float, required=True)
    p.add_argument("--source", required=True)
    p = subs.add_parser("correct")
    p.add_argument("id")
    p.add_argument("--score", type=float, required=True)
    p = subs.add_parser("forget")
    p.add_argument("id")
    subs.add_parser("forecasts")


def dispatch(store, conf, args, ask, stdin):
    cmd = args.academic_command
    if cmd == "record":
        return record(store, grade(args.date, args.course, args.topic, args.kind, args.score, args.source))
    if cmd == "import":
        return import_csv(store, stdin)
    if cmd == "correct":
        return correct(store, args.id, args.score)
    if cmd == "forget":
        return forget(store, args.id)
    if cmd == "resolve":
        return resolve(store, args.id, args.date, args.score, args.source)
    if cmd == "predict":
        evidence = {}
        if args.notes:
            # Current notes cannot be used as historical numerical observations.
            report = ask(store, conf, f"{args.course} {args.topic}".strip(), mode="deep", learn=False)
            evidence = {"trace": report.get("evidence"), "passages": report.get("used", []),
                        "gaps": report.get("gaps", []),
                        "note": "Current contextual notes only; not used in the numeric forecast or backtest."}
        return save_forecast(store, args.course, args.topic, args.kind,
                             args.before, args.practice_score, evidence)
    with store.lock():
        data = state(store)
    rows = list(data["grades"].values())
    if cmd == "list":
        return rows
    if cmd == "profile":
        return profile(rows, args.before)
    if cmd == "backtest":
        results = backtest(rows, before=args.before, course=args.course,
                           topic=args.topic, kind=args.kind)
        return {"metrics": metrics(results), "results": results}
    if cmd == "forecasts":
        forecasts = list(data["forecasts"].values())
        evaluated = [{"error": p["estimate"] - data["grades"][p["outcome_id"]]["score"]}
                     for p in forecasts if p["estimate"] is not None and p["outcome_id"] in data["grades"]]
        return {"metrics": metrics(evaluated), "forecasts": forecasts}
    raise ValueError("Unknown academic command")

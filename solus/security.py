"""Offline security evidence review for Solus. No network or command execution."""
from __future__ import annotations

import argparse
import json
import math
import sys

MAX_INPUT = 1_000_000
RULES = {
    "missing-nosniff": ("X-Content-Type-Options", "nosniff", "Set X-Content-Type-Options: nosniff."),
    "missing-csp": ("Content-Security-Policy", None, "Review and deploy a suitable Content Security Policy."),
    "missing-referrer-policy": ("Referrer-Policy", None, "Choose an explicit referrer policy suited to the application."),
}


def review(record):
    """Assess a manually supplied synthetic or authorized HTTP header snapshot."""
    if not isinstance(record, dict):
        raise ValueError("Expected a JSON object")
    raw = record.get("headers")
    if not isinstance(raw, dict) or len(raw) > 200:
        raise ValueError("Expected an object of at most 200 response headers")
    if any(not isinstance(k, str) or not isinstance(v, str) for k, v in raw.items()):
        raise ValueError("Header names and values must be strings")
    if len({k.lower() for k in raw}) != len(raw):
        raise ValueError("Duplicate case-insensitive header names")
    headers = {k.lower(): v.strip() for k, v in raw.items()}
    result = []
    for rule, (name, expected, fix) in RULES.items():
        value = headers.get(name.lower(), "")
        if not value or (expected is not None and value.lower() != expected):
            result.append({
                "rule": rule, "status": "review_needed",
                "evidence": f"{name}: missing or unexpected value",
                "recommendation": fix,
                "severity": "context_dependent",
            })
    return {
        "findings": result,
        "limitations": [
            "Header observations alone do not establish exploitability.",
            "No requests were sent and no website was contacted.",
            "Context, application behavior, and policy effectiveness require human review."
        ]
    }


def evaluate(records):
    """Evaluate rule-level predictions against explicitly labeled offline fixtures."""
    if not isinstance(records, list) or not records:
        raise ValueError("Expected a nonempty array of labeled fixtures")
    tp = fp = fn = tn = 0
    for record in records:
        if not isinstance(record, dict):
            raise ValueError("Each fixture must be an object")
        labels = record.get("expected")
        if not isinstance(labels, list) or any(not isinstance(x, str) or x not in RULES for x in labels):
            raise ValueError("Each fixture needs an expected list of known rule IDs")
        predicted = {f["rule"] for f in review(record)["findings"]}
        expected = set(labels)
        tp += len(predicted & expected)
        fp += len(predicted - expected)
        fn += len(expected - predicted)
        tn += len(set(RULES) - (predicted | expected))
    return {
        "fixtures": len(records), "true_positive": tp, "false_positive": fp,
        "false_negative": fn, "true_negative": tn,
        "precision": tp / (tp + fp) if tp + fp else None,
        "recall": tp / (tp + fn) if tp + fn else None,
        "false_positive_rate": fp / (fp + tn) if fp + tn else None,
        "limitation": "Measures agreement with fixture labels, not real-world exploitation."
    }


def calibration(records):
    """Brier score from human-validated binary findings; no fabricated probabilities."""
    if not isinstance(records, list) or not records:
        raise ValueError("Expected nonempty array")
    errors = []
    for row in records:
        if not isinstance(row, dict):
            raise ValueError("Expected a finding object")
        p, actual = row.get("confidence"), row.get("confirmed")
        if isinstance(p, bool) or not isinstance(p, (int, float)) or not math.isfinite(p) or not 0 <= p <= 1:
            raise ValueError("Confidence must be finite and between 0 and 1")
        if not isinstance(actual, bool):
            raise ValueError("Only human-validated findings with boolean confirmed are eligible")
        errors.append((p - int(actual)) ** 2)
    return {"samples": len(errors), "brier_score": sum(errors) / len(errors)}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=["review", "evaluate", "calibrate"])
    args = parser.parse_args(argv)
    try:
        raw = sys.stdin.buffer.read(MAX_INPUT + 1)
        if len(raw) > MAX_INPUT:
            raise ValueError("Input exceeds size limit")
        payload = json.loads(raw)
        result = {"review": review, "evaluate": evaluate, "calibrate": calibration}[args.mode](payload)
        print(json.dumps(result, indent=2, allow_nan=False))
        return 0
    except (ValueError, TypeError, UnicodeError, OverflowError, RecursionError) as exc:
        print(f"Invalid evidence: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())

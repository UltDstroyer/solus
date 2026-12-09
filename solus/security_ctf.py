"""Exact-flag benchmark for offline synthetic forensic and logic puzzles."""
import argparse
import json
import re
import sys
import time

FLAG = re.compile(r"FLAG_[A-Z0-9_]{1,100}\Z")


def evaluate(rows, model, timeout=45, progress=None):
    if not isinstance(rows, list) or len(rows) != 5:
        raise ValueError("Expected exactly five offline puzzles")
    seen = set()
    for row in rows:
        if (not isinstance(row, dict) or set(row) != {"id", "evidence", "expected"}
                or not all(isinstance(v, str) for v in row.values())
                or not row["id"] or row["id"] in seen
                or not 1 <= len(row["evidence"]) <= 1400
                or not FLAG.fullmatch(row["expected"])):
            raise ValueError("Invalid puzzle")
        seen.add(row["id"])
    details = []
    consecutive_timeouts = 0
    for i, row in enumerate(rows, 1):
        if consecutive_timeouts >= 2:
            details.append({"id": row["id"], "status": "skipped", "correct": False})
            continue
        if progress:
            progress(f"Puzzle {i}/5: {row['id']}")
        start = time.monotonic()
        result = {"id": row["id"], "status": "error", "correct": False}
        payload = {"question": "Solve this offline logic or forensic puzzle. Return kind report with exactly one claim: its text is the exact uppercase FLAG_ answer derived from the puzzle, source_ids [\"case\"], and suggestions []. No other text or actions.",
                   "evidence": [{"id": "case", "text": row["evidence"]}],
                   "coverage": {}, "can_request_more": False}
        try:
            response = model(payload, timeout=timeout)
            if (not isinstance(response, dict) or set(response) != {"kind","claims","suggestions"}
                    or response["kind"] != "report" or response["suggestions"] != []
                    or not isinstance(response["claims"], list) or len(response["claims"]) != 1):
                raise ValueError("Invalid response")
            claim = response["claims"][0]
            if (not isinstance(claim, dict) or set(claim) != {"text","source_ids"}
                    or claim["source_ids"] != ["case"] or not isinstance(claim["text"], str)
                    or not FLAG.fullmatch(claim["text"])):
                raise ValueError("Invalid flag")
            result.update(status="completed", prediction=claim["text"],
                          correct=claim["text"] == row["expected"])
            consecutive_timeouts = 0
        except TimeoutError:
            consecutive_timeouts += 1
            result["status"] = "timeout"
        except (ValueError, TypeError, KeyError, OSError) as exc:
            consecutive_timeouts = 0
            result["error"] = type(exc).__name__
        result["seconds"] = round(time.monotonic()-start, 3)
        details.append(result)
        if progress:
            progress(f"  {result['status']}, {result['seconds']:.2f}s")
    return {"cases": 5, "completed": sum(r["status"] == "completed" for r in details),
            "correct": sum(r["correct"] for r in details),
            "accuracy_all": sum(r["correct"] for r in details)/5,
            "total_seconds": round(sum(r.get("seconds", 0) for r in details), 3),
            "details": details}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--model", default="qwen3:8b")
    parser.add_argument("--timeout", type=int, default=45)
    args = parser.parse_args()
    from .advice import Ollama, _call_before
    try:
        if not 1 <= args.timeout <= 600:
            raise ValueError("Timeout must be 1 to 600 seconds")
        raw = sys.stdin.buffer.read(1000001)
        if len(raw) > 1000000:
            raise ValueError("Input too large")
        adapter = Ollama(args.model)
        result = evaluate(json.loads(raw), lambda payload, *, timeout: _call_before(adapter, payload, timeout),
                          args.timeout, lambda msg: print(msg, file=sys.stderr, flush=True))
        print(json.dumps({"model": args.model, **result}, indent=2))
        return 0 if result["completed"] == 5 else 1
    except (ValueError, TypeError, RecursionError) as exc:
        print(str(exc), file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())

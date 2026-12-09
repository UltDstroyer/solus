"""Exact-flag benchmark for offline synthetic forensic and logic puzzles."""
import argparse
import json
import os
from contextlib import nullcontext
import re
import sys
import time

FLAG = re.compile(r"FLAG_[A-Z0-9_]{1,100}\Z")


def evaluate(rows, model, timeout=45, progress=None, checkpoint=None):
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
            skipped = {"id": row["id"], "status": "skipped", "correct": False}
            details.append(skipped)
            if checkpoint:
                checkpoint(skipped)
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
            if isinstance(response, dict):
                response = dict(response)
                diagnostics = response.pop("_diagnostics", None)
                if diagnostics is not None:
                    result["diagnostics"] = diagnostics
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
            result["error"] = getattr(exc, "code", type(exc).__name__)
            if hasattr(exc, "diagnostics"):
                result["diagnostics"] = exc.diagnostics
        result["seconds"] = round(time.monotonic()-start, 3)
        details.append(result)
        if checkpoint:
            checkpoint(result)
        if progress:
            reason = result.get("error", "")
            tokens = result.get("diagnostics", {}).get("eval_count", "?")
            progress(f"  {result['status']} {reason}, {result['seconds']:.2f}s, tokens={tokens}")
    return {"cases": 5, "completed": sum(r["status"] == "completed" for r in details),
            "correct": sum(r["correct"] for r in details),
            "accuracy_all": sum(r["correct"] for r in details)/5,
            "total_seconds": round(sum(r.get("seconds", 0) for r in details), 3),
            "details": details}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--model", default="qwen3:8b")
    parser.add_argument("--timeout", type=int, default=45)
    parser.add_argument("--num-predict", type=int, default=1200)
    parser.add_argument("--no-think", action="store_true")
    parser.add_argument("--self-check", action="store_true", help="Run one arithmetic check instead of the benchmark")
    parser.add_argument("--journal", help="Create a new JSONL results file; refuses to overwrite")
    args = parser.parse_args()
    from .advice import _call_before
    from .ctf_output import PuzzleOllama
    try:
        if not 1 <= args.timeout <= 600:
            raise ValueError("Timeout must be 1 to 600 seconds")
        if not 64 <= args.num_predict <= 4096:
            raise ValueError("Token limit must be 64 to 4096")
        adapter = PuzzleOllama(args.model, num_predict=args.num_predict, think=not args.no_think)
        def model(payload, *, timeout):
            return _call_before(adapter, payload, timeout)
        if args.self_check:
            response = model({"evidence": [{"id": "case", "text": "Compute 7 times 8. Return FLAG_ followed by the decimal result."}]}, timeout=args.timeout)
            correct = response["claims"][0]["text"] == "FLAG_56"
            print(json.dumps({"self_check": correct, "diagnostics": response.get("_diagnostics")}, indent=2))
            return 0 if correct else 1
        raw = sys.stdin.buffer.read(1000001)
        if len(raw) > 1000000:
            raise ValueError("Input too large")
        with (open(args.journal, "x", encoding="utf-8") if args.journal else nullcontext()) as journal:
            def checkpoint(row):
                if journal is not None:
                    journal.write(json.dumps(row, allow_nan=False) + "\\n")
                    journal.flush()
                    os.fsync(journal.fileno())
            result = evaluate(json.loads(raw), model, args.timeout,
                              lambda msg: print(msg, file=sys.stderr, flush=True), checkpoint)
        print(json.dumps({"model": args.model, **result}, indent=2))
        return 0 if result["completed"] == 5 else 1
    except (ValueError, TypeError, RecursionError, OSError) as exc:
        print(json.dumps({"error": getattr(exc, "code", type(exc).__name__),
                          "message": str(exc), "diagnostics": getattr(exc, "diagnostics", None)}), file=sys.stderr)
        return 2
    except KeyboardInterrupt:
        print("Interrupted; completed journal rows retained if requested.", file=sys.stderr)
        return 130


if __name__ == "__main__":
    raise SystemExit(main())

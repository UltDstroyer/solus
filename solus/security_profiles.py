"""Model profiles for offline security classification benchmarks."""
import argparse
import json
import sys
from .security_reasoning import classify, load_cases

PROFILES = {"deep": ("qwen3:32b", 180), "fast": ("qwen3:8b", 45)}


def evaluate(rows, profiles, factory, overrides=None):
    load_cases(rows)
    if not profiles or len(set(profiles)) != len(profiles) or any(p not in PROFILES for p in profiles):
        raise ValueError("Unknown or repeated profile")
    overrides = overrides or {}
    results = {}
    for profile in profiles:
        default, budget = PROFILES[profile]
        name = overrides.get(profile, default)
        model = factory(name)
        details = []
        for row in rows:
            result = classify(row["evidence"], model, knowledge=True, timeout=budget, retries=1)
            details.append({"id": row["id"], "expected": row["expected"], **result})
        completed = sum(r["prediction"] is not None for r in details)
        correct = sum(r["prediction"] == r["expected"] for r in details)
        results[profile] = {"model": name, "case_budget_seconds": budget, "cases": len(rows),
                            "completed": completed, "correct": correct,
                            "accuracy_all": correct / len(rows),
                            "accuracy_completed": correct / completed if completed else None,
                            "total_seconds": round(sum(r["seconds"] for r in details), 3),
                            "details": details}
    return results


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--profile", choices=("deep", "fast", "both"), default="deep")
    parser.add_argument("--deep-model", default=PROFILES["deep"][0])
    parser.add_argument("--fast-model", default=PROFILES["fast"][0])
    args = parser.parse_args()
    from .advice import Ollama, _call_before
    def factory(name):
        adapter = Ollama(name)
        return lambda payload, *, timeout: _call_before(adapter, payload, timeout)
    try:
        raw = sys.stdin.buffer.read(1000001)
        if len(raw) > 1000000:
            raise ValueError("Input too large")
        profiles = ["fast", "deep"] if args.profile == "both" else [args.profile]
        result = evaluate(json.loads(raw), profiles, factory,
                          {"deep": args.deep_model, "fast": args.fast_model})
        print(json.dumps(result, indent=2, allow_nan=False))
        return 0 if all(v["completed"] == v["cases"] for v in result.values()) else 1
    except (ValueError, TypeError, RecursionError) as exc:
        print(str(exc), file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())

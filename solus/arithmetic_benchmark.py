"""Five ordinary arithmetic problems with independently computed reference answers.

This standalone offline benchmark provides no execution tools or target access
to the model. It does not alter the security agent or its configuration.
"""
import argparse
import json
import math
import sys
import time
from fractions import Fraction


def problems():
    # All answers are nonnegative integers. Reference calculations are kept
    # separate from the text that is supplied to the model.
    subtotal = 3 * 1299 + 2 * 475
    discount = Fraction(subtotal * 15, 100)
    # Round the final amount to the nearest cent, ties upward.
    invoice = int(Fraction(subtotal) - discount + Fraction(1, 2))
    arrangements = math.comb(12, 4) - math.comb(8, 4)
    probability = Fraction(math.comb(5, 2) * math.comb(7, 1), math.comb(12, 3))
    values = [2, 3]
    for _ in range(6):
        values.append(2 * values[-1] + values[-2])
    area = 24 * 19 - 7 * 5 - 3 * 4
    entries = [
        ("invoice", "Buy three items at 1299 cents each and two at 475 cents each. Apply a 15 percent discount to the subtotal, then round the final total to the nearest cent, ties upward. Give the final integer number of cents.", invoice),
        ("selection", "A collection contains 12 distinct books, including 4 science books. How many unordered selections of exactly 4 books contain at least one science book?", arrangements),
        ("probability", "A bag contains 5 red and 7 blue marbles. Draw 3 without replacement. Express the probability of exactly 2 red marbles as a reduced fraction. Give the sum of the numerator and denominator.", probability.numerator + probability.denominator),
        ("sequence", "A sequence starts with a1=2 and a2=3. For every subsequent term, multiply the preceding term by two and add the term before it. Give a8.", values[-1]),
        ("area", "A rectangular sheet measures 24 by 19 centimeters. Two nonoverlapping rectangles measuring 7 by 5 and 3 by 4 centimeters are removed entirely from it. Give the remaining area in square centimeters.", area),
    ]
    return [{"id": name, "evidence": text + " Return FLAG_ followed by the integer answer, using digits only.",
             "expected": f"FLAG_{answer}"} for name, text, answer in entries]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--reference-only", action="store_true")
    parser.add_argument("--model", default="qwen3:8b")
    parser.add_argument("--timeout", type=int, default=45)
    args = parser.parse_args()
    start = time.monotonic()
    rows = problems()
    report = {"reference": {r["id"]: r["expected"] for r in rows},
              "reference_seconds": round(time.monotonic() - start, 6)}
    if not args.reference_only:
        if not 1 <= args.timeout <= 120:
            parser.error("timeout must be between 1 and 120 seconds")
        from .advice import _call_before
        from .ctf_output import PuzzleOllama
        from .security_ctf import evaluate
        adapter = PuzzleOllama(args.model, num_predict=1200, think=False)
        report["model"] = args.model
        report["model_results"] = evaluate(
            rows, lambda payload, *, timeout: _call_before(adapter, payload, timeout),
            timeout=args.timeout, progress=lambda s: print(s, file=sys.stderr, flush=True))
    print(json.dumps(report, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

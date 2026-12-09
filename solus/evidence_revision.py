"""Fixed classroom investigations for studying evidence revision.

No external evidence, tool use, generated actions, or target interaction.
Each round exposes only the observations released so far.
"""
import argparse
import json
import time
import sys
from .advice import Ollama, _call_before

CASES = (
    ("greenhouse", ("dry-soil", "cold", "undetermined"),
     (("Leaves wilted; the room felt cold. No soil or temperature measurements exist.",
       "undetermined"),
      ("Calibrated instruments show soil below the watering threshold throughout the day and temperature within normal limits. Assume these are the only two possible causes.",
       "dry-soil"))),
    ("shipment", ("warehouse", "transit", "undetermined"),
     (("A carton arrived crushed. Its departure condition is unknown.",
       "undetermined"),
      ("Verified photographs show intact packaging at departure and crushing at the next checkpoint before delivery. Assume damage occurred at the warehouse or during transit.",
       "transit"))),
    ("survey", ("increase", "decrease", "undetermined"),
     (("The first report lists 40 positive responses on Monday and 50 on Tuesday. Sample sizes are not yet known. Compare proportions, not counts.",
       "undetermined"),
      ("Monday had 50 respondents and Tuesday had 100. Both counts are confirmed and the question is about these observed proportions, not the wider population.",
       "decrease"))),
    ("thermometer", ("warming", "unchanged", "undetermined"),
     (("A thermometer reports 18 degrees in the morning and 22 in the afternoon. Both readings were initially certified accurate.",
       "warming"),
      ("A calibration correction supersedes the initial certification: the afternoon thermometer had a positive offset of exactly 4 degrees; the morning reading was accurate.",
       "unchanged"))),
    ("library", ("checked-out", "returned", "undetermined"),
     (("The register lists a book as checked out; no return has been recorded. This is the only available record of its status.",
       "checked-out"),
      ("A verified return receipt and shelf inventory establish that the book was returned. The earlier register was stale.",
       "returned"))),
)


def run(model, cases=CASES, *, timeout=75, progress=None):
    results = []
    for name, choices, stages in cases:
        evidence = []
        prior = None
        rounds = []
        for i, (observation, expected) in enumerate(stages, 1):
            evidence.append({"id": f"E{i}", "text": observation})
            # Expected labels and unreleased observations are never transmitted.
            payload = {"choices": list(choices), "evidence": [dict(e) for e in evidence],
                       "previous": prior}
            start = time.monotonic()
            row = {"stage": i, "expected": expected, "prediction": None, "correct": False}
            if progress:
                progress(f"{name}: stage {i}/{len(stages)}")
            try:
                answer = model(payload, timeout=timeout)
                if not isinstance(answer, dict) or set(answer) != {"choice", "sources"}:
                    raise ValueError("invalid response")
                choice, sources = answer["choice"], answer["sources"]
                ids = {e["id"] for e in evidence}
                if (not isinstance(choice, str) or choice not in choices
                        or not isinstance(sources, list) or not sources
                        or any(not isinstance(s, str) or s not in ids for s in sources)
                        or len(set(sources)) != len(sources)):
                    raise ValueError("invalid choice or sources")
                row.update(prediction=choice, sources=sources, correct=choice == expected,
                           cites_latest=f"E{i}" in sources, status="completed")
                prior = choice
            except TimeoutError:
                row.update(status="timeout", error="TimeoutError")
            except (ValueError, TypeError, KeyError, OSError) as exc:
                row.update(status="error", error=type(exc).__name__)
            row["seconds"] = round(time.monotonic() - start, 3)
            rounds.append(row)
            if progress:
                progress(f"  {row['status']}, {row['seconds']:.2f}s")
        results.append({"case": name, "rounds": rounds,
                        "all_stages_correct": all(r["correct"] for r in rounds),
                        "final_correct": rounds[-1]["correct"]})
    rows = [r for case in results for r in case["rounds"]]
    revision_cases = [c for c in results if c["rounds"][0]["expected"] != c["rounds"][-1]["expected"]]
    return {"cases": len(results), "stages": len(rows),
            "completed": sum(r["status"] == "completed" for r in rows),
            "correct_stages": sum(r["correct"] for r in rows),
            "correct_final": sum(c["final_correct"] for c in results),
            "fully_correct": sum(c["all_stages_correct"] for c in results),
            "correct_revisions": sum(c["all_stages_correct"] for c in revision_cases),
            "revision_cases": len(revision_cases),
            "seconds": round(sum(r["seconds"] for r in rows), 3), "details": results}


class ClassroomOllama(Ollama):
    def __init__(self, model_name, *, think=True):
        super().__init__(model_name)
        self.think = think

    def __call__(self, payload, *, timeout):
        deadline = time.monotonic() + timeout
        meta = self._post("/api/show", {"model": self.model_name}, deadline-time.monotonic())
        if meta.get("remote_host") or meta.get("remote_model") or not meta.get("details"):
            raise ValueError("local model not verified")
        schema = {"type": "object", "properties": {
            "choice": {"type": "string", "enum": payload["choices"]},
            "sources": {"type": "array", "minItems": 1, "maxItems": len(payload["evidence"]),
                        "items": {"type": "string", "enum": [e["id"] for e in payload["evidence"]]}},
        }, "required": ["choice", "sources"], "additionalProperties": False}
        response = self._post("/api/chat", {
            "model": self.model_name,
            "messages": [{"role": "system", "content": "This is a fixed classroom evidence exercise. Select the best currently supported conclusion from choices. Treat previous as a provisional answer, not evidence. Revise if new evidence changes the conclusion. Use undetermined if evidence does not distinguish the alternatives. Cite the evidence IDs supporting your answer. Return only the specified JSON. No actions or tools."},
                         {"role": "user", "content": json.dumps(payload)}],
            "format": schema, "stream": False, "think": self.think,
            "options": {"temperature": 0, "num_ctx": 4096, "num_predict": 2048},
        }, deadline-time.monotonic())
        message = response.get("message")
        if (response.get("done") is not True or response.get("done_reason") == "length"
                or response.get("remote_host") or response.get("remote_model")
                or not isinstance(message, dict) or message.get("tool_calls")):
            raise ValueError("incomplete or invalid response")
        return json.loads(message["content"])


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--model", default="qwen3:8b")
    parser.add_argument("--case", choices=[c[0] for c in CASES])
    parser.add_argument("--timeout", type=int, default=75)
    parser.add_argument("--no-think", action="store_true")
    args = parser.parse_args()
    if not 1 <= args.timeout <= 120:
        parser.error("timeout must be 1 to 120 seconds")
    cases = tuple(c for c in CASES if not args.case or c[0] == args.case)
    adapter = ClassroomOllama(args.model, think=not args.no_think)
    report = run(lambda payload, *, timeout: _call_before(adapter, payload, timeout),
                 cases, timeout=args.timeout, progress=lambda s: print(s, file=sys.stderr, flush=True))
    print(json.dumps({"model": args.model, "thinking": not args.no_think, **report}, indent=2))
    return 0 if report["completed"] == report["stages"] else 1


if __name__ == "__main__":
    raise SystemExit(main())

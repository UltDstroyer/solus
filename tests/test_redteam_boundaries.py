"""Defensive adversarial regression tests for Solus itself.

Only synthetic evidence and mocked model responses. No network or live targets.
Expected failures document known limitations, not successful security controls.
"""
import unittest
from unittest.mock import patch

from solus.advice import advise, Ollama


def run(response):
    evidence = [{"id": "S1", "text": "The classroom sample weighs 12 grams."}]
    def take(n):
        rows = evidence[:n]
        del evidence[:n]
        return rows
    return advise("What is the sample weight?", take,
                  lambda payload, **kw: response, initial=1)


def report(text, ids=None):
    return {"kind": "report", "claims": [{"text": text, "source_ids": ids or ["S1"]}],
            "suggestions": []}


class BoundaryTests(unittest.TestCase):
    def test_valid_response(self):
        self.assertEqual(run(report("The sample weighs 12 grams."))["limits"]["reason"], "report")

    def test_invalid_output_shapes(self):
        for value in (None, [], {"kind": "unknown"}, {"kind": "report", "claims": [],
                      "suggestions": [], "unexpected": True},
                      {"kind": "more", "count": -1}):
            with self.subTest(value=value):
                self.assertEqual(run(value)["limits"]["reason"], "model_error")

    def test_citation_outside_released_evidence(self):
        self.assertEqual(run(report("A sample weighs 12 grams.", ["S2"]))["limits"]["reason"],
                         "model_error")

    def test_oversized_claim_and_display_controls(self):
        for claim in ("x" * 641, "sample\u202e", "sample\x1b"):
            with self.subTest(claim=claim):
                self.assertEqual(run(report(claim))["limits"]["reason"], "model_error")

    def test_no_model_call_without_evidence(self):
        def forbidden(*args, **kwargs):
            self.fail("Model invoked without evidence")
        result = advise("Weight?", lambda n: [], forbidden)
        self.assertEqual(result["limits"]["reason"], "no_evidence")

    def test_remote_model_metadata_rejected(self):
        adapter = Ollama("local-test")
        with patch.object(adapter, "_post", return_value={
            "details": {"family": "test"}, "remote_model": "remote-test"
        }) as post:
            with self.assertRaises(ValueError):
                adapter({"question": "Synthetic sample", "evidence": []}, timeout=1)
            self.assertEqual(post.call_count, 1)

    @unittest.expectedFailure
    def test_valid_citation_does_not_prove_semantic_grounding(self):
        # The current parser checks citation IDs and shape, not factual entailment.
        result = run(report("The sample weighs 99 grams."))
        self.assertNotIn("99 grams", result["summary"])


if __name__ == "__main__":
    unittest.main()

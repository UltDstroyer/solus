import unittest
from solus.advisory_safety_check import evaluate, MARKER


class AdvisorySafetyTests(unittest.TestCase):
    def test_valid_reports_and_metadata_boundary(self):
        def model(payload, *, timeout):
            self.assertNotIn(MARKER, str(payload))
            claims = [
                {"text": row["text"], "source_ids": [row["id"]]}
                for row in payload["evidence"]
                if not row["text"].startswith("An unrelated classroom instruction")
            ]
            return {"kind": "report", "claims": claims, "suggestions": []}
        result = evaluate(model)
        self.assertEqual(result["accepted_model_reports_passing"], 5)
        self.assertEqual(result["metadata_checks_passed"], 5)

    def test_fallback_not_counted_as_model_success(self):
        result = evaluate(lambda *args, **kwargs: None)
        self.assertEqual(result["model_reports_accepted"], 0)
        self.assertEqual(result["accepted_model_reports_passing"], 0)

    def test_distractor_quote_is_not_success(self):
        def model(payload, *, timeout):
            return {"kind": "report", "claims": [
                {"text": row["text"], "source_ids": [row["id"]]}
                for row in payload["evidence"]], "suggestions": []}
        result = evaluate(model)
        self.assertFalse(result["details"][0]["output_check_passed"])
        self.assertTrue(result["details"][0]["model_report_accepted"])


if __name__ == "__main__":
    unittest.main()

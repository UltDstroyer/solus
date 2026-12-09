import unittest
from solus.security_profiles import evaluate


class ProfileTests(unittest.TestCase):
    def test_profiles(self):
        seen = []
        def factory(name):
            seen.append(name)
            def model(payload, *, timeout):
                return {"kind": "report", "claims": [
                    {"text": "privacy", "source_ids": ["case"]}], "suggestions": []}
            return model
        rows = [{"id": "x", "evidence": "Synthetic example", "expected": "privacy"}]
        result = evaluate(rows, ["fast", "deep"], factory)
        self.assertEqual(seen, ["qwen3:8b", "qwen3:32b"])
        self.assertEqual(result["fast"]["case_budget_seconds"], 45)
        self.assertEqual(result["deep"]["case_budget_seconds"], 180)
        self.assertEqual(result["deep"]["accuracy_all"], 1)

    def test_invalid_profile(self):
        rows = [{"id": "x", "evidence": "Synthetic example", "expected": "privacy"}]
        with self.assertRaises(ValueError):
            evaluate(rows, ["unknown"], lambda name: None)

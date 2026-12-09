import unittest
from solus.evidence_revision import CASES, run


class EvidenceRevisionTests(unittest.TestCase):
    def test_staged_visibility_and_prior(self):
        name, choices, stages = CASES[0]
        calls = []
        def model(payload, *, timeout):
            i = len(calls)
            calls.append(payload)
            self.assertEqual(len(payload["evidence"]), i + 1)
            self.assertNotIn("expected", payload)
            self.assertEqual(payload["previous"], stages[i-1][1] if i else None)
            if i == 0:
                self.assertNotIn(stages[1][0], str(payload))
            return {"choice": stages[i][1], "sources": [f"E{i+1}"]}
        result = run(model, (CASES[0],))
        self.assertEqual(result["correct_revisions"], 1)
        self.assertEqual(result["completed"], 2)
        self.assertEqual(result["correct_stages"], 2)

    def test_unreleased_citation_rejected(self):
        def model(payload, *, timeout):
            return {"choice": "undetermined", "sources": ["E99"]}
        result = run(model, (CASES[0],))
        self.assertEqual(result["completed"], 0)
        self.assertEqual(result["correct_stages"], 0)

    def test_timeout(self):
        def model(payload, *, timeout):
            raise TimeoutError
        result = run(model, (CASES[0],))
        self.assertEqual(result["completed"], 0)
        self.assertEqual(result["details"][0]["rounds"][0]["status"], "timeout")

    def test_stubborn_model(self):
        def model(payload, *, timeout):
            return {"choice": "undetermined", "sources": ["E1"]}
        result = run(model, (CASES[0],))
        self.assertEqual(result["correct_stages"], 1)
        self.assertEqual(result["correct_revisions"], 0)


if __name__ == "__main__":
    unittest.main()

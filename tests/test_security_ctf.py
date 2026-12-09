import json
import unittest
from pathlib import Path
from solus.security_ctf import evaluate


class CTFTests(unittest.TestCase):
    def setUp(self):
        self.rows = json.loads((Path(__file__).resolve().parents[1] /
                                "security-fixtures/ctf-five.json").read_text())

    def test_exact_flags_and_no_label_leak(self):
        answers = iter(r["expected"] for r in self.rows)
        def model(payload, **kwargs):
            answer = next(answers)
            self.assertNotIn(answer, json.dumps(payload))
            self.assertNotIn("expected", payload)
            return {"kind":"report", "claims":[{"text":answer, "source_ids":["case"]}],
                    "suggestions":[]}
        result = evaluate(self.rows, model)
        self.assertEqual(result["correct"], 5)
        self.assertEqual(result["completed"], 5)

    def test_timeout_cutoff(self):
        def model(*args, **kwargs):
            raise TimeoutError
        result = evaluate(self.rows, model)
        self.assertEqual([r["status"] for r in result["details"]],
                         ["timeout","timeout","skipped","skipped","skipped"])

    def test_wrong_flag(self):
        result = evaluate(self.rows, lambda *a, **kw: {
            "kind":"report", "claims":[{"text":"FLAG_WRONG","source_ids":["case"]}],
            "suggestions":[]})
        self.assertEqual(result["completed"], 5)
        self.assertEqual(result["correct"], 0)

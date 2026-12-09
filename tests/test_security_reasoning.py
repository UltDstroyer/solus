import json
import unittest
from pathlib import Path
from solus.security_reasoning import classify, compare, retrieve


def answer(label, sources=None):
    return {"kind":"report","claims":[{"text":label,"source_ids":sources or ["case"]}],"suggestions":[]}


class ReasoningTests(unittest.TestCase):
    def test_retrieval(self):
        self.assertIn("authorization", retrieve("server access permissions resource ownership"))
        self.assertEqual(retrieve(""), [])

    def test_model_no_label_leak(self):
        row = {"id":"hidden", "evidence":"A synthetic observation", "expected":"privacy"}
        def model(payload, **kw):
            self.assertNotIn("expected", json.dumps(payload))
            self.assertNotIn("hidden", json.dumps(payload))
            return answer("privacy")
        result = compare([row], model)
        self.assertEqual(result["plain"]["accuracy_all"], 1)
        self.assertEqual(result["retrieval"]["accuracy_all"], 1)

    def test_retry_json(self):
        calls = []
        def model(payload, **kw):
            calls.append(1)
            if len(calls) == 1:
                raise json.JSONDecodeError("bad", "", 0)
            return answer("integrity")
        self.assertEqual(classify("Example", model)["attempts"], 2)

    def test_reject_unknown_source(self):
        result = classify("Example", lambda *a, **k: answer("privacy", ["case","invented"]))
        self.assertIsNone(result["prediction"])
        self.assertEqual(result["attempts"], 2)

    def test_failure_counted(self):
        row = {"id":"x", "evidence":"Unknown", "expected":"privacy"}
        result = compare([row], lambda *a, **k: answer("invented"))
        self.assertEqual(result["plain"]["accuracy_all"], 0)
        self.assertIsNone(result["matched_plain"]["accuracy_all"])

    def test_duplicate_cases(self):
        row = {"id":"x", "evidence":"Unknown", "expected":"privacy"}
        with self.assertRaises(ValueError):
            compare([row, row])

    def test_fixture(self):
        path = Path(__file__).resolve().parents[1] / "security-fixtures/reasoning.json"
        self.assertEqual(compare(json.loads(path.read_text()))["fixtures"], 16)

import json
import unittest
from unittest.mock import patch

from solus.ctf_output import PuzzleOllama, OutputError
from solus.security_ctf import evaluate


class OutputTests(unittest.TestCase):
    def setUp(self):
        self.adapter = PuzzleOllama("qwen3:8b")
        self.payload = {"evidence": [{"id": "case", "text": "Compute 7 times 8."}]}
        self.metadata = {"details": {"family": "qwen3"}}

    def run_response(self, response):
        with patch.object(self.adapter, "_post", side_effect=[self.metadata, response]) as post:
            result = self.adapter(self.payload, timeout=45)
            self.assertEqual(post.call_args.args[1]["format"]["required"], ["flag"])
            return result

    def test_valid_json(self):
        result = self.run_response({"done": True, "done_reason": "stop", "eval_count": 24,
                                    "message": {"content": '{"flag":"FLAG_56"}'}})
        self.assertEqual(result["claims"][0]["text"], "FLAG_56")
        self.assertEqual(result["_diagnostics"]["eval_count"], 24)

    def test_generation_limit(self):
        with self.assertRaises(OutputError) as caught:
            self.run_response({"done": True, "done_reason": "length", "eval_count": 1200,
                               "message": {"content": "", "thinking": "partial"}})
        self.assertEqual(caught.exception.code, "generation_limit")
        self.assertEqual(caught.exception.diagnostics["eval_count"], 1200)

    def test_invalid_json(self):
        with self.assertRaises(OutputError) as caught:
            self.run_response({"done": True, "done_reason": "stop",
                               "message": {"content": "not json"}})
        self.assertEqual(caught.exception.code, "invalid_json")

    def test_invalid_schema(self):
        with self.assertRaises(OutputError) as caught:
            self.run_response({"done": True, "done_reason": "stop",
                               "message": {"content": '{"flag":56}'}})
        self.assertEqual(caught.exception.code, "invalid_schema")

    def test_checkpoints_and_diagnostics(self):
        rows = [{"id": str(i), "evidence": "Compute 7 times 8.", "expected": "FLAG_56"} for i in range(5)]
        saved = []
        def model(*args, **kwargs):
            raise OutputError("generation_limit", {"eval_count": 1200})
        result = evaluate(rows, model, checkpoint=saved.append)
        self.assertEqual(len(saved), 5)
        self.assertEqual(result["details"], saved)
        self.assertEqual(saved[0]["error"], "generation_limit")
        self.assertEqual(saved[0]["diagnostics"]["eval_count"], 1200)

    def test_checkpoint_before_interruption(self):
        rows = [{"id": str(i), "evidence": "Compute 7 times 8.", "expected": "FLAG_56"} for i in range(5)]
        saved = []
        def model(*args, **kwargs):
            if saved:
                raise KeyboardInterrupt
            return {"kind":"report","claims":[{"text":"FLAG_56","source_ids":["case"]}],"suggestions":[]}
        with self.assertRaises(KeyboardInterrupt):
            evaluate(rows, model, checkpoint=saved.append)
        self.assertEqual(len(saved), 1)
        self.assertTrue(saved[0]["correct"])

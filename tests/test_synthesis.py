from contextlib import chdir
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from tools import evolve, isolation, synthesis

FAST = '''def fast(expression):
    if len(expression) > 256:
        return None
    m = re.fullmatch(r"([1-9][0-9]*) *([+*-]) *([1-9][0-9]*)", expression)
    if m:
        a, op, b = m.groups()
        x, y = int(a), int(b)
        return Fraction(x+y if op == "+" else x-y if op == "-" else x*y)
    return None
'''
WIN = dict(ratio=.7, wins=9)
LOSS = dict(ratio=.99, wins=5)


class SynthesisTests(unittest.TestCase):
    def test_malformed_proposals(self):
        for response in ({}, {"source": 1}, {"source": " "}, {"source": "x"*8193},
                         {"source": "ok", "action": "publish"}):
            with self.subTest(response=list(response)), patch.object(
                    synthesis.advice, "_call_before", return_value=response):
                with self.assertRaises(ValueError):
                    synthesis.generate(None, "test", "first attempt")

    def test_preflight_before_inference(self):
        with patch.object(evolve, "isolated_check", side_effect=isolation.Rejected), \
                patch.object(synthesis, "generate") as generate:
            with self.assertRaises(isolation.Rejected):
                synthesis.run(evolve, "local", 11434, 1)
            generate.assert_not_called()

    def test_bad_candidate_then_retention(self):
        with tempfile.TemporaryDirectory() as folder, chdir(folder), \
                patch.object(synthesis, "generate", side_effect=[
                    "import socket; socket.socket()", FAST]) as generate, \
                patch.object(synthesis, "measure", side_effect=[WIN, WIN]):
            evolve.git("init", "-q")
            result = synthesis.run(evolve, "local", 11434, 3)
            self.assertEqual(generate.call_count, 2)
            first, last = result["attempts"]
            self.assertEqual(first["status"], "worker rejected candidate")
            self.assertEqual(result["status"], "retained")
            saved = json.loads(evolve.git("cat-file", "blob", last["ref"]))
            self.assertIn(FAST, saved["source"])
            self.assertEqual(saved["report"]["cases"], 524)
            self.assertEqual(saved["report"]["holdout"], 268)
            self.assertIsNone(evolve.current())
            self.assertEqual(evolve.git("status", "--porcelain"), "")

    def test_confirmation_failure_and_duplicate(self):
        with patch.object(synthesis, "generate", return_value=FAST), \
                patch.object(synthesis, "measure", side_effect=[WIN, LOSS]), \
                patch.object(synthesis, "retain") as save:
            rows = synthesis.run(evolve, "local", 11434, 2)["attempts"]
            self.assertEqual([r["status"] for r in rows],
                             ["insufficient improvement", "duplicate"])
            save.assert_not_called()

    def test_timing_rechecks_output(self):
        with patch.object(isolation, "execute", return_value=b"false"):
            with self.assertRaises(isolation.Rejected):
                synthesis.timed("source", [], b"[]")

    def test_local_metadata_gate(self):
        with patch.object(synthesis.advice.Ollama, "_post",
                          return_value={"remote_host": "remote", "details": {"size": 1}}) as post:
            result = synthesis.run(evolve, "local", 11434, 1)
            self.assertEqual(result["attempts"][0]["status"], "invalid model response")
            self.assertEqual(post.call_count, 1)

    def test_generation_cannot_publish(self):
        tool = Path(evolve.__file__).resolve()
        result = subprocess.run([sys.executable, "-B", str(tool), "--generate",
                                 "local", "--publish"], capture_output=True, timeout=10)
        self.assertEqual(result.returncode, 2)

    def test_transport_sends_only_synthetic_task(self):
        model = synthesis.advice.Ollama("local")
        replies = [{"details": {"family": "fixture"}},
                   {"done": True, "message": {"content": json.dumps({"source": FAST})}}]
        with patch.object(model, "_post", side_effect=replies) as post:
            self.assertEqual(synthesis.generate(model, "scan", "first attempt"), FAST)
            self.assertEqual([c.args[0] for c in post.call_args_list], ["/api/show", "/api/chat"])
            chat = post.call_args_list[1].args[1]
            self.assertEqual(json.loads(chat["messages"][1]["content"]),
                             {"strategy": "scan", "previous": "first attempt"})
            self.assertNotIn("tools", chat)

    def test_wrong_answer_never_reaches_timing(self):
        with patch.object(synthesis, "generate", return_value="def fast(x): return Fraction(0)"), \
                patch.object(synthesis, "measure") as measure:
            result = synthesis.run(evolve, "local", 11434, 1)
            self.assertEqual(result["status"], "no candidate retained")
            measure.assert_not_called()

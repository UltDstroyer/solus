from contextlib import chdir
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch

from tools import background as bg


class BackgroundTests(unittest.TestCase):
    def setUp(self):
        work = self.enterContext(tempfile.TemporaryDirectory())
        self.enterContext(chdir(work))
        self.state = bg.initialize()

    def test_resume_and_compare_against_winner(self):
        with patch.object(bg.synthesis, "generate", return_value="def fast(x): return None"), \
             patch.object(bg.synthesis, "measure", return_value=dict(wins=9, ratio=.6)):
            first = bg.cycle(self.state, "local", 11434)
        self.assertEqual(bg.initialize(), first)
        source = bg.load_best(first)
        self.assertIn("def fast(x)", source)
        with patch.object(bg.synthesis, "generate", return_value="def fast(y): return None"), \
             patch.object(bg.synthesis, "measure", return_value=dict(wins=1, ratio=1.2)) as measure:
            second = bg.cycle(bg.initialize(), "local", 11434)
            self.assertEqual(measure.call_args.args[0], source)
            self.assertEqual(second["best"], first["best"])
            self.assertEqual(second["misses"], 1)
        with patch.object(bg.synthesis, "generate", return_value="def fast(x): return None"), \
             patch.object(bg.synthesis, "measure") as measure:
            third = bg.cycle(second, "local", 11434)
            self.assertEqual(third["status"], "duplicate")
            measure.assert_not_called()
        self.assertIsNone(bg.evolve.current())

    def test_new_solver_starts_fresh(self):
        bg.save(dict(self.state, baseline="old", best="old", rounds=50))
        self.assertEqual(bg.initialize(), self.state)

    def test_interrupted_write_preserves_checkpoint(self):
        bg.save(self.state)
        Path("progress.tmp").write_text("{")
        self.assertEqual(bg.initialize(), self.state)

    def test_busy_machine_defers_generation(self):
        stop = Mock()
        stop.is_set.side_effect = [False, True]
        with patch.object(bg, "busy", return_value=True), patch.object(bg, "cycle") as cycle:
            bg.serve(stop, "local", 11434)
        cycle.assert_not_called()
        stop.wait.assert_called_once_with(1)

    def test_retry_and_backoff(self):
        stop = Mock()
        stop.is_set.side_effect = [False, False, False, False, True]
        with patch.object(bg, "busy", return_value=False), patch("builtins.print"), \
             patch.object(bg, "cycle", side_effect=[
                 bg.isolation.Rejected(),
                 dict(self.state, status="local model unavailable", misses=1),
                 dict(self.state, status="duplicate", misses=9),
                 dict(self.state, status="qualified", misses=0)]):
            bg.serve(stop, "local", 11434)
        self.assertEqual([call.args[0] for call in stop.wait.call_args_list], [60, 30, 300, 1])

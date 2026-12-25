from contextlib import chdir
from fractions import Fraction
from pathlib import Path
import subprocess
import tempfile
import unittest

from tools import evolve


class EvolutionTests(unittest.TestCase):
    def test_all_templates_against_reference(self):
        path = Path(__file__).resolve().parents[1] / evolve.SOURCE
        source = path.read_text()
        if evolve.START in source:
            source = source[:source.index(evolve.START)] + source.split(evolve.END + "\n", 1)[1]
        with tempfile.TemporaryDirectory() as folder:
            baseline = Path(folder) / "original.py"
            baseline.write_text(source)
            reference = evolve.load_solver(baseline)
            for name in evolve.VARIANTS:
                candidate = Path(folder) / (name + ".py")
                candidate.write_text(evolve.generate(source, name))
                self.assertEqual(evolve.check(reference, evolve.load_solver(candidate)), 137)
        with self.assertRaises(ValueError):
            evolve.generate(path.read_text(), "unrecognized")

    def test_wrong_answers_are_rejected(self):
        with self.assertRaises(ValueError):
            evolve.check(lambda _: Fraction(0), lambda _: Fraction(42))

    def test_speed_threshold_and_consistency(self):
        self.assertTrue(evolve.passes(dict(wins=7, ratio=.90)))
        self.assertFalse(evolve.passes(dict(wins=6, ratio=.70)))
        self.assertFalse(evolve.passes(dict(wins=9, ratio=.91)))

    def test_failed_health_check_restores_previous_ref(self):
        with tempfile.TemporaryDirectory() as folder, chdir(folder):
            evolve.git("init", "-q")
            evolve.git("config", "user.name", "Test")
            evolve.git("config", "user.email", "test@example.invalid")
            evolve.git("commit", "--allow-empty", "-qm", "first")
            first = evolve.git("rev-parse", "HEAD")
            evolve.git("commit", "--allow-empty", "-qm", "second")
            second = evolve.git("rev-parse", "HEAD")

            def fail():
                raise RuntimeError("unhealthy")

            with self.assertRaises(RuntimeError):
                evolve.promote(None, first, fail)
            self.assertIsNone(evolve.current())
            evolve.promote(None, first, lambda: None)
            with self.assertRaises(RuntimeError):
                evolve.promote(first, second, fail)
            self.assertEqual(evolve.current(), first)
            with self.assertRaises(subprocess.CalledProcessError):
                evolve.promote(None, second, lambda: None)
            self.assertEqual(evolve.current(), first)
            self.assertEqual(evolve.git("rev-parse", "HEAD"), second)
            saved = evolve.archive()
            self.assertEqual(evolve.git("rev-parse", saved["backup"]), first)
            self.assertIsNone(evolve.current())
            self.assertEqual(evolve.archive()["status"], "no validated candidate")

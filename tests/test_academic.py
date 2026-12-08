"""Academic ledger and chronological baseline tests."""
from io import StringIO
import unittest
from tempfile import TemporaryDirectory
from pathlib import Path

from solus import academic as a
from solus.workspace import Store


class AcademicTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.store = Store(Path(temp.name), create=True)
        self.addCleanup(self.store.close)

    def row(self, day, score, course="CS 445", topic="", kind="exam"):
        return a.grade(day, course, topic, kind, score, day + kind + topic + course)

    def test_persistence_import_and_conflict_atomicity(self):
        header = "date,course,topic,kind,score,source\n"
        body = "2026-01-01,CS 445,,exam,80,exam 1\n"
        self.assertEqual(a.import_csv(self.store, StringIO(header + body))["added"], 1)
        self.assertEqual(a.import_csv(self.store, StringIO(header + body))["added"], 0)
        with self.assertRaises(ValueError):
            a.import_csv(self.store, StringIO(header + body + "2026-01-02,CS 445,,exam,101,bad\n"))
        self.assertEqual(len(a.state(self.store)["grades"]), 1)
        self.assertEqual(a.profile(list(a.state(self.store)["grades"].values()))[0]["mean"], 80)

    def test_no_future_or_same_day_leakage(self):
        rows = [self.row("2026-01-01", 80), self.row("2026-01-02", 20),
                self.row("2026-01-03", 0)]
        p = a.forecast(rows, "CS 445", "", "exam", "2026-01-02")
        self.assertEqual(p["estimate"], 80)
        self.assertIsNone(p["confidence_within_10_points"])
        self.assertEqual(len(p["grade_ids"]), 1)
        result = a.backtest(rows)
        self.assertEqual(result[0]["predicted"], 80)
        self.assertEqual(result[1]["predicted"], 50)

    def test_topic_and_assessment_type_separation(self):
        rows = [self.row("2026-01-01", 20), self.row("2026-01-01", 90, topic="regression"),
                self.row("2026-01-01", 100, topic="regression", kind="assignment")]
        p = a.forecast(rows, "CS 445", "regression", "exam", "2026-01-02")
        self.assertEqual(p["estimate"], 90)
        self.assertIsNone(a.forecast(rows, "CS 445", "boosting", "exam", "2026-01-02")["estimate"])

    def test_practice_and_calibration(self):
        rows = [self.row(f"2026-01-{i:02}", 80) for i in range(1, 13)]
        p = a.forecast(rows, "CS 445", "", "exam", "2026-02-01")
        self.assertEqual(p["confidence_within_10_points"], 100)
        self.assertEqual(p["interval_80_target"], [80, 80])
        q = a.forecast(rows, "CS 445", "", "exam", "2026-02-01", practice=60)
        self.assertLess(q["estimate"], 80)
        self.assertIsNone(q["confidence_within_10_points"])
        self.assertIsNone(q["interval_80_target"])

    def test_resolve_and_correct(self):
        old = a.record(self.store, self.row("2026-01-01", 80))
        p = a.save_forecast(self.store, "CS 445", "", "exam", "2026-01-02")
        result = a.resolve(self.store, p["id"], "2026-01-03", 70, "exam 2")
        self.assertEqual(result["error"], 10)
        self.assertEqual(a.state(self.store)["forecasts"][p["id"]]["estimate"], 80)
        with self.assertRaises(ValueError):
            a.resolve(self.store, p["id"], "2026-01-03", 70, "exam 2")
        a.correct(self.store, old["id"], 90)
        self.assertEqual(a.state(self.store)["grades"][old["id"]]["score"], 90)
        a.forget(self.store, old["id"])
        self.assertFalse(a.state(self.store)["forecasts"])

    def test_no_evidence(self):
        p = a.forecast([], "CS 445", "", "exam", "2026-01-02")
        self.assertIsNone(p["estimate"])
        self.assertIsNone(p["confidence_within_10_points"])

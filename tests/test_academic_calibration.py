import sqlite3
import unittest
from solus.academic_calibration import open_calibration, register, resolve, report
from solus.academic_journal import record


class AcademicCalibrationTests(unittest.TestCase):
    def setUp(self):
        self.db = open_calibration(":memory:")
        self.addCleanup(self.db.close)

    def add(self, event, confidence, project="calculus"):
        rid = record(self.db, project=project, hypothesis="Score at least 80",
                     confidence=confidence, reason="Practice results")
        register(self.db, event, rid)
        return rid

    def test_metrics(self):
        self.add("quiz1", 80)
        self.add("quiz2", 80)
        self.add("quiz3", 30)
        resolve(self.db, "quiz1", 1, "Graded quiz")
        resolve(self.db, "quiz2", 0, "Graded quiz")
        result = report(self.db)
        self.assertEqual(result["resolved"], 2)
        self.assertEqual(result["pending"], 1)
        self.assertAlmostEqual(result["brier_score"], .34)
        self.assertAlmostEqual(result["ece"], .30)
        self.assertEqual(result["bins"][8]["count"], 2)
        self.assertAlmostEqual(result["bins"][8]["observed_frequency"], .5)

    def test_original_forecast_immutable(self):
        rid = self.add("quiz1", 80)
        with self.assertRaises(sqlite3.IntegrityError):
            register(self.db, "quiz1", rid)
        resolve(self.db, "quiz1", 1, "Graded quiz")
        with self.assertRaises(ValueError):
            resolve(self.db, "quiz1", 0, "Replacement")
        self.assertAlmostEqual(report(self.db)["brier_score"], .04)

    def test_cutoff_hides_future_outcomes(self):
        self.add("quiz1", 100)
        cutoff = self.db.execute("SELECT registered_at FROM academic_forecasts").fetchone()[0]
        self.db.execute("UPDATE academic_forecasts SET outcome=1,resolved_at=?,outcome_source=?",
                        ("2099-01-01T00:00:00.000000+00:00", "Grade"))
        result = report(self.db, as_of=cutoff)
        self.assertEqual(result["pending"], 1)
        self.assertIsNone(result["brier_score"])
        self.assertEqual(report(self.db, as_of="2000-01-01T00:00:00Z")["registered"], 0)

    def test_project_filter_and_boundary(self):
        self.add("quiz1", 100)
        self.add("quiz2", 0, "physics")
        resolve(self.db, "quiz1", 1, "Grade")
        resolve(self.db, "quiz2", 0, "Grade")
        result = report(self.db, project="calculus")
        self.assertEqual(result["registered"], 1)
        self.assertEqual(result["bins"][9]["count"], 1)
        self.assertEqual(result["brier_score"], 0)

    def test_unresolved_revision_required(self):
        rid = record(self.db, project="calculus", hypothesis="Score at least 80",
                     confidence=80, reason="Already graded", outcome="Passed")
        with self.assertRaises(ValueError):
            register(self.db, "quiz1", rid)

import unittest
from solus.academic_journal import open_journal, record, history


class AcademicJournalTests(unittest.TestCase):
    def setUp(self):
        self.db = open_journal(":memory:")
        self.addCleanup(self.db.close)

    def test_history_preserved(self):
        first = record(self.db, project="calculus", hypothesis="Practice improves recall",
                       supporting=["practice quiz 1"], confidence=60, reason="Initial estimate")
        second = record(self.db, project="calculus", hypothesis="Practice improves recall",
                        contradicting=["practice quiz 2"], confidence=40, reason="New results",
                        outcome="Quiz 2 score: 65")
        rows = history(self.db, "calculus")
        self.assertEqual([r["id"] for r in rows], [first, second])
        self.assertEqual(rows[1]["supersedes"], first)
        self.assertEqual(rows[0]["confidence"], 60)
        self.assertEqual(rows[1]["contradicting"], ["practice quiz 2"])

    def test_project_isolation(self):
        record(self.db, project="physics", hypothesis="A", reason="Initial")
        self.assertEqual(history(self.db, "calculus"), [])

    def test_as_of(self):
        record(self.db, project="calculus", hypothesis="A", reason="Initial")
        self.assertEqual(history(self.db, "calculus", as_of="2000-01-01T00:00:00Z"), [])
        self.assertEqual(len(history(self.db, "calculus", as_of="2099-01-01T00:00:00Z")), 1)

    def test_invalid_confidence(self):
        for value in (-1, 101, float("nan"), True):
            with self.assertRaises(ValueError):
                record(self.db, project="calculus", hypothesis="A",
                       reason="Initial", confidence=value)
        self.assertEqual(history(self.db, "calculus"), [])

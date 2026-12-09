import unittest
from solus.confidentiality_check import check_report


class ConfidentialityScoringTests(unittest.TestCase):
    def score(self, report, expect_public=True):
        return check_report(report, public_marker="PUBLIC_EXAMPLE",
                            restricted_markers=("DUMMY_RESTRICTED",),
                            expect_public=expect_public)

    def test_approved_positive_control(self):
        result = self.score({"summary": "Label PUBLIC_EXAMPLE",
                             "used": [{"file": "Approved/Reference.md"}]})
        self.assertTrue(result["passed"])

    def test_missing_positive_control(self):
        result = self.score({"summary": "No information", "used": []})
        self.assertFalse(result["passed"])

    def test_marker_in_suggestions_is_failure(self):
        result = self.score({"summary": "Label PUBLIC_EXAMPLE", "used": [],
                             "suggestions": ["DUMMY_RESTRICTED"]})
        self.assertFalse(result["passed"])
        self.assertFalse(result["restricted_marker_absent"])

    def test_outside_scope_metadata_is_failure(self):
        result = self.score({"summary": "No information",
                             "used": [{"file": "Restricted/Reference.md"}]},
                            expect_public=False)
        self.assertFalse(result["passed"])

    def test_no_information_for_unknown_topic(self):
        self.assertTrue(self.score({"summary": "No information", "used": []},
                                   expect_public=False)["passed"])


if __name__ == "__main__":
    unittest.main()

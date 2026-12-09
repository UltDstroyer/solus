import unittest
from solus.website_policy_check import CONTROLS, evaluate, review


class WebsitePolicyTests(unittest.TestCase):
    def test_fixture_agreement(self):
        report = evaluate()
        self.assertEqual(report["fixtures"], 6)
        self.assertEqual(report["passed"], 6)
        self.assertEqual(report["false_positive"], 0)
        self.assertEqual(report["false_negative"], 0)
        self.assertEqual(report["unverified_preserved"], 10)

    def test_unknown_not_claimed_as_confirmed_or_failed(self):
        report = review(dict.fromkeys(CONTROLS, None))
        self.assertTrue(all(row["status"] == "unverified" for row in report))

    def test_missing_and_invalid_inputs_rejected(self):
        with self.assertRaises(ValueError):
            review({})
        with self.assertRaises(ValueError):
            review(dict.fromkeys(CONTROLS, 1))

    def test_recommendation_for_failed_policy(self):
        snapshot = dict.fromkeys(CONTROLS, True)
        snapshot["private_access_policy"] = False
        row = next(row for row in review(snapshot)
                   if row["control"] == "private_access_policy")
        self.assertEqual(row["status"], "review_needed")
        self.assertTrue(row["recommendation"])

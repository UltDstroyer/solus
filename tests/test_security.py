import unittest
from solus.security import review, evaluate, calibration


class SecurityTests(unittest.TestCase):
    def setUp(self):
        self.good = {"headers": {
            "content-security-policy": "default-src 'self'",
            "X-Content-Type-Options": "nosniff",
            "Referrer-Policy": "no-referrer",
        }, "expected": []}

    def test_good_snapshot(self):
        self.assertEqual(review(self.good)["findings"], [])

    def test_empty_snapshot(self):
        self.assertEqual(len(review({"headers": {}})["findings"]), 3)

    def test_invalid_value(self):
        row = {"headers": dict(self.good["headers"], **{"X-Content-Type-Options": "other"})}
        self.assertEqual([f["rule"] for f in review(row)["findings"]], ["missing-nosniff"])

    def test_duplicate_headers(self):
        with self.assertRaises(ValueError):
            review({"headers": {"Referrer-Policy": "a", "referrer-policy": "b"}})

    def test_evaluate(self):
        result = evaluate([self.good, {"headers": {}, "expected": [
            "missing-nosniff", "missing-csp", "missing-referrer-policy"
        ]}])
        self.assertEqual((result["true_positive"], result["true_negative"]), (3, 3))
        self.assertEqual(result["precision"], 1)
        self.assertEqual(result["recall"], 1)

    def test_evaluate_false_positive(self):
        result = evaluate([{"headers": {}, "expected": []}])
        self.assertEqual(result["false_positive"], 3)
        self.assertIsNone(result["recall"])

    def test_calibration(self):
        result = calibration([{"confidence": 0.75, "confirmed": True},
                              {"confidence": 0.25, "confirmed": False}])
        self.assertEqual(result["brier_score"], 0.0625)

    def test_bad_calibration(self):
        for p in [float("nan"), -1, 1.1, True, "0.5"]:
            with self.subTest(p=p), self.assertRaises(ValueError):
                calibration([{"confidence": p, "confirmed": True}])


if __name__ == "__main__":
    unittest.main()

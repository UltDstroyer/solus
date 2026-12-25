"""Deterministic fast paths must stay bounded, exact and model-free."""
from fractions import Fraction
from io import StringIO
import unittest
from unittest.mock import patch

from solus import cli, reasoning


class ReasoningTests(unittest.TestCase):
    def test_exact_arithmetic_and_precedence(self):
        cases = {"0.1 + 0.2": Fraction(3, 10), "2 + 3 * 4": Fraction(14),
                 "(2 + 3) * 4": Fraction(20), "1/3 + 1/6": Fraction(1, 2),
                 "-7 // 3": Fraction(-3), "-7 % 3": Fraction(2),
                 "2 ** -3": Fraction(1, 8), "-2 ** 2": Fraction(-4),
                 "0.00000000000000000001 + .2": Fraction("0.20000000000000000001")}
        for expression, expected in cases.items():
            with self.subTest(expression=expression):
                self.assertEqual(reasoning.calculate(expression), expected)

    def test_invalid_or_excessive_calculations_are_rejected(self):
        for bad in ("1/0", "0 ** -1", "2 ** 65", "2 ** (2 ** 64)",
                    "2 ** .5", "(1, 2)", "__import__('os')", "1 << 10",
                    "[1][0]", "2 +", "9" * 257, "1+" * 90 + "1",
                    "(" + "9" * 60 + ") ** 64"):
            with self.subTest(expression=bad):
                with self.assertRaises(ValueError):
                    reasoning.calculate(bad)

    def test_automatic_matching_is_conservative(self):
        for question in ("CS 430", "calculate my GPA", "What is 2026-12-25?",
                         "12/25/2026", "What did I write about 2+2?",
                         "compare 2+2 and 3+3", "2026-12-25", "42"):
            self.assertIsNone(reasoning.expression_of(question), question)
        self.assertEqual(reasoning.expression_of("What is 2+2?"), "2+2")
        self.assertEqual(reasoning.expression_of("calculate 2026-12-25"), "2026-12-25")

    def test_ask_uses_no_model_or_store_for_calculations(self):
        with patch.object(cli, "model_of", side_effect=AssertionError("model invoked")), \
             patch.object(cli, "workspace_hint", side_effect=AssertionError("workspace accessed")):
            result = cli.ask(None, {}, "0.1 + 0.2")
            self.assertEqual(result["calculation"], {"numerator": "3", "denominator": "10"})
            self.assertEqual(result["routing"], {"mode": "calc", "by": "rule"})
            self.assertEqual(result["limits"]["model_calls"], 0)
            self.assertIsNone(result["evidence"])
            error = cli.ask(None, {}, "1/0", mode="calc")
            self.assertEqual(error["limits"]["reason"], "calculation_error")
            self.assertNotIn("calculation", error)
            self.assertEqual(error["routing"]["by"], "explicit")

    def test_chat_calculations_preserve_topic_and_clear_pending_confirmation(self):
        session = cli.ChatSession()
        session.last_course_question = "CS 430: lexers"
        session.pending = ["cs430"]
        with patch.object(cli, "model_of", side_effect=AssertionError("model invoked")):
            output = StringIO()
            session.respond(None, {}, "2+2", stream=output)
            self.assertIn("2+2 = 4", output.getvalue())
            self.assertEqual(session.last_course_question, "CS 430: lexers")
            self.assertEqual(session.pending, [])
            self.assertEqual(session.history, [])
            session.respond(None, {}, "/calc 7/3", stream=output)
            self.assertEqual(session.last_report["calculation"]["numerator"], "7")
            session.respond(None, {}, "/calc __import__('os')", stream=output)
            self.assertEqual(session.last_report["limits"]["reason"], "calculation_error")


if __name__ == "__main__":
    unittest.main()

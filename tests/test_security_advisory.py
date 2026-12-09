import json
import unittest
from pathlib import Path
from solus.security_advisory import classify, compare, policy_rules


class AdvisoryTests(unittest.TestCase):
    def setUp(self):
        self.row = {'id': 'x', 'content_type': 'json', 'headers': {
            'X-Content-Type-Options': 'nosniff', 'Referrer-Policy': 'unsafe-url',
            'Cookie': 'dummy-secret'}, 'expected': ['weak-referrer-policy']}

    def test_context(self):
        self.assertEqual(policy_rules(self.row), {'weak-referrer-policy'})

    def test_model_payload(self):
        def model(payload, **kwargs):
            evidence = json.loads(payload['evidence'][0]['text'])
            self.assertNotIn('expected', evidence)
            self.assertNotIn('cookie', evidence['headers'])
            return {'kind': 'report', 'claims': [{'text': 'weak-referrer-policy',
                    'source_ids': ['snapshot']}], 'suggestions': []}
        self.assertEqual(classify(self.row, model), {'weak-referrer-policy'})

    def test_bad_label(self):
        def model(*args, **kwargs):
            return {'kind': 'report', 'claims': [{'text': 'unknown',
                    'source_ids': ['snapshot']}], 'suggestions': []}
        with self.assertRaises(ValueError):
            classify(self.row, model)

    def test_model_failure_not_scored(self):
        def model(*args, **kwargs):
            raise RuntimeError('offline')
        result = compare([self.row], model)
        self.assertIsNone(result['model'])
        self.assertEqual(result['model_coverage'], 0)
        self.assertEqual(len(result['model_errors']), 1)

    def test_fixture_comparison(self):
        rows = json.loads((Path(__file__).resolve().parents[1] / 'security-fixtures/policy-evaluation.json').read_text())
        result = compare(rows)
        self.assertEqual(result['fixtures'], 12)
        self.assertEqual(result['context_rules']['fp'], 0)
        self.assertEqual(result['context_rules']['fn'], 0)
        self.assertGreater(result['legacy_rules']['fp'], 0)
        self.assertGreater(result['legacy_rules']['fn'], 0)
        self.assertIsNone(result['model'])

    def test_duplicate_id(self):
        with self.assertRaises(ValueError):
            compare([self.row, self.row])

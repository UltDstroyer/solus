import http.client
import unittest
from unittest.mock import MagicMock, patch

from solus import site_audit as audit


class SiteAuditTests(unittest.TestCase):
    def test_https_redirect_same_host_only(self):
        self.assertTrue(audit.redirects_to_https(301, {"location": ["https://" + audit.HOST + "/"]}))
        for status, locations in (
            (200, ["https://" + audit.HOST]),
            (301, ["/"]),
            (302, ["https://example.invalid/"]),
            (302, ["https://" + audit.HOST + ":444/"]),
            (302, ["https://user@" + audit.HOST]),
            (302, ["https://" + audit.HOST, "https://" + audit.HOST]),
        ):
            with self.subTest(status=status, locations=locations):
                self.assertFalse(audit.redirects_to_https(status, {"location": locations}))

    def test_hsts_requires_positive_unambiguous_age(self):
        self.assertTrue(audit.has_active_hsts({"strict-transport-security": ["max-age=31536000"]}))
        for values in ([], ["max-age=0"], ["max-age=-1"], ["max-age=1; max-age=0"],
                       ["max-age=1", "max-age=2"]):
            self.assertFalse(audit.has_active_hsts({"strict-transport-security": values}))

    def test_frame_policy(self):
        self.assertTrue(audit.has_frame_restriction({"content-security-policy": ["frame-ancestors 'none'"]}))
        self.assertTrue(audit.has_frame_restriction({"x-frame-options": ["SAMEORIGIN"]}))
        self.assertFalse(audit.has_frame_restriction({"content-security-policy-report-only": ["frame-ancestors 'none'"]}))

    def test_unknown_not_false(self):
        checks = audit.assess(None, {}, 503, {})
        self.assertIsNone(checks["http_redirects_to_same_host_https"])
        self.assertFalse(checks["https_homepage_returns_200"])
        self.assertIsNone(checks["hsts_enabled"])

    def test_duplicate_headers_preserved_and_body_not_read(self):
        factory = MagicMock()
        response = factory.return_value.getresponse.return_value
        response.status = 200
        response.getheaders.return_value = [("X-Test", "a"), ("x-test", "b")]
        self.assertEqual(audit.fetch_homepage(factory), (200, {"x-test": ["a", "b"]}))
        factory.return_value.request.assert_called_once_with(
            "GET", "/", headers={"User-Agent": "Solus-Site-Audit/1.0"})
        response.read.assert_not_called()
        factory.return_value.close.assert_called_once()

    def test_connection_failure_preserves_other_observation(self):
        with patch.object(audit, "fetch_homepage", side_effect=[OSError(), (200, {})]) as fetch:
            result = audit.audit()
        self.assertEqual(fetch.call_count, 2)
        self.assertEqual(result["errors"], {"http": "OSError"})
        self.assertTrue(result["checks"]["https_homepage_returns_200"])
        self.assertIsNone(result["checks"]["http_redirects_to_same_host_https"])

import http.client
import json
import os
import time
import unittest
from unittest import mock

from solus.advice import Ollama, advise


def rows(n=8):
    return [
        {
            "id": f"s{i}", "file": f"dir/{i}.md", "heading": "Reference", "start": 1,
            "end": 2, "text": f"Rust observation {i} follows the ownership rule.",
        }
        for i in range(n)
    ]


class Cursor:
    def __init__(self, evidence):
        self.rows = evidence
        self.requests = []

    def take(self, n):
        self.requests.append(n)
        batch = self.rows[:n]
        self.rows = self.rows[n:]
        return batch


class AdvisoryTests(unittest.TestCase):
    def test_model_only_controls_amount(self):
        cursor = Cursor(rows())
        calls = []

        def model(payload, *, timeout):
            calls.append(payload)
            if len(calls) == 1:
                return {"kind": "more", "count": 100}
            return {
                "kind": "report",
                "claims": [{"text": "The notes discuss ownership.", "source_ids": ["s1"]}],
                "suggestions": ["Compare these examples with a borrowing case."],
            }

        result = advise("Rust ownership", cursor.take, model, initial=2, max_sources=5,
                        coverage={"matched": 8, "file": "private.md", "partial": True})
        self.assertEqual(cursor.requests, [2, 3])
        self.assertEqual([row["id"] for row in result["used"]], ["s0", "s1", "s2", "s3", "s4"])
        self.assertEqual(set(calls[1]["evidence"][0]), {"id", "text"})
        self.assertEqual(calls[1]["coverage"], {"matched": 8, "partial": True})
        self.assertFalse(calls[1]["can_request_more"])
        self.assertEqual(result["summary"], "The notes discuss ownership.")
        self.assertEqual(len(result["suggestions"]), 1)

    def test_more_forever_stops_after_budget(self):
        cursor = Cursor(rows())
        result = advise(
            "Rust ownership", cursor.take, lambda _p, **_k: {"kind": "more", "count": 1},
            initial=2, max_sources=8, max_rounds=2,
        )
        self.assertEqual(cursor.requests, [2, 1])
        self.assertEqual(result["limits"]["reason"], "budget")
        self.assertEqual(result["limits"]["model_calls"], 2)
        self.assertFalse(result["limits"]["model_used"])

    def test_more_does_not_accept_paths_or_invalid_counts(self):
        for model_result in (
            {"kind": "more", "count": 2, "keys": ["rust"]},
            {"kind": "more", "count": 2, "path": "/etc/passwd"},
            {"kind": "more", "count": True},
            {"kind": "more", "count": "2"},
        ):
            with self.subTest(model_result=model_result):
                cursor = Cursor(rows())
                report = advise("Rust", cursor.take, lambda *_a, **_k: model_result, initial=2)
                self.assertEqual(cursor.requests, [2])
                self.assertEqual(report["limits"]["reason"], "model_error")

    def test_unknown_citation_and_links_are_rejected(self):
        for statement, refs in (
            ("Unsupported claim", ["s7"]),
            ("Follow [Evidence ↗](https://example.test)", ["s0"]),
            ("Follow [[User file]]", ["s0"]),
            ("escaped\u001b[31m", ["s0"]),
        ):
            with self.subTest(statement=statement, refs=refs):
                cursor = Cursor(rows())
                report = advise("Rust", cursor.take, lambda *_a, **_k: {
                    "kind": "report",
                    "claims": [{"text": statement, "source_ids": refs}],
                    "suggestions": [],
                })
                self.assertNotIn(statement, report["summary"])
                self.assertEqual(report["limits"]["reason"], "model_error")

    def test_model_timeout_has_deterministic_fallback(self):
        cursor = Cursor(rows())
        started = time.monotonic()

        def hung(_payload, **_kwargs):
            time.sleep(0.5)
            return {"kind": "report", "claims": [], "suggestions": []}

        report = advise("Rust", cursor.take, hung, timeout=0.04)
        self.assertLess(time.monotonic() - started, 0.4)
        self.assertEqual(report["limits"]["reason"], "timeout")
        self.assertIn("Rust observation 0", report["summary"])

    def test_evidence_exhaustion_still_permits_final_report(self):
        cursor = Cursor(rows(2))
        flags = []

        def model(payload, **_kwargs):
            flags.append(payload["can_request_more"])
            return {"kind": "more", "count": 1} if len(flags) == 1 else {
                "kind": "report", "claims": [], "suggestions": ["Try adding a more specific source."],
            }

        report = advise("Rust", cursor.take, model, initial=2)
        self.assertEqual(flags, [True, False])
        self.assertEqual(report["limits"]["reason"], "unsupported")
        self.assertEqual(report["suggestions"], ["Try adding a more specific source."])

    def test_no_sources_never_invokes_model(self):
        model = mock.Mock()
        report = advise("Rust", Cursor([]).take, model)
        model.assert_not_called()
        self.assertEqual(report["used"], [])
        self.assertEqual(report["limits"]["reason"], "no_evidence")

    def test_offline_fallback_uses_existing_passages(self):
        with mock.patch.dict(os.environ, {"HTTP_PROXY": "http://example.invalid"}), \
             mock.patch("http.client.HTTPConnection") as network:
            evidence = [{"id": 10, "text": "Unrelated heading.\nRust takes ownership."},
                        {"id": 11, "text": "https://example.invalid/private"}]
            report = advise("Rust ownership", Cursor(evidence).take)
        network.assert_not_called()
        self.assertEqual(report["summary"], "Rust takes ownership.")
        self.assertEqual(report["claims"], [{"text": "Rust takes ownership.", "source_ids": ["10"]}])
        self.assertEqual(report["suggestions"], [])


class SupplementTests(unittest.TestCase):
    def test_required_code_retries_empty_example(self):
        from solus.advice import supplement
        model = mock.Mock()
        model.supplement.side_effect = [
            {"answer": "A lexer produces tokens.", "language": "", "code": ""},
            {"answer": "Check i < n.", "language": "Ruby", "code": "if i < n\n  i += 1\nend"},
        ]
        result = supplement("Show example code", [], model, require_code=True)
        self.assertEqual(result["status"], "ok")
        self.assertEqual(result["attempts"], 2)
        self.assertEqual(result["content"]["language"], "ruby")
        self.assertIn("\n  i += 1", result["content"]["code"])
        self.assertTrue(model.supplement.call_args.args[0]["require_code"])

    def test_missing_code_and_timeout_are_visible(self):
        from solus.advice import supplement
        model = mock.Mock()
        model.supplement.return_value = {"answer": "No code.", "language": "", "code": ""}
        result = supplement("Show code", [], model, require_code=True)
        self.assertEqual(result, {"status": "missing_code", "attempts": 2})
        model.supplement.side_effect = TimeoutError
        self.assertEqual(supplement("Show code", [], model, require_code=True),
                         {"status": "timeout", "attempts": 1})

class OllamaTests(unittest.TestCase):
    @staticmethod
    def mock_response(connection, status, value):
        response = mock.MagicMock(spec=http.client.HTTPResponse)
        response.status = status
        response.read.return_value = json.dumps(value).encode()
        connection.getresponse.return_value.__enter__.return_value = response

    def test_local_chat_transport_accepts_only_local_model_and_no_tools(self):
        show = mock.MagicMock()
        chat = mock.MagicMock()
        mock_response = self.mock_response
        ready = {"kind": "report", "claims": [], "suggestions": []}
        mock_response(show, 200, {"details": {"family": "qwen3"}, "model_info": {}})
        mock_response(chat, 200, {"done": True, "message": {"content": json.dumps(ready)}})
        with mock.patch("http.client.HTTPConnection", side_effect=[show, chat]) as connection:
            self.assertEqual(Ollama("qwen3:8b", 2345)({"question": "hello", "evidence": []}, timeout=8),
                             ready)
        self.assertEqual([call.args for call in connection.call_args_list],
                         [("127.0.0.1", 2345), ("127.0.0.1", 2345)])
        show_args = show.request.call_args
        self.assertEqual(show_args.args, ("POST", "/api/show"))
        self.assertEqual(json.loads(show_args.kwargs["body"]), {"model": "qwen3:8b"})
        chat_args = chat.request.call_args
        self.assertEqual(chat_args.args, ("POST", "/api/chat"))
        body = json.loads(chat_args.kwargs["body"])
        self.assertNotIn("tools", body)
        self.assertFalse(body["stream"])
        self.assertEqual(body["format"]["type"], "object")

    def test_router_sends_only_question_and_validates_mode(self):
        for reply, accepted in (({"mode": "deep"}, True),
                                ({"mode": "find", "path": "private.md"}, False),
                                ({"mode": "execute"}, False)):
            with self.subTest(reply=reply):
                adapter = Ollama("qwen3:8b")
                with mock.patch.object(adapter, "_chat", return_value=reply) as chat:
                    if accepted:
                        self.assertEqual(adapter.route("Compare topics"), "deep")
                    else:
                        with self.assertRaises(ValueError):
                            adapter.route("Compare topics")
                self.assertEqual(chat.call_args.args, ({"question": "Compare topics"},))
                self.assertEqual(chat.call_args.kwargs["schema"]["properties"]["mode"]["enum"],
                                 ["find", "deep", "count"])

    def test_remote_metadata_and_redirect_stop_before_sharing_question(self):
        for status, metadata in (
            (302, {}), (200, {"details": {"name": "test"}, "remote_model": "test"}),
            (200, {"details": {"name": "test"}, "remote_host": "https://example.invalid"}),
        ):
            with self.subTest(status=status, metadata=metadata):
                reply = mock.MagicMock()
                self.mock_response(reply, status, metadata)
                with mock.patch("http.client.HTTPConnection", return_value=reply) as connection:
                    with self.assertRaises(ValueError):
                        Ollama("test")({"question": "private"}, timeout=5)
                connection.assert_called_once()
                self.assertNotIn(b"private", reply.request.call_args.kwargs["body"])

    def test_url_and_cloud_names_are_not_options(self):
        for name in ("model:cloud", "model-cloud:14b", "https://example.invalid/model",
                     "registries.test:80/openai/model"):
            with self.subTest(name=name), self.assertRaises(ValueError):
                Ollama(name)


if __name__ == "__main__":
    unittest.main()

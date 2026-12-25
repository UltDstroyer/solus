"""Synthetic-vault integration through the command entry point."""
from contextlib import redirect_stderr, redirect_stdout
from io import StringIO
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit

from solus import cli
from solus.workspace import Store


class CliTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.vault = Path(self.temp.name)
        self.state = self.vault / "Solus"
        override = patch.object(Store, "restrict")
        override.start()
        self.addCleanup(override.stop)
        env = patch.dict(os.environ, {
            "CTX_EXTENSION_API_VERSION": "1", "CTX_CONTEXT": "parser",
        })
        env.start()
        self.addCleanup(env.stop)

    def command(self, *args, expected=0):
        output, errs = StringIO(), StringIO()
        with redirect_stdout(output), redirect_stderr(errs):
            status = cli.main(["--vault", str(self.vault), *args])
        self.assertEqual(status, expected, errs.getvalue())
        return output.getvalue()

    def note(self, name, data):
        path = self.vault / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(data)
        return path

    def ask(self, *args):
        return json.loads(self.command("ask", "--json", *args))

    def test_bare_launch_uses_configured_vault_and_state(self):
        self.note("Reference.md", "# Reference\nTest evidence.\n")
        with patch.dict(os.environ, {"SOLUS_VAULT": str(self.vault),
                                     "SOLUS_STATE_FOLDER": "SolusNew"}):
            self.command("setup")
            with patch.object(cli, "chat_loop") as chat, redirect_stdout(StringIO()):
                self.assertEqual(cli.main([]), 0)
                self.assertEqual(chat.call_count, 1)
                store, conf, args = chat.call_args.args
                self.assertEqual(store.vault, self.vault.resolve())
                self.assertEqual(store.state_name, "SolusNew")
                self.assertEqual(conf["schema"], 1)
            self.assertTrue((self.vault / "SolusNew" / "config.json").is_file())

    def test_explicit_vault_and_state_override_environment(self):
        with patch.dict(os.environ, {"SOLUS_VAULT": "/unused",
                                     "SOLUS_STATE_FOLDER": "Other"}):
            args = cli.parser().parse_args(["--vault", str(self.vault),
                                            "--state-folder", "Solus", "chat"])
            self.assertEqual(args.state_folder, "Solus")
            self.assertEqual(cli.vault_path(args.vault, args.state_folder),
                             self.vault.resolve())

    def test_vault_detection_without_environment_defaults(self):
        self.command("setup")
        with patch.dict(os.environ, {"SOLUS_VAULT": "", "SOLUS_STATE_FOLDER": ""}), \
             patch.object(cli.Path, "cwd", return_value=self.vault):
            args = cli.parser().parse_args([])
            self.assertEqual(args.state_folder, "Solus")
            self.assertEqual(cli.vault_path(args.vault, args.state_folder),
                             self.vault.resolve())

    def test_ctx_recall_memory_correction_and_forget(self):
        source = self.note("Compiler/Tokens.md", "# Tokens\nLark separates words into tokens.\n")
        self.command("setup", "--interval", "2")
        self.command("bind", "parser", "Compiler")
        added = self.ask("We decided to evaluate with golden parser fixtures.")
        memory_id, = added["saved_memories"]
        report = self.ask("Where did I leave off?")
        self.assertEqual(report["workspace"], "parser")
        self.assertEqual(report["scope_folder"], "Compiler")
        self.assertIn("golden parser fixtures", report["summary"])
        trace = Path(parse_qs(urlsplit(report["evidence"]["uri"]).query)["path"][0])
        self.assertEqual(trace.parent, self.state)
        self.assertIn("obsidian://open?", trace.read_text())
        self.assertNotIn("golden parser fixtures", trace.read_text())
        self.assertIn("# Solus evidence", self.command("evidence", report["evidence"]["id"]))
        updated = json.loads(self.command("memory", "correct", memory_id, "Decision: use inline parser fixtures."))
        new = self.ask("Where did I leave off?")
        self.assertIn("inline parser fixtures", new["summary"])
        self.assertNotIn("golden parser fixtures", new["summary"])
        self.command("memory", "forget", updated["id"])
        self.command("watch", "--once")
        self.assertEqual(self.ask("We decided to evaluate with golden parser fixtures.")["saved_memories"], [])
        self.assertFalse(list(self.state.glob("memory-*.md")))
        self.assertEqual(source.read_text(), "# Tokens\nLark separates words into tokens.\n")

    def test_cover_and_counts(self):
        self.note("CS 430/Scanners.md", "# Scanner\nThe scanner produces token objects.\n")
        self.note("CS 430/Parsers.md", "# Parser\nThe parser produces a tree.\n")
        self.note("CS 445/Models.md", "# Models\nThe model learns from labeled data.\n")
        self.note("Transcript.md", "# Record\nCompleted CS 430.\n")
        self.command("setup")
        report = self.ask("--mode", "cover", "--collection", "CS 430", "Summarize course")
        self.assertEqual({row["file"] for row in report["used"]},
                         {"CS 430/Scanners.md", "CS 430/Parsers.md"})
        self.assertIn("scanner produces", report["summary"])
        self.assertIn("parser produces", report["summary"])
        count = self.ask("How many courses?")
        self.assertEqual(count["count"]["taken"], 2)
        self.assertEqual(count["count"]["completed"], 1)

    def test_course_inventory_auto_routes_and_verifies_terms(self):
        self.note("College/Fall 2025/BIO_103/Notes.md", "Cell biology.\n")
        self.note("College/Fall 2025/BIO_103/Lecture.md", "Genetics.\n")
        self.note("College/Spring 2026/CS 361/Notes.md", "Operating systems.\n")
        self.note("College/Fall 2026/CS 361/Retake.md", "Concurrency.\n")
        self.note("College/Senior Plan.md", "Next year: PHIL 340.\n")
        self.note("Transcript.md", "Completed BIO 103.\n")
        self.command("setup")
        with patch.object(cli, "model_of") as model:
            report = self.ask("--no-learn", "What classes have I taken?")
        self.assertEqual(report["routing"], {"mode": "count", "by": "rule"})
        model.return_value.route.assert_not_called()
        model.return_value.assert_not_called()
        self.assertIsNone(report["workspace"])
        self.assertEqual(report["count"]["taken"], 2)
        self.assertEqual(report["count"]["completed"], 1)
        self.assertEqual(len(report["used"]), 4)
        by_code = {x["course"]: x for x in report["count"]["courses"]}
        self.assertEqual(set(by_code), {"bio103", "cs361"})
        self.assertEqual(set(by_code["cs361"]["terms"]), {"Spring 2026", "Fall 2026"})
        self.assertNotIn("PHIL 340", report["summary"])
        self.assertFalse(report["coverage"]["truncated"])

    def test_stale_course_inventory_does_not_claim_unverified_course(self):
        note = self.note("Fall 2025/CS 430/Notes.md", "Parsers.\n")
        self.command("setup")
        note.unlink()
        report = self.ask("List my classes")
        self.assertEqual(report["count"]["taken"], 0)
        self.assertEqual(report["used"], [])
        self.assertIn("partial", report["summary"])

    def test_greeting_needs_no_model_or_vault_evidence(self):
        self.command("setup")
        with patch.object(cli, "model_of") as model:
            report = self.ask("hi")
        model.assert_not_called()
        self.assertEqual(report["limits"]["reason"], "conversation")
        self.assertIsNone(report["evidence"])
        self.assertFalse(report["used"])
        self.assertFalse(report["saved_memories"])
        self.assertIn("Hello", self.command("ask", "hello"))

    def test_social_acknowledgments_never_search_or_invoke_model(self):
        self.command("setup")
        with patch.object(cli, "model_of") as model, \
             patch.object(cli.index, "retrieve") as retrieve:
            for text in ("awesome, thank you", "Perfect! Thanks!", "it works",
                         "Thank you so much", "got it", "good night"):
                with self.subTest(text=text):
                    report = self.ask(text)
                    self.assertEqual(report["limits"]["reason"], "conversation")
                    self.assertFalse(report["used"])
                    self.assertIsNone(report["evidence"])
                    self.assertFalse(report["saved_memories"])
            model.assert_not_called()
            retrieve.assert_not_called()
        for text in ("Thanks, explain lexers", "Great, what classes have I taken?",
                     "What is awesome?", "Tell me about gratitude"):
            self.assertIsNone(cli.greeting(text))

    def test_acknowledgment_preserves_course_followup_context(self):
        self.note("CS 430/Lexer.md", "# Lexer\nA lexer converts characters into tokens.\n")
        self.command("setup")
        with Store(self.vault) as store, redirect_stdout(StringIO()) as output:
            session = cli.ChatSession()
            conf = cli.load_config(store)
            session.respond(store, conf, "Tell me about lexers in CS 430")
            previous = session.last_course_question
            with patch.object(cli, "model_of") as model:
                session.respond(store, conf, "awesome, thank you")
                model.assert_not_called()
            self.assertEqual(session.last_course_question, previous)
            self.assertIn("You're welcome!", output.getvalue())
            session.respond(store, conf, "Tell me more")
            self.assertEqual(session.last_report["coverage"]["collection"], "cs430")

    def test_conversation_uses_only_recent_same_session_text(self):
        self.note("Private.md", "Unrelated vault material.\n")
        self.command("setup")
        class Model:
            def __init__(self):
                self.requests = []

            def conversation_route(self, payload, *, timeout):
                return {"mode": "chat"}

            def conversation(self, payload, *, timeout):
                self.requests.append(payload)
                return {"answer": "We can explore that idea together."}

        model = Model()
        with Store(self.vault) as store, patch.object(cli, "model_of", return_value=model), \
             patch.object(cli.index, "retrieve") as retrieve, \
             patch.object(cli.memory, "capture") as capture:
            conf = cli.load_config(store)
            one, two = cli.ChatSession(), cli.ChatSession()
            output = StringIO()
            one.respond(store, conf, "I think a story about a lighthouse would be fun.", stream=output)
            one.respond(store, conf, "What about the ending?", stream=output)
            two.respond(store, conf, "I think a garden would be fun.", stream=output)
            retrieve.assert_not_called()
            capture.assert_not_called()
            self.assertEqual(model.requests[0]["history"], [])
            self.assertIn("lighthouse", model.requests[1]["history"][0]["text"])
            self.assertEqual(model.requests[2]["history"], [])
            self.assertNotIn("Unrelated vault material", str(model.requests))
            self.assertIsNone(one.last_report["evidence"])
            self.assertEqual(one.last_report["routing"]["mode"], "chat")
            self.assertIn("We can explore", output.getvalue())

    def test_explicit_personal_recall_wins_over_conversation_classifier(self):
        self.note("CS 430/Lexer.md", "# Lexer\nA lexer converts characters into tokens.\n")
        self.command("setup")
        class Model:
            def conversation_route(self, payload, *, timeout):
                raise AssertionError("Course recall must not invoke conversation router")

            def conversation(self, payload, *, timeout):
                raise AssertionError("Course recall must not use conversation mode")

            def __call__(self, payload, *, timeout):
                return {"kind": "report", "claims": [
                    {"text": "A lexer converts characters into tokens.",
                     "source_ids": [payload["evidence"][0]["id"]]}], "suggestions": []}

        with Store(self.vault) as store, patch.object(cli, "model_of", return_value=Model()):
            session = cli.ChatSession()
            session.respond(store, cli.load_config(store), "What did I learn in CS 430?", stream=StringIO())
            self.assertEqual(session.last_report["coverage"]["collection"], "cs430")
            self.assertTrue(session.last_report["used"])
            self.assertNotEqual(session.last_report["routing"]["mode"], "chat")

    def test_explicit_chat_mode_and_bounded_history(self):
        self.command("setup")
        class Model:
            def conversation(self, payload, *, timeout):
                self.payload = payload
                return {"answer": "A concise reply."}
        model = Model()
        with Store(self.vault) as store, patch.object(cli, "model_of", return_value=model):
            session = cli.ChatSession()
            session.history = [{"role": "user", "text": str(i) + "x" * 3000} for i in range(20)]
            session.respond(store, cli.load_config(store), "/chat Let's discuss a story.", stream=StringIO())
            self.assertEqual(session.last_report["routing"]["by"], "explicit")
            self.assertLessEqual(len(model.payload["history"]), 12)
            self.assertLessEqual(sum(len(row["text"]) for row in model.payload["history"]), 12000)
            self.assertLessEqual(len(session.history), 12)

    def test_router_accepts_only_bounded_modes(self):
        class Router:
            def __init__(self, mode):
                self.mode = mode

            def route(self, question, *, timeout):
                return self.mode

        self.assertEqual(cli.choose_mode("Explain the relationship", None, Router("deep")),
                         ("deep", "model"))
        self.assertEqual(cli.choose_mode("Explain the relationship", None, Router("count")),
                         ("find", "fallback"))
        self.assertEqual(cli.choose_mode("Explain the relationship", None, Router("/etc/passwd")),
                         ("find", "fallback"))

    def test_explicit_lookup_is_model_free_and_does_not_learn(self):
        note = self.note("Reference.md", "# Parser\nA parser constructs syntax trees.\n")
        original = note.read_bytes()
        self.command("setup")
        with patch.object(cli, "model_of", side_effect=AssertionError("model invoked")), \
             patch.object(cli.memory, "capture", side_effect=AssertionError("memory capture invoked")):
            report = self.ask("--mode", "lookup", "parser")
            self.assertEqual(report["routing"], {"mode": "lookup", "by": "explicit", "retrieval_mode": "find"})
            self.assertEqual(report["limits"]["model_calls"], 0)
            self.assertIn("syntax trees", report["summary"])
            self.assertIsNotNone(report["evidence"])
            with Store(self.vault) as store:
                session = cli.ChatSession()
                output = StringIO()
                session.respond(store, cli.load_config(store), "/lookup parser", stream=output)
                self.assertIn("syntax trees", output.getvalue())
                self.assertEqual(session.last_report["routing"]["mode"], "lookup")
        self.assertEqual(note.read_bytes(), original)

    def test_explicit_recall_mode_overrides_math_autorouting(self):
        self.note("Math.md", "# Math\n2+2 is a sample expression.\n")
        self.command("setup")
        report = self.ask("--mode", "find", "2+2")
        self.assertEqual(report["routing"]["mode"], "find")
        self.assertNotIn("calculation", report)

    def test_confirmed_completion_followup_is_persistent_and_forgettable(self):
        self.note("Fall 2025/BIO 103/Notes.md", "Genetics.\n")
        self.note("Spring 2026/CS 361/Notes.md", "Concurrency.\n")
        self.command("setup")
        session = cli.ChatSession()
        with Store(self.vault) as store, redirect_stdout(StringIO()) as output:
            conf = cli.load_config(store)
            session.respond(store, conf, "What classes have I taken?")
            session.respond(store, conf, "mark them down as completed")
            self.assertIn("Reply yes", output.getvalue())
            self.assertEqual(cli.memory.records(store), [])
            session.respond(store, conf, "yes")
            self.assertEqual(len(cli.memory.records(store)), 2)
        report = self.ask("What classes have I completed?")
        self.assertEqual(report["count"]["completed"], 2)
        self.assertTrue(all(c["self_reported_completion"] for c in report["count"]["courses"]))
        records = json.loads(self.command("memory", "list"))
        self.command("memory", "forget", records[0]["id"])
        self.assertEqual(self.ask("How many courses have I completed?")["count"]["completed"], 1)

    def test_completion_followup_cancel_and_no_learn(self):
        self.note("Fall 2025/BIO 103/Notes.md", "Genetics.\n")
        self.command("setup")
        session = cli.ChatSession()
        with Store(self.vault) as store, redirect_stdout(StringIO()):
            conf = cli.load_config(store)
            session.respond(store, conf, "mark them down as completed")
            self.assertFalse(session.pending)
            session.respond(store, conf, "What classes have I taken?")
            session.respond(store, conf, "mark them down as completed", learn=False)
            self.assertFalse(session.pending)
            session.respond(store, conf, "mark them down as completed")
            session.respond(store, conf, "cancel")
            self.assertEqual(cli.memory.records(store), [])

    def test_course_topics_use_course_collection(self):
        self.note("Fall 2026/CS 445/Notes.md", "# Ensembles\nBagging combines models.\n")
        self.note("Fall 2026/CS 445/Other.md", "# Classifiers\nLDA separates classes.\n")
        self.note("Senior Plan.md", "CS 445 is Machine Learning.\n")
        self.command("setup")
        report = self.ask("What did I learn in CS 445?")
        self.assertEqual(report["routing"]["mode"], "cover")
        self.assertEqual({row["file"] for row in report["used"]},
                         {"Fall 2026/CS 445/Notes.md", "Fall 2026/CS 445/Other.md"})
        self.assertIn("Bagging combines", report["summary"])
        self.assertIn("LDA separates", report["summary"])

    def test_course_overview_never_sends_other_course_or_project_notes(self):
        self.note("College/CS 430/Lexer.md", "# Lexer\nA lexer converts characters to tokens.\n")
        self.note("College/CS 450/Capstone.md", "# CS 430\nDeveloped waypoint_creation.\n")
        self.note("Projects/Capstone.md", "CS 430 was mentioned. Planned capstone sprint 2.\n")
        self.note("College/CS 430/CS 450/Mixed.md", "Ambiguous project folder.\n")
        self.command("setup")
        calls = []

        def model(payload, *, timeout):
            calls.append(payload)
            evidence = payload["evidence"]
            return {"kind": "report", "claims": [
                {"text": "A lexer converts characters to tokens.", "source_ids": [evidence[0]["id"]]}
            ], "suggestions": []}

        with patch.object(cli, "model_of", return_value=model):
            for question in ("what did i do in cs 430", "what did i learn in CS430"):
                with self.subTest(question=question):
                    report = self.ask(question)
                    self.assertEqual(report["coverage"]["collection"], "cs430")
                    self.assertEqual(report["routing"]["by"], "course_scope")
                    self.assertEqual({row["file"] for row in report["used"]},
                                     {"College/CS 430/Lexer.md"})
                    self.assertNotIn("waypoint", report["summary"])
        self.assertEqual(len(calls), 2)
        for call in calls:
            self.assertNotIn("waypoint", str(call["evidence"]))
            self.assertNotIn("capstone", str(call["evidence"]).lower())
            self.assertNotIn("Ambiguous project", str(call["evidence"]))

    def test_named_course_missing_or_conflicting_collection_stays_empty(self):
        self.note("CS 445/Notes.md", "CS 430 is mentioned in this unrelated note.\n")
        self.note("CS 430/Notes.md", "Lexical analysis.\n")
        self.command("setup")
        with patch.object(cli, "model_of") as model:
            missing = self.ask("What did I do in CS 999?")
            conflicting = self.ask("--collection", "CS 445", "What did I do in CS 430?")
            model.return_value.assert_not_called()
            model.return_value.general.assert_not_called()
        for report in (missing, conflicting):
            self.assertEqual(report["limits"]["reason"], "no_evidence")
            self.assertFalse(report["used"])
            self.assertEqual(report["routing"]["by"], "course_scope")

    def test_course_topic_followup_prioritizes_actual_lexer_notes(self):
        self.note("CS 430/Lexer.md", "# Lexer\nA lexer converts characters to tokens.\n")
        self.note("CS 430/Other.md", "# Types\nStatic type checks.\n")
        self.note("CS 445/Lexers.md", "# Lexers\nAn unrelated example.\n")
        self.command("setup")
        session = cli.ChatSession()
        with Store(self.vault) as store, redirect_stdout(StringIO()) as output:
            conf = cli.load_config(store)
            session.respond(store, conf, "What did I learn in CS 430?")
            session.respond(store, conf, "Tell me about lexers")
            report = session.last_report
            self.assertEqual(report["routing"]["mode"], "topic")
            self.assertEqual(report["coverage"]["collection"], "cs430")
            self.assertEqual({row["file"] for row in report["used"]}, {"CS 430/Lexer.md"})
            self.assertIn("converts characters to tokens", output.getvalue())
            session.respond(store, conf, "Tell me about lexers in CS 445")
            self.assertEqual(session.last_report["coverage"]["collection"], "cs445")
            session.respond(store, conf, "What classes have I taken?")
            self.assertEqual(session.last_report["routing"]["mode"], "count")
            self.assertIsNone(session.last_course_question)

    def test_course_topic_unsupported_model_uses_verified_excerpts(self):
        self.note("CS 430/Lexer.md", "# Lexer\nA lexer converts characters to tokens.\n")
        self.command("setup")
        with patch.object(cli, "model_of", return_value=lambda *_a, **_k: {
            "kind": "report", "claims": [], "suggestions": ["No answer."]
        }):
            report = self.ask("Tell me about lexers in CS 430")
        self.assertEqual(report["limits"]["reason"], "topic_excerpts")
        self.assertFalse(report["limits"]["model_used"])
        self.assertIn("converts characters to tokens", report["summary"])
        self.assertEqual(report["suggestions"], [])

    def test_unrelated_question_does_not_force_prior_course(self):
        self.note("CS 430/Lexer.md", "# Lexer\nA lexer converts characters to tokens.\n")
        self.note("Personal/Garden.md", "# Tomatoes\nTomatoes grow in sunlight.\n")
        self.command("setup")
        with Store(self.vault) as store, redirect_stdout(StringIO()):
            session = cli.ChatSession()
            conf = cli.load_config(store)
            session.respond(store, conf, "What did I learn in CS 430?")
            session.respond(store, conf, "Tell me about tomatoes")
            self.assertNotEqual(session.last_report["routing"]["mode"], "topic")
            self.assertIn("Tomatoes grow", session.last_report["summary"])
            self.assertIsNone(session.last_course_question)

    def test_chat_presentation_groups_courses_and_keeps_json(self):
        self.note("College/Fall 2025/BIO 103/Notes.md", "Genetics.\n")
        self.note("College/Spring 2026/CS 361/Notes.md", "Concurrency.\n")
        self.command("setup")
        report = self.ask("What classes have I taken?")
        screen = StringIO()
        cli.display(report, screen)
        output = screen.getvalue()
        self.assertIn("Solus", output)
        self.assertIn("Courses", output)
        self.assertLess(output.index("Fall 2025"), output.index("Spring 2026"))
        self.assertIn("BIO 103", output)
        self.assertIn("Sources", output)
        self.assertNotIn("College/Fall 2025/BIO 103/Notes.md", output)
        self.assertIn("College/Fall 2025/BIO 103/Notes.md",
                      str(report["used"]))
        expanded = StringIO()
        cli.display(report, expanded, details=True)
        self.assertIn("College/Fall 2025/BIO 103/Notes.md", expanded.getvalue())

    def test_chat_commands_do_not_invoke_model(self):
        self.command("setup")
        session = cli.ChatSession()
        with Store(self.vault) as store, redirect_stdout(StringIO()) as output:
            conf = cli.load_config(store)
            with patch.object(cli, "ask") as ask:
                session.respond(store, conf, "/help")
                session.respond(store, conf, "/ctx")
                session.respond(store, conf, "/scan")
                session.respond(store, conf, "/details")
                session.respond(store, conf, "/restart")
                ask.assert_not_called()
            self.assertIn("Index refreshed", output.getvalue())
            self.assertIn("Unknown chat command", output.getvalue())

    def test_general_knowledge_fallback_has_no_vault_citations(self):
        self.command("setup")
        class Model:
            def general(self, question, *, timeout):
                self.question = question
                return {"answer": "Photosynthesis converts light energy into chemical energy."}
        model = Model()
        with patch.object(cli, "model_of", return_value=model):
            report = self.ask("Tell me about photosynthesis")
        self.assertEqual(model.question, "Tell me about photosynthesis")
        self.assertEqual(report["routing"], {"mode": "general", "by": "fallback"})
        self.assertEqual(report["knowledge_origin"], "model_knowledge")
        self.assertFalse(report["used"])
        self.assertIsNone(report["evidence"])
        screen = StringIO()
        cli.display(report, screen)
        self.assertIn("General knowledge", screen.getvalue())
        self.assertIn("Photosynthesis", screen.getvalue())

    def test_personal_and_source_only_queries_do_not_fall_back(self):
        self.command("setup")
        class Model:
            def general(self, question, *, timeout):
                raise AssertionError("General mode must not be called")
        with patch.object(cli, "model_of", return_value=Model()):
            for question in ("What did I learn?", "What is in my notes?", "What is my grade?"):
                with self.subTest(question=question):
                    report = self.ask(question)
                    self.assertEqual(report["limits"]["reason"], "no_evidence")
            report = self.ask("--mode", "find", "What is photosynthesis?")
            self.assertEqual(report["limits"]["reason"], "no_evidence")

    def test_explicit_general_mode_does_not_read_notes_or_save_memories(self):
        self.note("Reference.md", "Private example.")
        self.command("setup")
        class Model:
            def general(self, question, *, timeout):
                return {"answer": "A lexer converts characters into tokens."}
        with patch.object(cli, "model_of", return_value=Model()), \
             patch.object(cli.index, "retrieve") as retrieve:
            report = self.ask("--mode", "general", "What is a lexer?")
            retrieve.assert_not_called()
        self.assertEqual(report["routing"]["by"], "explicit")
        self.assertEqual(report["saved_memories"], [])
        self.assertIsNone(report["evidence"])

    def test_generated_example_retains_topic_and_separate_provenance(self):
        self.note("CS 430/Lexer.md", "# Lexer\nA lexer converts characters into tokens.\n")
        self.note("CS 450/Code.md", "# Code\nUnrelated waypoint example.\n")
        self.command("setup")
        class Model:
            def __init__(self):
                self.requests = []

            def __call__(self, payload, *, timeout):
                return {"kind": "report", "claims": [
                    {"text": "A lexer converts characters into tokens.",
                     "source_ids": [payload["evidence"][0]["id"]]}], "suggestions": []}

            def supplement(self, payload, *, timeout):
                self.requests.append(payload)
                return {"answer": "Here is an illustrative token check.",
                        "language": "python", "code": "if i < len(text):\n    token = text[i]"}

        model = Model()
        with Store(self.vault) as store, patch.object(cli, "model_of", return_value=model):
            session = cli.ChatSession()
            conf = cli.load_config(store)
            output = StringIO()
            session.respond(store, conf, "Tell me about lexers in CS 430", stream=output)
            session.respond(store, conf, "show example code", stream=output)
            report = session.last_report
            self.assertEqual(report["knowledge_origin"], "hybrid")
            self.assertEqual(report["supplement"]["origin"], "model_knowledge")
            self.assertEqual(report["coverage"]["collection"], "cs430")
            self.assertIn("lexers", model.requests[-1]["question"])
            self.assertNotIn("waypoint", str(model.requests[-1]))
            self.assertNotIn("CS 430/Lexer.md", str(model.requests[-1]))
            self.assertEqual({row["file"] for row in report["used"]}, {"CS 430/Lexer.md"})
            self.assertNotIn("if i <", report["summary"])
            self.assertIn("if i < len(text):\n    token", output.getvalue())
            self.assertIn("not original coursework", output.getvalue())

    def test_source_only_requests_do_not_add_generated_examples(self):
        self.note("CS 430/Lexer.md", "# Lexer\nA lexer converts characters into tokens.\n")
        self.command("setup")
        class Model:
            def __call__(self, payload, *, timeout):
                return {"kind": "report", "claims": [
                    {"text": "A lexer converts characters into tokens.",
                     "source_ids": [payload["evidence"][0]["id"]]}], "suggestions": []}

            def supplement(self, payload, *, timeout):
                raise AssertionError("Source-only questions must not request a supplement")

        with patch.object(cli, "model_of", return_value=Model()):
            for args in (("Show exact example code from my notes in CS 430",),
                         ("--mode", "find", "Explain lexers in CS 430"),
                         ("What did I do in CS 430?",)):
                report = self.ask(*args)
                self.assertNotIn("supplement", report)

    def test_stale_and_out_of_scope_sources(self):
        original = self.note("Study/Rust.md", "# Rust\nRust handles lifetimes.\n")
        outside = self.note("Private/Secret.md", "# Rust\nNever use this file.\n")
        self.command("setup", "--root", "Study")
        initial = self.ask("rust")
        self.assertNotIn("Private", str(initial["used"]))
        original.write_text("# TypeScript\nNo old text.\n")
        report = self.ask("rust")
        self.assertNotIn("handles lifetimes", report["summary"])
        self.assertIn("changed", " ".join(report["gaps"]))
        moved = original.with_name("Moved.md")
        original.rename(moved)
        self.command("scan")
        self.assertEqual(self.ask("TypeScript")["used"][0]["file"], "Study/Moved.md")
        self.assertEqual(outside.read_text(), "# Rust\nNever use this file.\n")

    def test_advisory_no_action(self):
        self.note("Plan.md", "# Plan\nParser tests use fixtures.\n")
        self.command("setup")
        self.command("setup", "--model", "model:test")
        with patch.object(cli, "model_of", return_value=lambda p, timeout: {
            "kind": "report",
            "claims": [{"text": "Parser tests use fixtures.", "source_ids": [p["evidence"][0]["id"]]}],
            "suggestions": ["Consider adding a missing-token case."],
        }):
            report = self.ask("How should I improve the parser plan?")
        self.assertEqual(report["suggestions"], ["Consider adding a missing-token case."])
        self.assertEqual(json.loads(self.command("memory", "list")), [])
        self.assertEqual({x.name for x in self.vault.iterdir()}, {"Plan.md", "Solus"})

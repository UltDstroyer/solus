import tempfile
import unittest
from pathlib import Path

from solus import chats, cli
from solus.workspace import Store


class ChatHistoryTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.vault = Path(temp.name)
        self.store = Store(self.vault, create=True)
        self.addCleanup(self.store.close)

    def test_new_switch_rename_delete_and_reopen(self):
        first = chats.create_chat(self.store)
        second = chats.create_chat(self.store)
        turn = chats.append_user(self.store, first, "Coursework question")
        chats.append_reply(self.store, first, turn, "Answer", "Sources",
                           {"courses": ["cs445"]})
        chats.rename_chat(self.store, first, "Machine learning")
        self.assertEqual(chats.get_chat(self.store, second)["messages"], [])
        with Store(self.vault) as reopened:
            self.assertEqual(chats.get_chat(reopened, first)["title"], "Machine learning")
            self.assertEqual(chats.get_chat(reopened, first)["messages"][1]["details"], "Sources")
            self.assertEqual(chats.get_chat(reopened, first)["context"]["courses"], ["cs445"])
            chats.delete_chat(reopened, first)
            self.assertEqual([row["id"] for row in chats.list_chats(reopened)], [second])
        with self.assertRaises(ValueError):
            chats.get_chat(self.store, first)
        self.assertEqual(chats.get_chat(self.store, second)["messages"], [])

    def test_reply_never_moves_to_other_chat_or_revives_deleted_chat(self):
        first = chats.create_chat(self.store)
        second = chats.create_chat(self.store)
        turn = chats.append_user(self.store, first, "Question")
        with self.assertRaises(ValueError):
            chats.append_reply(self.store, second, turn, "Wrong chat")
        chats.delete_chat(self.store, first)
        with self.assertRaises(ValueError):
            chats.append_reply(self.store, first, turn, "Late response")
        self.assertEqual(chats.get_chat(self.store, second)["messages"], [])

    def test_stale_response_does_not_overwrite_newer_message(self):
        identifier = chats.create_chat(self.store)
        first = chats.append_user(self.store, identifier, "First")
        second = chats.append_user(self.store, identifier, "Second")
        with self.assertRaises(ValueError):
            chats.append_reply(self.store, identifier, first, "Stale")
        chats.append_reply(self.store, identifier, second, "Current")
        self.assertEqual([x["text"] for x in chats.get_chat(self.store, identifier)["messages"]],
                         ["First", "Second", "Current"])

    def test_delete_chat_does_not_delete_independent_memory_or_source(self):
        identifier = chats.create_chat(self.store)
        note = self.vault / "Original.md"
        note.write_text("Source")
        self.store.write_json("memories.json", {"test": True})
        chats.delete_chat(self.store, identifier)
        self.assertEqual(note.read_text(), "Source")
        self.assertEqual(self.store.read_json("memories.json"), {"test": True})

    def test_invalid_identifier_cannot_access_other_files(self):
        with self.assertRaises(ValueError):
            chats.delete_chat(self.store, "../Original.md")

    def test_session_output_can_be_captured_without_global_redirect(self):
        from io import StringIO
        session = cli.ChatSession()
        output = StringIO()
        session.respond(self.store, {}, "/help", stream=output)
        self.assertIn("/details", output.getvalue())
        self.assertIn("/exit", output.getvalue())

    def test_restore_session_does_not_restore_pending_confirmation(self):
        try:
            from solus import gui
        except ImportError:
            self.skipTest("Tkinter is unavailable in this Python environment")
        restored = gui.restore_session({"context": {
            "courses": ["cs445"], "last_course_question": "What did I learn in CS 445?",
            "pending": ["cs445"]}})
        self.assertEqual(restored.courses, ["cs445"])
        self.assertEqual(restored.pending, [])
        self.assertEqual(restored.last_course_question, "What did I learn in CS 445?")

    def test_conversation_history_survives_reopen_without_crossing_chats(self):
        try:
            from solus import gui
        except ImportError:
            self.skipTest("Tkinter is unavailable in this Python environment")
        first, second = chats.create_chat(self.store), chats.create_chat(self.store)
        session = cli.ChatSession()
        session.history = [{"role": "user", "text": "A lighthouse story"},
                           {"role": "assistant", "text": "An interesting setting."}]
        turn = chats.append_user(self.store, first, "A lighthouse story")
        chats.append_reply(self.store, first, turn, "An interesting setting.",
                           context=gui.session_context(session))
        with Store(self.vault) as reopened:
            restored = gui.restore_session(chats.get_chat(reopened, first))
            unrelated = gui.restore_session(chats.get_chat(reopened, second))
        self.assertEqual(restored.history, session.history)
        self.assertEqual(unrelated.history, [])
        self.assertEqual(restored.pending, [])

"""Exercise memory rules, source verification and forget on synthetic statements."""

import json
from pathlib import Path
import tempfile
import unittest

from solus import memory


class TestStore:
    """Minimal file-backed double for the storage boundary layer."""

    def __init__(self, root):
        self.root = root

    def read_text(self, name, default=None):
        try:
            return (self.root / name).read_text()
        except FileNotFoundError:
            return default

    def write_text(self, name, text):
        (self.root / name).write_text(text)

    def read_json(self, name, default=None):
        result = self.read_text(name)
        return default if result is None else json.loads(result)

    def write_json(self, name, value):
        self.write_text(name, json.dumps(value))

    def unlink(self, name, missing_ok=True):
        (self.root / name).unlink(missing_ok=missing_ok)


class MemoryTests(unittest.TestCase):
    def setUp(self):
        home = tempfile.TemporaryDirectory()
        self.addCleanup(home.cleanup)
        root = Path(home.name) / "Solus"
        root.mkdir()
        self.store = TestStore(root)

    def test_automatic_capture_has_scope_and_original_source(self):
        found = memory.capture(self.store,
                               "We decided to build offline.\nSolus should use CTX.\nI prefer short replies.",
                               scope="solus")
        self.assertEqual(["decision", "decision", "preference"], [x["kind"] for x in found])
        self.assertTrue(all(x["scope"] == "solus" for x in found))
        self.assertEqual(found, memory.active(self.store))
        item = found[0]
        path = self.store.root.parent / item["source"]
        self.assertEqual(path.read_text().splitlines()[item["start"] - 1], item["text"])
        self.assertIn("Source: direct user statement", path.read_text())
        self.assertIn("Workspace: solus", path.read_text())

    def test_no_storage_for_questions_transient_or_quoted_text(self):
        items = memory.capture(self.store, """Do we prefer nightly backups?
I prefer short replies?
I prefer coffee right now.
I might prefer that.
Decision: maybe we should use Python.
> I prefer to use Lisp.
~~~txt
Decision: use Lisp.
~~~
"Decision: use Lisp."
Decision:
Thanks for your help.""")
        self.assertEqual(items, [])
        self.assertEqual(list(self.store.root.iterdir()), [])

    def test_deduplication_does_not_cross_workspaces(self):
        first = memory.capture(self.store, "I prefer clear output.", "a")
        self.assertEqual([], memory.capture(self.store, "I PREFER  CLEAR OUTPUT!", "a"))
        self.assertNotEqual(first, memory.capture(self.store, "I prefer clear output.", "b"))
        self.assertEqual(2, len(memory.active(self.store)))

    def test_explicit_multiline_capture_tracks_inclusive_range(self):
        found, = memory.capture(self.store, "Line 1.\nLine 2.", explicit=True)
        self.assertEqual(3, found["start"])
        self.assertEqual(4, found["end"])
        self.assertEqual("explicit", found["kind"])
        self.assertEqual([found], memory.active(self.store))

    def test_supersession_keeps_history_only_until_forgotten(self):
        old, = memory.capture(self.store, "Decision: use Python.", "solus")
        new = memory.correct(self.store, old["id"], "Decision: use Rust.")
        self.assertEqual(old["id"], new["supersedes"])
        self.assertEqual("solus", new["scope"])
        self.assertLess(old["created_at"], new["created_at"])
        self.assertEqual([new], memory.active(self.store))
        history = memory.records(self.store)
        self.assertEqual("superseded", history[0]["status"])
        self.assertEqual(new["id"], history[0]["superseded_by"])
        self.assertEqual([], memory.capture(self.store, old["text"], "solus"))
        memory.forget(self.store, new["id"])
        self.assertEqual([], memory.records(self.store))
        self.assertEqual([], memory.capture(self.store, "DECISION: USE RUST", "other"))
        self.assertEqual([], memory.capture(self.store, "Decision: use Python.", "other"))
        self.assertEqual([memory.LEDGER], [p.name for p in self.store.root.iterdir()])
        self.assertNotIn("Rust", (self.store.root / memory.LEDGER).read_text())

    def test_automatic_correction_only_with_valid_active_target(self):
        old, = memory.capture(self.store, "Fact: VS Code is our editor.", "work")
        statement = f"Correction [{old['id']}]: Fact: Neovim is our editor."
        new, = memory.capture(self.store, statement)
        self.assertEqual(old["id"], new["supersedes"])
        self.assertEqual("work", new["scope"])
        self.assertEqual([], memory.capture(self.store, statement))

    def test_explicit_memory_id_does_not_allow_paths(self):
        with self.assertRaises(ValueError):
            memory.forget(self.store, "../note.md")
        with self.assertRaises(ValueError):
            memory.correct(self.store, "../note.md", "new")
        with self.assertRaises(ValueError):
            memory.capture(self.store, "Decision: use Rust", "../work")

    def test_forgotten_source_removes_copies_and_their_corrected_versions(self):
        a, = memory.capture(self.store, "Fact: Initial.", "a")
        b, = memory.capture(self.store, "Fact: Initial.", "b")
        new = memory.correct(self.store, b["id"], "Fact: Revised.")
        memory.forget(self.store, a["id"])
        self.assertEqual([], memory.active(self.store))
        self.assertEqual([], memory.capture(self.store, new["text"], "c"))

    def test_changed_or_removed_source_is_not_active(self):
        orig, = memory.capture(self.store, "Decision: Use Rust.", "solus")
        source = self.store.root.parent / orig["source"]
        source.write_text(source.read_text().replace("Use Rust", "Use Go"))
        self.assertEqual([], memory.active(self.store))
        source.unlink()
        self.assertEqual([], memory.active(self.store))
        self.assertEqual([orig], memory.records(self.store))

    def test_interrupted_forget_is_excluded_and_can_retry_cleanup(self):
        old, = memory.capture(self.store, "Fact: Retain this until forgotten.")
        real_unlink = self.store.unlink
        self.store.unlink = lambda *_args, **_kwargs: self.fail_unlink()
        with self.assertRaises(OSError):
            memory.forget(self.store, old["id"])
        self.assertEqual([], memory.active(self.store))
        self.store.unlink = real_unlink
        memory.forget(self.store, old["id"])
        self.assertEqual([], memory.capture(self.store, old["text"]))

    @staticmethod
    def fail_unlink():
        raise OSError("simulated interruption")


if __name__ == "__main__":
    unittest.main()

import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from solus import index, reference
from solus.workspace import Store


class ReferenceTests(unittest.TestCase):
    def test_follow_pin_and_resume(self):
        panel = reference.Selection()
        self.assertTrue(panel.update("trees"))
        self.assertFalse(panel.update("trees"))
        panel.pinned = True
        self.assertFalse(panel.update("E0382"))
        self.assertFalse(panel.update(None))
        self.assertEqual(panel.current, "trees")
        panel.pinned = False
        self.assertTrue(panel.update("E0382"))
        self.assertTrue(panel.update("trees"))
        self.assertTrue(panel.update(None))

    def test_private_current_tokens_only(self):
        with tempfile.TemporaryDirectory() as tmp, patch.dict(os.environ, {"XDG_RUNTIME_DIR": tmp}):
            path = Path(tmp) / "solus-reference"
            path.write_text("E0502")
            path.chmod(0o600)
            self.assertEqual(reference.signal(), "E0502")
            os.utime(path, (1, 1))
            self.assertIsNone(reference.signal())
            path.write_text("https://example.org")
            self.assertIsNone(reference.signal())
            path.write_text("rust")
            path.chmod(0o644)
            self.assertIsNone(reference.signal())
            path.rename(path.parent / "target")
            path.symlink_to("target")
            self.assertIsNone(reference.signal())

    def test_notes_are_verified_and_scoped(self):
        with tempfile.TemporaryDirectory() as tmp, Store(Path(tmp), create=True) as store:
            root = Path(tmp) / "Course"
            root.mkdir()
            path = root / "Rust.md"
            path.write_text("# Ownership\nA move transfers ownership.\n")
            (Path(tmp) / "Other.md").write_text("# Ownership\nUnrelated private fact.\n")
            data = index.build_index(Path(tmp), ["."], "Solus")
            store.write_json("recall-index.json", data)
            result = reference.excerpts(store, ["Course"], "E0382")
            self.assertIn("A move transfers ownership", result)
            self.assertNotIn("private fact", result)
            path.write_text("changed")
            self.assertIn("No matching", reference.excerpts(store, ["Course"], "E0382"))

from pathlib import Path
import os
import subprocess
import sys
import tempfile
import unittest

from solus.workspace import BoundaryError, Store


class StateTests(unittest.TestCase):
    def test_one_folder_and_atomic_state(self):
        with tempfile.TemporaryDirectory() as directory:
            vault = Path(directory)
            original = vault / "note.md"
            original.write_text("source")
            with Store(vault, create=True) as state:
                with state.lock():
                    state.write_json("index.json", {"epoch": 1})
                    state.write_json("index.json", {"epoch": 2})
                    self.assertEqual(state.read_json("index.json"), {"epoch": 2})
                    with self.assertRaises(BoundaryError):
                        state.write_text("../note.md", "bad")
                    # Open a fresh directory description anchored to the existing fd.
                    # Do not depend on the enumeration offset of the stored fd.
                    listing_fd = os.open(".", os.O_RDONLY | os.O_DIRECTORY | os.O_CLOEXEC,
                                         dir_fd=state.fd)
                    try:
                        self.assertEqual(sorted(os.listdir(listing_fd)), ["index.json", "state.lock"])
                    finally:
                        os.close(listing_fd)
            with Store(vault) as reopened:
                self.assertEqual(reopened.read_json("index.json"), {"epoch": 2})
                self.assertEqual(sorted(p.name for p in reopened.root.iterdir()),
                                 ["index.json", "state.lock"])
            self.assertEqual(original.read_text(), "source")
            self.assertEqual({p.name for p in vault.iterdir()}, {"note.md", "Solus"})

    def test_state_symlink_and_link_are_refused(self):
        with tempfile.TemporaryDirectory() as directory:
            vault = Path(directory)
            original = vault / "note.md"
            original.write_text("source")
            with Store(vault, create=True) as state:
                (state.root / "symlink.json").symlink_to(original)
                os.link(original, state.root / "hard.json")
                with self.assertRaises(OSError):
                    state.write_text("symlink.json", "bad")
                with self.assertRaises(BoundaryError):
                    state.write_text("hard.json", "bad")
            self.assertEqual(original.read_text(), "source")

    def test_state_folder_cannot_be_a_symlink(self):
        with tempfile.TemporaryDirectory() as directory, tempfile.TemporaryDirectory() as target:
            vault = Path(directory)
            (vault / "Solus").symlink_to(target, target_is_directory=True)
            with self.assertRaises(OSError):
                Store(vault, create=True)
            self.assertFalse(list(Path(target).iterdir()))

    def test_actual_kernel_write_boundary(self):
        snippet = """
from pathlib import Path
import sys
from solus.workspace import BoundaryError, Store
v = Path(sys.argv[1])
with Store(v, create=True) as s:
    try:
        s.restrict()
    except BoundaryError as e:
        print(str(e))
        raise SystemExit(77)
    with s.lock():
        s.write_text("ok", "one")
        s.write_text("ok", "two")
        assert s.read_text("ok") == "two"
        for path in (v / "new.md", v / "outside.md"):
            try:
                path.write_text("forbidden")
            except PermissionError:
                pass
            else:
                raise AssertionError("kernel allowed an outside write")
"""
        with tempfile.TemporaryDirectory() as directory:
            vault = Path(directory)
            (vault / "outside.md").write_text("source")
            result = subprocess.run([sys.executable, "-B", "-c", snippet, directory],
                                    capture_output=True, text=True, timeout=10)
            if result.returncode == 77 and not os.environ.get("SOLUS_REQUIRE_LANDLOCK"):
                self.skipTest(result.stdout.strip())
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            setup = subprocess.run(["bin/solus", "setup", str(vault), "--state-folder", "Fresh"],
                                   capture_output=True, text=True, timeout=15)
            # Global flags precede the command.
            self.assertEqual(setup.returncode, 2)
            setup = subprocess.run(["bin/solus", "--state-folder", "Fresh", "setup", str(vault),
                                    "--root", "."], capture_output=True, text=True, timeout=15)
            self.assertEqual(setup.returncode, 0, setup.stderr)
            ask = subprocess.run(["bin/solus", "--vault", str(vault), "--state-folder", "Fresh",
                                  "ask", "source"], capture_output=True, text=True, timeout=15)
            self.assertEqual(ask.returncode, 0, ask.stderr)
            self.assertIn("source [1]", ask.stdout)
            self.assertIn("obsidian://open", ask.stdout)
            self.assertEqual((vault / "outside.md").read_text(), "source")
            self.assertFalse((vault / "new.md").exists())

    def test_packaged_cli_real_boundary(self):
        with tempfile.TemporaryDirectory() as directory:
            vault = Path(directory)
            original = vault / "Outside.md"
            original.write_text("# Rust\nRust uses borrow checking.\n")
            cmd = ["bin/solus", "--vault", directory]
            setup = subprocess.run([*cmd, "setup", "--interval", "2"], capture_output=True,
                                   text=True, timeout=20)
            if setup.returncode != 0 and not os.environ.get("SOLUS_REQUIRE_LANDLOCK") and (
                    "bubblewrap" in setup.stderr or "bwrap:" in setup.stderr):
                self.skipTest(setup.stderr.strip())
            self.assertEqual(setup.returncode, 0, setup.stderr)
            ask = subprocess.run([*cmd, "ask", "rust"], capture_output=True, text=True, timeout=15)
            self.assertEqual(ask.returncode, 0, ask.stderr)
            self.assertIn("Rust uses borrow checking. [1]", ask.stdout)
            self.assertIn("obsidian://open", ask.stdout)
            self.assertEqual(original.read_text(), "# Rust\nRust uses borrow checking.\n")
            self.assertEqual({p.name for p in vault.iterdir()}, {"Outside.md", "Solus"})

    def test_real_bubblewrap_path_cannot_be_written_outside_state(self):
        import shutil
        binary = shutil.which("bwrap")
        if not binary:
            self.skipTest("bubblewrap not installed")
        snippet = """
from pathlib import Path
import sys
from solus.workspace import Store
v = Path(sys.argv[1])
with Store(v) as s:
    if not s.mount_boundary():
        print("This host's bubblewrap mounts do not meet the Solus write boundary.")
        raise SystemExit(77)
    s.write_text("allowed", "generated")
    try:
        (v / "outside.md").write_text("forbidden")
    except OSError as error:
        assert error.errno in {1, 13, 30}, error
    else:
        raise AssertionError("outside write succeeded")
"""
        with tempfile.TemporaryDirectory() as directory:
            vault = Path(directory)
            (vault / "outside.md").write_text("source")
            with Store(vault, create=True) as s:
                env = dict(os.environ, SOLUS_MOUNT_BOUNDARY=str(s.root))
                args = [binary, "--ro-bind", "/", "/", "--bind", str(s.root), str(s.root),
                        "--", sys.executable, "-B", "-c", snippet, directory]
                result = subprocess.run(args, env=env, capture_output=True, text=True, timeout=15)
                if result.returncode == 77:
                    self.assertFalse((s.root / "allowed").exists())
                    self.assertEqual((vault / "outside.md").read_text(), "source")
                    self.skipTest(result.stdout.strip())
                if result.returncode != 0 and result.stderr.startswith("bwrap:"):
                    self.skipTest(result.stderr.strip())
                self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
                self.assertEqual(s.read_text("allowed"), "generated")
            self.assertEqual((vault / "outside.md").read_text(), "source")

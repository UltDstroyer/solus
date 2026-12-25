"""Exercise the actual Linux worker with synthetic data and temporary files."""
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from tools import evolve, isolation


ROOT = Path(__file__).resolve().parents[1]
SOURCE = ROOT / evolve.SOURCE


class WorkerTests(unittest.TestCase):
    def test_real_solver(self):
        result = evolve.inspect_candidate(SOURCE)
        self.assertEqual(result, dict(status="matched", isolated_cases=524, published=False))

    def test_files_network_and_process_creation_blocked(self):
        with tempfile.TemporaryDirectory() as folder:
            marker = Path(folder) / "fixture"
            marker.write_text("fixture")
            for program in (f"open({str(marker)!r}).read()",
                            f"open({str(marker)!r}, 'w')",
                            "import socket; socket.socket()",
                            "import os; os.fork()",
                            "import os; os.read(0, 1)"):
                with self.subTest(program=program), self.assertRaisesRegex(
                        isolation.Rejected, "prohibited system call"):
                    isolation.execute(program, [])
            self.assertEqual(marker.read_text(), "fixture")

    def test_no_inherited_environment_or_input(self):
        with patch.dict(os.environ, SOLUS_TEST_CANARY="private"):
            self.assertEqual(isolation.execute(
                "import os\nassert 'SOLUS_TEST_CANARY' not in os.environ\ncalculate = None", []), b"[]")

    def test_fail_closed_on_missing_library(self):
        with patch.dict(os.environ, SOLUS_SECCOMP_LIB="/nonexistent/libseccomp.so.2"):
            with self.assertRaisesRegex(isolation.Rejected, "unavailable"):
                isolation.execute("calculate = None", [])

    def test_resource_limits(self):
        with self.assertRaisesRegex(isolation.Rejected, "timeout"):
            isolation.execute("while True: pass", [], timeout=.35)
        with self.assertRaisesRegex(isolation.Rejected, "excess output"):
            isolation.execute("import os\nwhile True: os.write(1,b'x'*4096)", [])
        with self.assertRaises(isolation.Rejected):
            isolation.execute("a = bytearray(300 * 1024 * 1024)", [])
        with self.assertRaises(isolation.Rejected):
            isolation.execute(" " * 65537, [])

    def test_wrong_answers_and_unexpected_output(self):
        for program in ("from fractions import Fraction\ndef calculate(x): return Fraction(0)",
                        "import os\nos.write(1, b'junk')\nos._exit(0)"):
            with self.assertRaisesRegex(isolation.Rejected, "mismatch"):
                isolation.verify(program, lambda _: 3, ["1+2"])

    def test_cli_rejects_external_publication_and_invalid_source(self):
        with tempfile.TemporaryDirectory() as folder:
            source = Path(folder) / "fixture.py"
            source.write_bytes(bytes([255]))
            cmd = [sys.executable, "-B", str(ROOT / "tools/evolve.py"),
                   "--check-candidate", str(source)]
            for extra, status in (([], 1), (["--publish"], 2)):
                result = subprocess.run(cmd + extra, cwd=folder, capture_output=True, timeout=10)
                self.assertEqual(result.returncode, status)
                self.assertNotIn(b"Traceback", result.stderr)

    def test_rejects_nonregular_source_without_waiting_for_input(self):
        with tempfile.TemporaryDirectory() as folder:
            fifo = Path(folder) / "candidate"
            os.mkfifo(fifo)
            with self.assertRaisesRegex(isolation.Rejected, "regular file"):
                evolve.inspect_candidate(fifo)

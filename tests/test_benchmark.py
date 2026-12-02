"""Small, reproducible coverage comparison against an exact keyword baseline."""
from pathlib import Path
from tempfile import TemporaryDirectory
from time import perf_counter
import unittest

from solus.index import build_index, retrieve, read_passage


class RecallBenchmark(unittest.TestCase):
    def test_linked_passage_improves_keyword_coverage(self):
        with TemporaryDirectory() as directory:
            vault = Path(directory)
            (vault / "Elsewhere").mkdir()
            (vault / "Language.md").write_text(
                "# Rust\nRust ownership is tracked by the compiler. See [[Elsewhere/Parser Lab]].\n")
            (vault / "Elsewhere/Parser Lab.md").write_text(
                "# Parser lab\nUse a golden fixture for the error case.\n")
            (vault / "Noise.md").write_text("# Unrelated\nRust formed on an old bolt.\n")
            data = build_index(vault, ["."], "Solus")
            expected = {"Language.md", "Elsewhere/Parser Lab.md"}
            started = perf_counter()
            baseline = {data["passages"][pid]["file"] for pid in data["postings"]["rust"]}
            baseline_seconds = perf_counter() - started
            started = perf_counter()
            result = retrieve(data, "rust", mode="deep", max_hops=2)
            graph_seconds = perf_counter() - started
            files = {row["file"] for row in result["candidates"]}
            rows = [read_passage(vault, row) for row in result["candidates"] if row["file"] in expected]
            self.assertEqual(len(baseline & expected), 1)
            self.assertEqual(len(files & expected), 2)
            self.assertTrue(any("golden fixture" in row for row in rows))
            # Record timings outside accuracy assertions: this fixture is not a
            # speed benchmark for real vaults or model quality.
            self.assertGreaterEqual(baseline_seconds, 0)
            self.assertGreaterEqual(graph_seconds, 0)

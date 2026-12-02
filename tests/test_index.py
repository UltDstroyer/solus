import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from solus import index


class ObsidianIndexTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.base = Path(temp.name)
        self.vault = self.base / "Approved Vault"
        self.vault.mkdir()

    def note(self, path, text):
        target = self.vault / path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text, encoding="utf-8")
        return target

    def build(self, *args, **kwargs):
        output = index.build_index(self.vault, ["."] if not args else args[0], "Solus", **kwargs)
        return json.loads(json.dumps(output))

    def test_wikilink_paths_anchors_aliases_and_distractor(self):
        self.note("Rust/Ownership.md", "---\naliases: [Rustlang]\n---\n# Ownership\nRust moves values. See [[../CS 430/Parser Lab#AST|lab]].\n")
        self.note("CS 430/Parser Lab.md", "# Setup\nInstall the parser.\n\n## AST\nAn expression is a tree.\n")
        self.note("Other/Parser Lab.md", "# Other\nThe names are coincidentally identical.\n")
        self.note("Other/Cargo.md", "# Freight\nShipping uses freight carriers.\n")
        idx = self.build()
        result = index.retrieve(idx, "rustlang", max_hops=3)
        files = {p["file"] for p in result["candidates"]}
        self.assertIn("Rust/Ownership.md", files)
        self.assertNotIn("Other/Parser Lab.md", files)
        result = index.retrieve(idx, "rust", max_hops=1)
        items = [p for p in result["candidates"] if p["file"] == "CS 430/Parser Lab.md"]
        self.assertEqual(len(items), 1)
        self.assertEqual(items[0]["heading"], "AST")
        self.assertEqual(index.read_passage(self.vault, items[0]), "## AST\nAn expression is a tree.")
        self.assertTrue(any(e["type"] == "wikilink" for e in result["edges"]))
        self.assertFalse(any("An expression is a tree" in str(v) for v in idx["passages"].values()))

    def test_backlink_and_typed_references_are_bounded(self):
        self.note("Notes/A.md", "# Lunar\nA telescope can see Jupiter.\n")
        self.note("Tasks/B.md", "---\nsolus-builds-on: '[[Notes/A]]'\n---\n# Build\n[[Notes/A]] has the telescope design.\n")
        self.note("Tasks/C.md", "---\nsolus-updates: '[[Tasks/B#Build]]'\n---\n# Change\n[[Tasks/B]] was revised.\n")
        idx = self.build()
        found = index.retrieve(idx, "Lunar", max_hops=1)
        self.assertIn("Tasks/B.md", {p["file"] for p in found["candidates"]})
        self.assertNotIn("Tasks/C.md", {p["file"] for p in found["candidates"]})
        edges = [e for out in idx["graph"].values() for e in out]
        self.assertTrue(all(len(e["evidence"]) == 2
                            for e in edges if e["type"] in ("builds-on", "updates")))
        self.assertIn("updates", {e["type"] for e in edges})
        self.assertEqual(len(found["candidates"]), len({p["id"] for p in found["candidates"]}))

    def test_collection_enumerates_and_counts_are_distinct(self):
        self.note("College/CS 430/A.md", "# Tokenization\nA token is a part of a grammar.\n")
        self.note("College/CS 430/B.md", "# Type checking\nIt checks constraints.\n")
        self.note("College/CS 450/A.md", "# Networks\nNo grade recorded yet.\n")
        self.note("College/CS 430/Status.md", "---\nstatus: completed\n---\nCS 430 is done.\n")
        self.note("Other/Dream.md", "I might take CS 999 next year.\n")
        idx = self.build()
        result = index.retrieve(idx, "summarize my CS 430 notes", mode="collection")
        self.assertEqual(len(result["coverage"]["files"]), 3)
        self.assertEqual(result["coverage"]["files_selected"], 3)
        self.assertIn("College/CS 430/B.md", {p["file"] for p in result["candidates"]})
        count = index.retrieve(idx, "how many courses", mode="count")["count"]
        self.assertEqual((count["taken"], count["completed"]), (2, 1))
        self.assertEqual({row["course"] for row in count["courses"]}, {"cs430", "cs450"})

    def test_incremental_rebuild_and_stale_read(self):
        a = self.note("Roadmap.md", "# Phase\nOldtown [[Second]].\n")
        b = self.note("Second.md", "# Target\nOldborough\n")
        old = self.build()
        with patch("solus.index._parse", wraps=index._parse) as parse:
            self.build(previous=old)
            parse.assert_not_called()
        row = index.retrieve(old, "oldtown")["candidates"][0]
        a.write_text("# Phase\nNewtown\n")
        with self.assertRaises(ValueError):
            index.read_passage(self.vault, row)
        b.rename(self.vault / "Moved.md")
        newer = self.build(previous=old)
        self.assertFalse(index.retrieve(newer, "oldtown")["candidates"])
        self.assertIn("Moved.md", {p["file"] for p in index.retrieve(newer, "oldborough")["candidates"]})
        (self.vault / "Moved.md").unlink()
        newest = self.build(previous=newer)
        self.assertFalse(index.retrieve(newest, "oldborough")["candidates"])

    def test_scan_approval_no_symlinks_no_generated_state(self):
        outside = self.base / "Secret.md"
        outside.write_text("Unapproved private content.")
        a = self.note("Allowed/Topic.md", "Safe text.\n")
        other = self.note("Other/Unapproved.md", "Unapproved private content.\n")
        (self.vault / "Allowed" / "Symlink.md").symlink_to(outside)
        (self.vault / "Allowed" / "External").symlink_to(other.parent, target_is_directory=True)
        self.note("Solus/Trace.md", "Generated text.\n")
        self.note("Solus/memory-7.md", "# Memory\n\nMy telescope is red.\n\nSource metadata.\n")
        approved = index.build_index(self.vault, ["Allowed", "Solus", "Allowed/External"], "Solus",
                                     memories=[{"id": "7", "source": "Solus/memory-7.md", "start": 3,
                                                "end": 3, "text": "My telescope is red.",
                                                "scope": "hobby"}])
        self.assertEqual(set(approved["files"]), {"Allowed/Topic.md", "Solus/memory-7.md"})
        self.assertNotIn("metadata", approved["postings"])
        self.assertEqual(len(approved["errors"]), 2)
        ref = index.retrieve(approved, "safe")["candidates"][0]
        a.unlink()
        a.symlink_to(outside)
        with self.assertRaises(OSError):
            index.read_passage(self.vault, ref)
        with self.assertRaises(ValueError):
            index.read_passage(self.vault, dict(ref, file="../Secret.md"))

    def test_missing_collection_and_empty_query_do_not_guess(self):
        self.note("Project/X.md", "# Topic\nSmall detail.\n")
        idx = self.build()
        self.assertFalse(index.retrieve(idx, "unrelated")["candidates"])
        no_match = index.retrieve(idx, "summarize", mode="collection", collection="not-there")
        self.assertEqual(no_match["coverage"]["missing"], ["not-there"])

    def test_scope_preference_never_excludes_other_approved_roots(self):
        self.note("Work/Setup.md", "# Work\nCalibration needs a reference mark.\n")
        self.note("Hobby/Setup.md", "# Hobby\nCalibration needs a reference mark.\n")
        result = index.retrieve(self.build(), "calibration", scope="work")
        self.assertEqual([p["file"] for p in result["candidates"]][:2],
                         ["Work/Setup.md", "Hobby/Setup.md"])


    def test_subjectless_ctx_question_prefers_recent_memory_without_subject_keywords(self):
        self.note("Approved/JACART/Readout.md", "# Evaluations\nUse recorded runs.\n")
        self.note("Other/Random.md", "Status next: unrelated.\n")
        self.note("Solus/memory-1.md", "# Memory\n\nFinish plots.\n")
        self.note("Solus/memory-2.md", "# Memory\n\nReplay the dataset.\n")
        records = [
            {"id": str(i), "source": f"Solus/memory-{i}.md", "scope": "cart",
             "created_at": f"2026-01-0{i}T00:00:00Z", "start": 3, "end": 3}
            for i in (1, 2)
        ]
        idx = self.build(memories=records)
        found = index.retrieve(idx, "Where did I leave off?", scope="Approved/JACART", scope_hint="cart")
        self.assertEqual(found["candidates"][0]["memory"]["id"], "2")
        self.assertEqual(found["candidates"][1]["memory"]["id"], "1")
        self.assertIn("Approved/JACART/Readout.md", {p["file"] for p in found["candidates"]})
        self.assertNotIn("Other/Random.md", {p["file"] for p in found["candidates"]})


    def test_explicit_key_to_key_edge_and_code_links(self):
        self.note("Notes/Origin.md", "---\nsolus-related: key:rust/cargo\n---\n"
                  "# Anchor\nNicknamed stalactite.\n"
                  "`[[Decoy]]` is an example, not a link.\n"
                  "```md\n[[Decoy]]\n```\n")
        self.note("Rust/Cargo.md", "# Packages\nThe dependency manifest.\n")
        self.note("Other/Decoy.md", "# Red herring\nThis note should stay hidden.\n")
        graph = self.build()
        edges = [e for out in graph["graph"].values() for e in out]
        self.assertTrue(any(e["type"] == "related" and e["to"] == "rust/cargo" for e in edges))
        self.assertFalse(any(e["type"] == "wikilink" for e in edges))
        result = index.retrieve(graph, "origin", max_hops=1)
        self.assertIn("Rust/Cargo.md", {p["file"] for p in result["candidates"]})
        self.assertNotIn("Other/Decoy.md", {p["file"] for p in result["candidates"]})

    def test_approval_helper_rejects_state_paths_and_scope_substitutions(self):
        self.assertTrue(index.source_allowed("Notes/Nested/A.md", ["Notes"], "Solus"))
        self.assertFalse(index.source_allowed("NotesOther/A.md", ["Notes"], "Solus"))
        self.assertFalse(index.source_allowed("Solus/memory-1.md", ["."], "Solus"))
        self.assertFalse(index.source_allowed("Notes/../Outside.md", ["."], "Solus"))
        self.assertFalse(index.source_allowed("Notes/.hidden/A.md", ["."], "Solus"))


    def test_memory_refresh_does_not_rescan_existing_source_approval(self):
        self.note("Allowed/Originally.md", "# Old\nA topic.\n")
        self.note("Different/Other.md", "# Other\nSome text.\n")
        initial = self.build(["Allowed"])
        self.note("Solus/memory-9.md", "# Memory\n\nDecided to finish.\n")
        record = {"id": "9", "source": "Solus/memory-9.md", "start": 3, "end": 3}
        with patch("solus.index._collect", wraps=index._collect) as scan:
            updated = self.build(["Allowed"], previous=initial, memories=[record], scan_sources=False)
            scan.assert_not_called()
        self.assertEqual(set(updated["files"]), {"Allowed/Originally.md", "Solus/memory-9.md"})
        changed_scope = self.build(["Different"], previous=updated, scan_sources=False)
        self.assertEqual(set(changed_scope["files"]), {"Different/Other.md"})


if __name__ == "__main__":
    unittest.main()

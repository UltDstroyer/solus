# Solus rebuild

Solus is a local second brain. It should help me recall and organize what I already know, and reason across it when I ask a harder question. I’m willing to wait longer for a better answer, but looking up a known keyword shouldn’t require a model or a fresh vault scan.

**Status:** Rebuild design only. This repository does not yet contain the application. The milestones and storage details below are proposals, not shipped behavior.

## Decisions so far

- **Keep the original notes intact.** Obsidian notes are the source material. Solus can write its own memories and links in an approved, separate folder in Obsidian. No silent edits to the original vault notes.
- **Remember important things automatically.** Don’t require approval for each memory. Save decisions, standing preferences, corrections, and facts that will matter later. Keep one-off requests, current activity, and unsettled ideas temporary unless they become useful on their own.
- **Build recall offline.** Scan approved vault roots recursively on a schedule. Keep a persistent lookup map so a key can jump directly to data and to other keys. Read the original passages only after choosing what to inspect.
- **Use CTX.** CTX owns workspace switching, KDE desktops, tmux sessions, and its own coding approvals. Solus uses the active workspace as a cue for recall, not as proof, a requirement, or permission.

## What a memory is

A memory is one useful fact, preference, decision, or event with a source. One note can contain multiple memories and multiple notes can support one memory.

A memory records the claim, source references, and a date or scope when those affect its meaning. It distinguishes a direct statement from an inference. For example, course folders and lecture notes count as evidence that a course was taken; they are not the same as explicit evidence that it was completed. If Solus infers something for an answer, it does not silently record it as something I said.

A correction can supersede a prior memory while preserving what changed. A memory whose only evidence has changed or disappeared needs revalidation before reuse. Solus should let me inspect, correct, and forget what it saved; forgetting must not rewrite the original note or cause the same saved memory to reappear on the next scan.

## Recall: the key map

Use a local, persistent inverted index with two kinds of reference: **key → passage** and **key → key**. Paths and note text are not copied into every entry.

```text
key                 matching passages       related keys
rust                [17]                    [rust/ownership, rust/cargo]
rust/ownership      [42]                    [rust/borrowing]
rust/borrowing      [58]                    [cs430/parser-lab]
cs430/parser-lab    [91]                    []

passage 91 → note ID + heading/range + source revision
```

- A normalized key has a posting list of passage IDs. Use headings or meaningful passages rather than whole files. Namespace ambiguous concepts, such as `rust/ownership`.
- An **alias** resolves directly to a canonical key. A **related key** is an edge to consider, not a synonym. A key can have only links, only passages, or both. Keep the evidence or reason for a durable edge.
- The passage table resolves IDs back to notes and locations. Track enough source identity and revision information to handle edits, renames, and deletes without returning stale text. The on-disk format is open; the lookup and update behavior matters more than the database choice.

### Offline indexing and links

1. On each scheduled pass, walk the approved roots recursively and inventory the notes. Use metadata and content fingerprints to avoid reparsing unchanged files. Separate read-only source indexing from writes to the Solus folder.
2. For changed notes, update headings, passage references, key postings, Obsidian links and backlinks. Keep reverse references from each file to the postings and edges it contributed so edits and deletes can remove old entries and recheck the affected links. Publish an internally consistent index; recall should not see a half-written scan. Report stale or partial coverage rather than treating it as complete.
3. Prefer links already written in Obsidian, unambiguous identifiers within the right project or course, and known aliases. Shared wording or local similarity can suggest a candidate but cannot establish a durable link on its own.
4. For a semantic memory link, check the source passages on both sides and record what they support: **same thing**, **builds on** (including implements), or **updates**. An update must revise the same decision or fact; a newer date alone is not enough. If the connection is plausible but unsupported, use it only as a temporary search lead. Store generated links separately from the original notes.

### Query paths

| Request | Path |
| --- | --- |
| Find a note or fact | Resolve the key and aliases, rank the postings, then expand relevant links under a small budget. |
| Cover a collection | Enumerate its files or notes directly rather than guessing completeness from top search results. Report what was covered and what was missing. |
| Reason across notes | Seed from the key map and links, then deepen the search when there are gaps. |

A lookup for `rust` should not walk the vault. Walk the references first, deduplicate keys and passages, cap the number of hops and candidates, then read the selected source passages. Start with one hop by default; deeper requests can spend a larger budget. Follow useful Obsidian links and backlinks across folders even if the destination never mentions the original key. Cite the source passages, not the index entries. Use code for exact operations like counts or inventory, and report insufficient evidence instead of inventing an answer.

For deep recall, the proposed fallback is recursive folder navigation. A small local model can prune branches using folder and file summaries. The keyword index and backlinks can recover promising branches the navigator skipped. A stronger local model reads the selected notes. Merge findings bottom-up while retaining original passages, coverage and disagreements. Summaries are routing aids, not the source of truth.

## CTX boundary

Use the active context from [CTX’s extension interface](https://github.com/UltDstroyer/ctx-switcher/blob/main/docs/EXTENSIONS.md) for `ctx solus` when available. Standalone Solus can ask CTX for the active slug through `ctx current`. Map a slug only to explicitly configured sources and prefer those in retrieval; allow an explicit override and work normally with no CTX session. Show which context influenced the answer.

Keep terminal output, window contents, and desktop snapshots out of default recall. Solus does not replicate workspace switching or gain access merely because a context is active. Coding requests may go through `ctx agent` under its existing approval rules. Voice, coding execution, self-modification, and custom model training are outside the initial recall milestone.

## First milestone

Build a small, offline loop: tell Solus a project decision, see it saved with a source in its own folder, index it, switch back to that project with CTX, and ask where I left off. Get useful deterministic retrieval working before adding a model to navigation.

Use a synthetic Obsidian vault so the same tests can run against the old and new implementations without private notes:

- Find a passage from a direct key and another from a related key or Obsidian backlink in an unrelated folder. Ignore a similarly worded distractor and terminate on a link cycle.
- Summarize every note in a course folder with citations beside the claims. Count courses supported by folders separately from explicit completion records.
- Reindex a renamed, edited, or deleted note. Confirm obsolete references disappear and valid links survive or are rebuilt.
- Test an unanswerable question and a partially indexed folder. Both should report the right gap.
- Confirm corrections win, forgotten memories stay forgotten, and the scan and query leave original notes untouched.

Compare source coverage, claim support, and lookup time against a simpler keyword-only baseline. Measure candidate selection separately from model-reading time. Add more expensive reasoning only where it improves results.

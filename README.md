# Solus rebuild

Solus is a local second brain. It should help me recall and organize what I already know, and reason across it when I ask a harder question. I’m willing to wait longer for a better answer, but looking up a known keyword shouldn’t require a model or a fresh vault scan.

**Status:** Clean-slate implementation on the rebuild branch. The architecture below describes its design and acceptance goals.

## Start here

Requirements: Python 3.11+ on Linux, with Landlock ABI 3 or newer enabled, or bubblewrap with unprivileged user namespaces. No Python packages or model downloads are required for offline extractive reports. From the checkout:

```sh
./bin/solus setup "/path/to/Obsidian/Vault"
./bin/solus --vault "/path/to/Obsidian/Vault" chat
```

Setup indexes that vault’s Markdown and creates a private `Solus/` folder. To limit indexing, pass `--root Coursework` (repeat `--root` for more folders). To avoid an existing folder, put `--state-folder SolusNew` before the command. Existing state without a matching configuration is not adopted. Once set up, omit `--vault` when working from that vault or a subfolder. With Nix, use `nix run . -- setup /path/to/vault` or add this repository’s default package to your profile; the package exposes `solus` and `ctx-ext-solus`. Show a command’s options with `--help`. Using Nix to fetch/build the package may need network access; Solus does not need it for recall.

```sh
solus ask "What did I write about Rust?"
solus ask --mode cover --collection "Coursework/CS 430" "Summarize this course"
solus ask --mode deep "How do ownership rules affect the parser?"
solus ask --mode count "How many courses did I take?"
solus bind jacart Projects/JACART
solus watch
```

Use the launcher `./bin/solus` in place of `solus` if it is not installed. Interactive chat starts periodic rescans while it runs; `watch` does the same in a dedicated foreground terminal (default 60 seconds, configurable via setup). `scan` refreshes immediately. Nothing installs a daemon or writes service configuration. Reload chat/watch after changing configuration.

Without a model, Solus reports excerpts from matching passages with a code-built evidence link. It does not invent suggestions. To enable prose summaries and suggestions, run setup again with `--model qwen3:8b` (substitute a model already installed on your trusted local Ollama server). Run Ollama with cloud features disabled, e.g. set `OLLAMA_NO_CLOUD=1` on the server. Solus sends evidence only to the explicitly configured loopback server and never pulls models. Use `--model none` to return to the network-free mode.

Rules automatically retain clear first-person statements, e.g. “We decided to evaluate recorded runs” or “I prefer concise reports.” Use `solus memory list`, `solus memory remember TEXT`, `solus memory correct ID TEXT`, or `solus memory forget ID` to manage them. A compact evidence link opens the local Obsidian trace. In a terminal that can’t open links, use `solus evidence ID` or open the corresponding `evidence-ID.md` file in Obsidian. Saved traces record locations, not excerpts.

The index recognizes Obsidian wikilinks/backlinks, standard internal Markdown links, frontmatter aliases, and explicit frontmatter relationships such as `solus-builds-on: "[[Other Note]]"` or `solus-related: "key:rust/borrowing"`. It does not guess unsupported typed relationships. Source revisions are rechecked when passages are read. Code validates model citation IDs, but this does not independently verify that the model interpreted each passage correctly.

`ctx solus` works when the wrapper is on PATH. Standalone Solus reads the current workspace hint without invoking a command that can mutate CTX state. The hint only ranks configured sources and can be overridden with `--context`. The filesystem boundary uses Landlock or a verified read-only bubblewrap mount. The bubblewrap fallback is rejected if the host retains any writable mount outside the state folder. Solus fails closed if neither route enforces the boundary.

```sh
python3 -B -m unittest discover -s tests -v
```

## Launch from any directory

Install the command once with `nix profile install .` from this checkout (or install
the default flake package through your NixOS configuration). Set the following
in your shell startup configuration; replace the example with your actual vault path.

```sh
export SOLUS_VAULT="$HOME/path/to/Obsidian/Vault"
# Optional: use a fresh state folder instead of the default Solus.
export SOLUS_STATE_FOLDER="SolusNew"
```

After opening a new shell, run setup once if that vault/state has not already
been configured. Choose approved source roots explicitly if necessary.

```sh
solus setup --root Coursework --model qwen3:8b
solus
```

The bare command opens interactive chat. The same defaults apply to subcommands
and the CTX wrapper. Explicit `--vault`, a positional setup path, and
`--state-folder` override their corresponding environment variables. Without
`SOLUS_VAULT`, the existing current-directory vault detection is unchanged.
Solus itself does not write a global configuration file or modify shell startup
files; all persistent application state remains in the selected vault folder.

For a clean regression test environment, unset these defaults for the test run:

```sh
env -u SOLUS_VAULT -u SOLUS_STATE_FOLDER python3 -B -m unittest discover -s tests -v
```

## Recall routing and course inventories

Ordinary greetings and thanks do not search the vault or call Ollama. Automatic
recall routing uses deterministic rules first; the optional local model may
classify an ambiguous question into find, deep, or university course inventory
mode. The classifier receives only the question, never vault passages or paths,
and falls back to ordinary recall on failure. Explicit modes still override it.
This adds a bounded model call for questions not handled by the rules.

```sh
solus ask "What classes have I taken?"
solus ask "List my courses"
solus ask "How many courses?"
```

These questions use the course catalog instead of a generated answer. Course
identifiers and semester labels come from verified source paths; explicit
completion comes from indexed completion statements or metadata. Each course
and observed term gets representative evidence, rather than dozens of duplicate
lecture excerpts. The inventory is global across approved roots, not limited
by CTX ranking, and is not a substitute for a transcript. Planned courses
mentioned only in a planning note do not count as course-folder evidence.
Missing or stale source evidence is reported rather than silently trusted.

JSON reports include the selected routing mode and its origin. Generated
claims are marked as verbatim wording or interpretation; a matching citation
does not establish semantic correctness. Local model failures fall back to
excerpts with a fixed diagnostic category, without displaying raw exceptions.

## Hybrid reasoning: deterministic fast paths

Solus first uses exact code where a problem has a known, bounded algorithm.
The configured local model remains available for ambiguous or qualitative
questions, not for executing arithmetic or choosing sources. You retain control
over the routing mode and can explicitly bypass model inference:

```sh
solus ask "0.1 + 0.2"
solus ask --mode calc "(2 + 3) * 4"
solus ask --mode lookup "Rust ownership"
```

In terminal and desktop chat, use `/calc EXPRESSION` and `/lookup QUERY`.
Complete arithmetic expressions also take the automatic calculation path;
requests for personal facts or prose (such as "calculate my GPA") are not
converted into guessed formulas. Explicit recall modes override auto-routing.
Calculation uses exact rational arithmetic, decimal literals, parentheses, and
the operators `+`, `-`, `*`, `/`, `//`, `%`, `**`; exponents must be bounded
integers. Fractions are returned exactly, so `0.1 + 0.2` yields `3/10`.
The evaluator has fixed input, tree, exponent, and result-size limits. It does
not execute code, import modules, read the vault, call models, or save memories.
Invalid explicit calculations report an error rather than being sent to Ollama.

Lookup uses the existing index, scope rules, source revision verification and
code-built evidence trace, but returns extractive results without constructing
or contacting the local model. It does not capture the query as a memory. It
can still record an evidence trace inside the designated Solus state folder.
Like other recall commands, lookup may report missing or stale evidence.

JSON reports identify the selected fast path under `routing`, with zero model
calls under `limits`; calculation also exposes exact numerator/denominator
strings and evaluator/report timing (`compute_ms`). This timing excludes CLI
startup, vault setup and UI rendering. Existing model-driven routes and the
read-only/advisory boundary remain unchanged. This is the first step of a
hybrid policy, not a learned confidence model or autonomous agent system.

## Hybrid educational answers

Automatic recall can add a separately labelled general-knowledge explanation
or original code example when the user asks for an explanation or illustration.
For example, ask about lexers in CS 430 and then ask "show example code".
The follow-up uses the earlier user question to locate the relevant course
notes. The local model sees a bounded set of verified passages, not other
courses or filesystem paths. Generated examples have no source citations and
are displayed separately from the note-backed claims; they are never executed.
Questions about the user's recorded work, exact excerpts, and explicitly
selected retrieval modes remain evidence-only. Model-generated examples may
contain mistakes and should be reviewed before use. An unavailable or invalid
supplement leaves the original grounded answer intact.

## Natural conversation

In terminal chat and the desktop application, ordinary discussion and
brainstorming can use the local model without searching the vault. Explicit
course, note, personal-record and saved-decision questions retain the grounded
recall path. An intent classifier handles ambiguous conversational requests;
common acknowledgments remain deterministic.

To explicitly talk without vault retrieval, enter:

```text
/chat Let's brainstorm a story about a lighthouse.
```

Each chat keeps up to 12 recent conversational/general-knowledge messages
with a total of 12,000 characters. These messages are kept separate from
retrieved note passages and are not promoted into persistent factual memories.
Desktop chat context survives reopening and is isolated per conversation.
Older conversations are not automatically reconstructed from their full
transcripts. No tools or system actions are available to the conversational
model. Ambiguous intent may still be misclassified.

## Solus desktop

The Nix package also installs a native graphical client. After setup, launch
it from a graphical terminal using either command:

```sh
solus gui
solus-gui
```

Both use the same configured vault, state folder, model and indexing engine
as the terminal. The desktop has a dark conversation view, New chat button,
persistent conversation sidebar, rename and delete controls, a multiline
composer and expandable source details. Enter sends a message; Shift+Enter
inserts a newline. Ctrl+N opens a new chat. One response can be generated
at a time; switching chats does not move an in-flight answer to the newly
selected chat.

Conversation titles and transcripts are stored atomically in `chats.json`
inside the existing private Solus state folder. Course-specific follow-up
context is saved per conversation; pending confirmations are not restored
after a restart. Recent conversational and general-knowledge turns can be supplied to the model; retrieved note reports remain separate.
Deleting a chat removes that conversation's saved transcript, not independently
saved memories or evidence traces. Backups of the vault may retain old copies.
The GUI can disable automatic memory capture with `solus gui --no-learn`;
conversation history is still saved. The existing filesystem boundary applies
to the GUI and its worker threads. No local HTTP server, external GUI
service, or model-driven operating-system commands are introduced.

The Nix package includes Tkinter. For source-only development without the
packaged launcher, use a Python environment that includes Tkinter.

## Chat presentation and local controls

Bare `solus` starts the terminal chat with separate You and Solus turns,
semester-grouped course inventories, citations, suggestions and a compact
limitations section. Type `/details` to show the previous answer with its full
source locations and diagnostics, `/scan` to refresh the index, `/ctx` to
show the workspace hint, and `/help` to see available chat commands. JSON
output remains unchanged. This is a terminal interface, not a browser UI;
answers are validated before display rather than streamed token by token.

Separate user-operated controls are available from a normal shell:

```sh
solus control list
solus control current
solus control switch <existing-slug>
solus control status
solus control restart
```

Switch and restart require interactive confirmation. Restart targets only
the CTX user service `context-switcher.service`; no sudo, arbitrary commands,
or arbitrary service names are supported. These commands run as distinct,
explicit shell invocations outside the advisory chat process, not as model
tools. They can perform the ordinary local CTX lifecycle actions (including
existing user-configured hooks), so review the confirmation. The advisory
process retains its existing filesystem boundary and never executes the
model's suggestions. Control output is not passed to the model or retained
as memory. Automatic recovery of external services is not implemented.

## Clean-slate rebuild

Build the new Solus from scratch. Do not reuse v1 code, modules, schemas, indexes, stored memories, configuration, or compatibility layers. Do not require the old checkout or a migration step. Start with a fresh writable Solus folder and build the new index directly from explicitly approved Obsidian source notes. Existing notes remain independent inputs, and the old checkout and its data are left untouched. CTX is a separate project that the new Solus can integrate with.

## Decisions so far

- **Keep all persistent Solus data in Obsidian.** Solus can write only inside one explicitly designated folder of its own. Every other vault location is read-only to Solus.
- **Remember important things automatically.** Don’t require approval for each memory. Save decisions, standing preferences, corrections, and facts that will matter later. Start with explicit, code-detectable signals for deciding what to retain; a generated summary is never the source of a new fact. Keep one-off requests, current activity, and unsettled ideas temporary unless they become useful on their own.
- **Build recall offline.** Scan approved vault roots recursively on a schedule. Keep a persistent lookup map so a key can jump directly to data and to other keys. Read the original passages only after choosing what to inspect.
- **Code gathers the evidence and builds the links.** The local model has two jobs: decide how much evidence it needs and write the advisory response (summary and optional suggestions). It never picks the sources or generates the source links.
- **Only report and suggest.** Solus reports grounded summaries and can suggest new ideas or solutions. It cannot carry them out.
- **Use CTX.** CTX owns workspace switching, KDE desktops, tmux sessions, and its own coding approvals. Solus uses the active workspace as a cue for recall, not as proof, a requirement, or permission.

## Storage and permissions

Choose one folder inside an approved Obsidian vault as the only writable location for Solus. The folder holds its saved memories, generated links, rebuildable index, configuration, and any evidence traces or logs it keeps. No second database, persistent cache, or log directory outside Obsidian. In-flight work can stay in memory.

Source notes and attachments outside this folder remain read-only. Solus cannot create, edit, move, or delete them, including to fix broken links. Enforce the boundary at the filesystem level, not just in the model prompt. Writes, including temporary files used for atomic updates, stay inside the approved folder; traversal and symlinks cannot redirect a write outside it.

The indexer reads approved sources and Solus’s saved memories. Exclude its own indexes, traces, and logs from source ingestion so they do not feed back into recall as independent evidence.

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
4. Code builds edges from explicit links, structured note references, and rules tied to identifiers and evidence. Store a typed relationship (**same thing**, **builds on**, **updates**) only when supported by an explicit relationship or a deterministic rule, with references to both sides. An update requires a revision to the same decision or fact, not just a newer date. If code cannot establish the relationship, leave the edge untyped or use it only as a search lead. Store generated links separately from the original notes.

### Query paths

| Request | Path |
| --- | --- |
| Find a note or fact | Resolve the key and aliases, rank the postings, then expand relevant links under a small budget. |
| Cover a collection | Enumerate its files or notes directly rather than guessing completeness from top search results. Report what was covered and what was missing. |
| Reason across notes | Seed from the key map and links, then deepen the search when there are gaps. |

A lookup for `rust` should not walk the vault. Walk the references first, deduplicate keys and passages, cap the number of hops and candidates, then read the selected source passages. Start with one hop by default; deeper requests can spend a larger budget. Follow useful Obsidian links and backlinks across folders even if the destination never mentions the original key. Cite the source passages, not the index entries. Use code for exact operations like counts or inventory, and report insufficient evidence instead of inventing an answer.

### Code-driven retrieval and the information branch

1. **Code builds the first evidence batch.** Normalize the query, resolve keys and aliases, apply any CTX preference, and traverse the index. Code ranks candidates, reads the original passages, and records how it reached them. Deeper search widens the same traversal or uses the folder inventory. No model navigates the graph or chooses the next file.
2. **The model decides only how much it needs.** Given the question, gathered evidence, and coverage, it either asks for a bounded amount of additional evidence or returns an advisory response. For example: `MORE(6)` or `REPORT(summary, suggestions)`. It does not supply queries, keys, paths, rankings, or links. Code validates the request, clamps the batch size, and selects the next unseen passages under fixed limits for time, expansion rounds, and sources.
3. **Stop when done or out of evidence.** On a report, exhausted index, or reached limit, code stops traversal. The model summarizes only the supplied passages, labels any suggestions separately, and reports gaps. Exact counts and simple lookups can return directly from code without a model.
4. **Code attaches a small information-branch link.** Show the answer followed by a compact link, such as `[Evidence ↗]`. It opens the local retrieval trace: starting keys, followed edges, final passages with links to their Obsidian locations, and any coverage gaps. Code generates it from the actual trace and validated source references; the model cannot invent or edit it. Exact URI and UI format are open.

## What Solus can do

The user-facing result is a **summary** of the retrieved evidence, an optional set of **suggested ideas or solutions**, and a small, code-built evidence link. A suggestion can go beyond what is written in the notes, but it must be identifiable as a proposal, not reported as a fact, a saved decision, or completed work. Do not promote a model-generated suggestion into memory as if the user said or chose it.

The advisory chat process does not execute suggestions, run commands on the user’s behalf, control apps, send messages, change external systems, or delegate those actions. The separate, explicitly user-invoked control command is limited to the CTX operations documented above. The user decides what to do. Scheduled indexing and automatic memory management are internal maintenance and stay within the one writable Obsidian folder.

## CTX boundary

Use the active context from [CTX’s extension interface](https://github.com/UltDstroyer/ctx-switcher/blob/main/docs/EXTENSIONS.md) for `ctx solus` when available. Standalone Solus can read the active slug from CTX’s local current-context marker without running the CTX CLI. Map a slug only to explicitly configured sources and prefer those in retrieval; allow an explicit override and work normally with no CTX session. Show which context influenced the answer.

Keep terminal output, window contents, and desktop snapshots out of default recall. Solus reads the active CTX slug; it does not switch workspaces, gain access to data based on the slug alone, or delegate writes outside its folder. CTX’s coding and desktop controls are separate. Solus does not execute coding or desktop actions. Voice and custom model training are outside the initial recall milestone.

## First milestone

Build a small, offline loop: tell Solus a project decision, see it saved with a source in its own folder, index it, switch back to that project with CTX, and ask where I left off. Get deterministic retrieval and the evidence link working first. Then add the two model outcomes: request more evidence or report a summary with optional suggestions.

Use a synthetic Obsidian vault to test the new implementation without private notes or any dependency on v1:

- Find a passage from a direct key and another from a related key or Obsidian backlink in an unrelated folder. Ignore a similarly worded distractor and terminate on a link cycle.
- Summarize every note in a course folder with citations beside the claims. Count courses supported by folders separately from explicit completion records.
- Reindex a renamed, edited, or deleted note. Confirm obsolete references disappear and valid links survive or are rebuilt.
- Test an unanswerable question and a partially indexed folder. Both should report the right gap.
- Stub the model to request more evidence, then summarize. Confirm code alone chooses the next passages, enforces the budget, and attaches an information-branch link that opens the actual trace. Also test a model that keeps asking for more after the budget is exhausted.
- Confirm suggestions are marked as proposals, cannot invoke actions, and do not become facts or decisions in memory on their own.
- Confirm corrections win and forgotten memories stay forgotten. Verify that the scan and query leave source files byte-for-byte unchanged, refuse writes through path traversal or symlinks, and create no persistent Solus files outside its designated folder.

Compare source coverage, claim support, and lookup time against a new, simple keyword-only baseline. Measure candidate selection separately from model-reading time. Measure whether extra evidence batches improve summaries enough to justify their time.

## Local optimization supervisor

Run from the root of a trusted Git checkout with Python 3.11+, Git and
a configured Git author. The supervisor reads committed HEAD. It ignores
uncommitted application changes. Run it with the checked-in tool.

```sh
python3 -B tools/evolve.py
python3 -B tools/evolve.py --publish
git show refs/solus/validated
git diff HEAD refs/solus/validated
python3 -B tools/evolve.py --archive
```

The default runs one comparison and prints JSON. Each invocation generates
integer and decimal arithmetic dispatch code from fixed templates in temporary
directories. It checks exact results, invalid inputs and fallback behavior,
then compares nine alternating timing runs on 256 synthetic expressions.
A candidate must win at least seven runs and reduce median batch time by
at least 10% on each of two seeds. The baseline and selected implementation
must pass the regression suite with identical run and skip counts. Inspect
the skip counts. Set SOLUS_REQUIRE_LANDLOCK=1 to require the Linux Landlock
checks as in CI. Timings exclude startup, retrieval and model inference.

With --publish a qualified result becomes a local Git commit with its report
in the message. The supervisor updates refs/solus/validated using the expected
old revision and rechecks the committed code in a fresh directory. A caught
health-check failure restores the old selection unless another writer has
already moved it. A hard process kill can interrupt that check. Later runs
compare with the selected implementation. Use --archive to save the selection
under refs/solus/history and clear it before changing the base. Neither
command modifies your working tree, branch or installed Solus generation.

## Checking generated Python in a Linux worker

Use a trusted supervisor checkout with Linux and libseccomp 2. On NixOS,
run `nix develop` from the checkout for the development environment.
The normal Solus application does not require this worker.

Keep external candidates outside the checkout. From the trusted root,
test the worker against the existing solver, then supply a separate candidate.

```sh
python3 -B tools/evolve.py --check-candidate solus/reasoning.py
python3 -B tools/evolve.py --check-candidate /path/to/candidate.py
```

Each candidate defines `calculate(expression)` and returns an exact
`fractions.Fraction` or raises the same ValueError as the reference.
The supervisor compares raw output with independently generated expected
bytes for 524 synthetic inputs. Exit status 0 indicates a match on these
cases only. The CLI rejects combining this mode with publication or archiving.
Keep the supervisor, its imports, Python installation, library path and
reference solver trusted. Do not launch the private worker directly.

Each check starts a new isolated-mode Python process with a temporary working
directory and a minimal environment. After preloading standard modules and
closing input, the worker installs a default-deny seccomp filter before
compiling candidate source. New imports that require file access will fail.
Missing isolation support rejects the check. The worker receives no personal
notes. Limits include 64 KiB source, 192 MiB address space, 2 CPU seconds,
5 seconds wall time and 128 KiB output. The parent discards diagnostics and
rejects unexpected output. This is process isolation on a shared Linux kernel.
Use a separate disposable VM for hostile workloads.

The built-in tournament also requires worker checks before timing each new
template. Only trusted templates continue to in-process benchmarking and
regression tests. External Python has no promotion path. The standalone command installs no service
and makes no deployment or Nix generation changes.

## Local neural generation experiments

On the development branch, start a trusted local Ollama server with cloud
features disabled and a model you already have installed. From the root
of the trusted checkout, enter the development shell on NixOS and run one
experiment. Substitute your installed model name as needed.

```sh
nix develop
python3 -B tools/evolve.py --generate qwen3:8b --attempts 2
git for-each-ref --format='%(refname)' refs/solus/experiments/
```

The command checks the Linux worker first. It then uses the existing Ollama
adapter on 127.0.0.1 (default port 11434, configurable with --port).
The request contains a fixed arithmetic task, a strategy and a prior status
label. No vault, user questions, or previous candidate source is sent.
Each model request has a 90-second deadline. The default is two attempts,
with one to three selectable. The run stops at the first qualifying result.

Only disposable workers compile proposed Python. Solus supplies an exact
arithmetic fallback for expressions the generated function declines.
Each proposal must match 524 standard cases and 268 additional cases.
Two independent workloads compare nine paired batches of 2,048 expressions
each, including worker startup and communication. Every timed output must
match. Each workload requires seven wins and a 10% median improvement over
the original checkout solver. This tests synthetic batch performance only.

A qualifying source and its measurements are saved together as a JSON blob
under the local Git ref printed in the report. To inspect it, use
`git cat-file blob REF` with that ref. Treat saved source as untrusted.
No checkout, deployment, automatic activation or model pull occurs. The
--generate and --publish options are mutually exclusive. An ordinary run
with no qualifying improvement reports that outcome. A missing model server,
failed preflight or malformed final model response produces a nonzero exit.

## Continuous experiments on NixOS

The flake exports a NixOS module for a desktop that already has a local
Ollama server and model. Include it once in the system configuration
(where the flake input is named solus) and activate that system generation.

```nix
{
  imports = [ inputs.solus.nixosModules.solus-evolution ];
  services.solus-evolution.enable = true;
}
```

The service starts at boot without a desktop login. The defaults are
qwen3:8b and loopback port 11434. Override services.solus-evolution.model
or .port if needed. The service does not install models or start Ollama.
A separate dynamic user owns the experiment Git repository, lock and atomic
checkpoint in /var/lib/solus-evolution. It has no need for an Obsidian vault.
The system journal records round outcomes. Disabling the service stops new
experiments and leaves the saved results intact.

One round runs at a time. The next check follows a successful round by one
second. A high one-minute system load defers new work, checked each second.
This check does not measure GPU usage or cancel an in-flight request. Repeated
misses back off to five minutes. An offline model waits at least 30 seconds.
CPU weight and memory controls apply to the supervisor and its workers.
Ollama runs independently and can still use substantial GPU resources.

The service varies the strategy, optimization hint and round number, skips
recently tested proposals and compares each challenger against the saved
winner on fresh batches. Correctness still uses the packaged reference.
A change to the reference source starts a fresh comparison history. The
service retains old experiment refs. Its scope is arithmetic research only.
It never imports generated code into the app or updates an installed package.

## Dual-monitor Rust experiment

In the Solus desktop sidebar, choose **Reference panel** and move the new
window to your second display. The three sample buttons work without an
editor extension. They pin a topic using real indexed notes. Choose **Resume**
to follow VS Code again. **Pin** keeps the current topic in view until resumed.

For live updates, include the flake package `solus-reference` in the VS Code
extension list alongside your existing extensions. The extension source is
in `integrations/vscode`. The extension and Solus must share a local Linux
desktop session and XDG_RUNTIME_DIR. The extension activates for Rust in
trusted workspaces. The editor and reference panel are separate windows.
Placement is manual. Updates do not raise the panel or request focus.

With a local Rust file focused, place the cursor on a tree declaration,
a line containing & or a diagnostic marked E0382 or E0502. The bridge writes
one of six fixed tokens (rust, trees, borrowing, E0382, E0502, idle) to a
private runtime file named solus-reference. It never writes source lines,
filenames or diagnostic messages. The panel clears after ten seconds without
a fresh signal unless pinned. Other languages in the active editor send idle.

The panel shows up to three matching excerpts from approved indexed notes
and a selectable Rust documentation URL. It does not fetch web pages,
capture screenshots, move other windows, save new memories or call a model.
Line matching is heuristic. A compiler error must be exposed as an editor
diagnostic with a supported code. Test the editor classifier with
`node integrations/vscode/test.js` and the panel logic with the Python suite.

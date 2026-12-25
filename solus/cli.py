"""Command-line entry point for the clean-slate Solus."""
from __future__ import annotations

import argparse
import datetime as dt
import json
import os
from pathlib import Path, PurePosixPath
import re
import secrets
import sys
import threading
import time
from urllib.parse import quote

from . import __version__, advice, index, memory, reasoning
from .workspace import BoundaryError, STATE_NAME, Store

_CONFIG = "config.json"
_INDEX = "recall-index.json"
_SCOPE = re.compile(r"[a-z0-9][a-z0-9-]{0,95}\Z")
_TRACE = re.compile(r"[a-f0-9]{20}\Z")
_CONTROL = re.compile(r"[\x00-\x08\x0b-\x1f\x7f-\x9f]")


def safe_value(value: str) -> str:
    return _CONTROL.sub("", value)


def scope_name(value: str | None) -> str | None:
    if value is None or value == "":
        return None
    if len(value) > 96 or not _SCOPE.fullmatch(value):
        raise ValueError("Context names use letters, digits and dashes")
    return value


def workspace_hint(env=None):
    """Read CTX's workspace hint without running its state-locking CLI."""
    env = os.environ if env is None else env
    if env.get("CTX_EXTENSION_API_VERSION") == "1":
        try:
            return scope_name(env.get("CTX_CONTEXT"))
        except ValueError:
            return None
    xdg = env.get("XDG_CONFIG_HOME") or str(Path(env.get("HOME", "~")).expanduser() / ".config")
    try:
        fd = os.open(Path(xdg) / "ctx/state/current", os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW)
        with os.fdopen(fd, "rb") as source:
            data = source.read(128).decode("ascii")
        return scope_name(data.strip())
    except (OSError, ValueError):
        return None


def relative_folder(vault, value, state):
    path = PurePosixPath(value)
    if path.is_absolute() or ".." in path.parts or "\\" in value or (path.parts and path.parts[0] == state):
        raise ValueError("Choose a source folder relative to the vault, outside Solus state")
    folder = vault
    for part in path.parts:
        folder = folder / part
        if folder.is_symlink():
            raise ValueError("Source roots cannot contain symlinks")
    if not folder.is_dir():
        raise ValueError(f"Source folder does not exist: {value}")
    return path.as_posix()


def vault_path(value, state):
    # Explicit paths take precedence over the user-configured default.
    value = value or os.environ.get("SOLUS_VAULT")
    if value:
        return Path(value).expanduser().resolve(strict=True)
    here = Path.cwd()
    for path in (here, *here.parents):
        if (path / state / _CONFIG).is_file():
            return path
    raise ValueError("Pass --vault /path/to/vault, set SOLUS_VAULT, or run from a configured Obsidian vault")


def load_config(store):
    conf = store.read_json(_CONFIG)
    if not isinstance(conf, dict) or conf.get("schema") != 1:
        raise ValueError("Solus is not set up in this folder. Run solus setup /path/to/vault")
    return conf


def refresh(store, conf, *, scan_sources=True):
    memory.maintain(store)
    previous = store.read_json(_INDEX)
    updated = index.build_index(store.vault, conf["roots"], store.state_name, previous=previous,
                                memories=memory.active(store), scan_sources=scan_sources)
    if updated != previous:
        store.write_json(_INDEX, updated)
    return updated


def configure(store, args):
    with store.lock():
        conf = store.read_json(_CONFIG)
        if conf is None:
            # Never adopt v1 files or another app's existing state folder.
            if set(os.listdir(store.fd)) - {"state.lock"}:
                raise BoundaryError("Choose a fresh Solus folder using --state-folder before setup")
            conf = {"schema": 1, "roots": ["."], "model": None, "port": 11434,
                    "interval": 60, "contexts": {}}
        elif not isinstance(conf, dict) or conf.get("schema") != 1:
            raise BoundaryError("Choose a fresh Solus folder; the existing configuration is unsupported")
        for key in ("port", "interval"):
            value = getattr(args, key)
            if value is not None:
                conf[key] = value
        if args.model is not None:
            conf["model"] = None if args.model == "none" else args.model
        if args.root is not None:
            conf["roots"] = list(dict.fromkeys(relative_folder(store.vault, root, store.state_name)
                                               for root in args.root))
        if conf.get("model"):
            advice.Ollama(conf["model"], conf["port"])  # Validate without contacting it.
        result = refresh(store, conf)
        store.write_json(_CONFIG, conf)
    return result


def model_of(conf):
    return advice.Ollama(conf["model"], conf["port"]) if conf.get("model") else None


def _escape(value):
    return re.sub(r"([\\`*_{}\[\]()<>#!|])", r"\\\1", safe_value(str(value))).replace("\n", " ")


def obsidian_path(path):
    return "obsidian://open?path=" + quote(str(path), safe="")


def write_trace(store, result, rows, context):
    trace = secrets.token_hex(10)
    name = f"evidence-{trace}.md"
    keys = result.get("keys", [])
    lines = ["# Solus evidence", "",
             f"- Created: {dt.datetime.now(dt.timezone.utc).isoformat()}",
             f"- Workspace: {_escape(context or 'none')}",
             f"- Starting keys: {', '.join(_escape(k) for k in keys) or 'none'}",
             "", "## Passages", ""]
    for n, item in enumerate(rows, 1):
        rel = PurePosixPath(item["file"])
        if rel.is_absolute() or ".." in rel.parts:
            continue
        heading = item.get("heading") or "note"
        start, end = item.get("start", 1), item.get("end", 1)
        link = obsidian_path(store.vault.joinpath(*rel.parts))
        lines.append(f"- [{n}] [{_escape(item['file'])}]({link}) · {_escape(heading)} · lines {start}–{end}")
        branch = item.get("branch")
        if branch:
            lines.append("  - Branch: " + _escape(" → ".join(map(str, branch))
                                                        if isinstance(branch, list) else branch))
    if not rows:
        lines.append("- No verified source passages.")
    lines.extend(("", "## Traversal", ""))
    for edge in result.get("edges", []):
        lines.append("- " + _escape(json.dumps(edge, ensure_ascii=False)))
    coverage = result.get("coverage", {})
    lines.extend(("", "## Coverage", "",
                  _escape(json.dumps(coverage, ensure_ascii=False, sort_keys=True)), ""))
    store.write_text(name, "\n".join(lines))
    return {"id": trace, "uri": obsidian_path(store.root / name)}


def infer_mode(question, collection=None):
    """Deterministic convenience routing; explicit mode still wins."""
    q = question.casefold()
    if collection:
        return "cover"
    if (re.search(r"\b(?:how many|count|number of)\b.*\b(?:courses?|classes)\b", q)
            or re.search(r"\b(?:what|which|list|show|all)\b.*\b(?:courses?|classes)\b.*\b(?:taken|take|took|completed|enrolled|attended|studied|had)\b", q)
            or re.fullmatch(r"(?:list|show)(?: me)? (?:all )?(?:my )?(?:courses|classes)[?.!]*", q)):
        return "count"
    if (len(index._course_keys(q)) == 1
            and re.search(r"\b(?:learn|learned|learnt|covered|cover|topics|material|studied|study)\b", q)):
        return "cover"
    if (re.search(r"\b(?:summari[sz]e|summary|study guide|review)\b", q)
            and (re.search(r"\b(?:course|folder|directory|collection)\b", q)
                 or index.COURSE.search(q))):
        return "cover"
    if re.search(r"\b(?:compare|contrast|across|connect|relate)\b", q):
        return "deep"
    return "find"


def greeting(question):
    """Recognize complete social turns, never discard a substantive question."""
    q = " ".join(question.casefold().replace("’", "'").split())
    q = q.rstrip("!.?").strip()
    if re.fullmatch(r"(?:hi|hello|hey)(?:[ ,]+solus)?", q):
        return "Hello! What would you like to work on?"
    if re.fullmatch(
            r"(?:(?:awesome|great|perfect|nice|cool|excellent|amazing|wonderful|"
            r"that's helpful|that helps|that works|it works|got it)[ ,.!]+)?"
            r"(?:thanks|thank you|thank you so much|thanks a lot|thanks so much|"
            r"many thanks|much appreciated)(?:[ ,]+solus)?", q):
        return "You're welcome!"
    if q in {"awesome", "great", "perfect", "nice", "cool", "excellent", "amazing",
             "wonderful", "that's helpful", "that helps", "that works", "it works",
             "got it", "sounds good", "okay", "ok", "understood"}:
        return "Glad to hear it!" if q not in {"okay", "ok", "understood", "got it", "sounds good"} else "Got it."
    if q in {"goodbye", "bye", "see you", "see you later", "good night"}:
        return "See you later!"
    return None


def choose_mode(question, collection, model):
    mode = infer_mode(question, collection)
    if mode != "find":
        return mode, "rule"
    route = getattr(model, "route", None)
    if callable(route):
        try:
            selected = advice._call_before(lambda payload, timeout: route(
                payload["question"], timeout=timeout), {"question": question}, 12)
            if selected in ("find", "deep"):
                return selected, "model"
            if selected == "count" and re.search(r"\b(?:courses?|classes)\b", question, re.I):
                return selected, "model"
        except Exception:
            pass
        return "find", "fallback"
    return mode, "rule"


def course_inventory(data, verify):
    """One verified source per observed term and one for explicit completion."""
    courses, used = [], {}
    checked = 0
    for code, entry in sorted(data["courses"].items()):
        groups = {}
        for pid in entry["sources"]:
            row = data["passages"].get(pid)
            if row is None:
                continue
            file = data["files"].get(row["file"], {})
            if code in file.get("course_folders", []):
                terms = [p for p in PurePosixPath(row["file"]).parts[:-1]
                         if re.fullmatch(r"(?:spring|summer|fall|winter)[ _-]+\d{4}", p, re.I)]
                term = terms[-1].replace("_", " ").replace("-", " ").title() if terms else None
                groups.setdefault(("folder", term), []).append(row)
            if any(item["course"] == code and item["source"] == pid
                   for item in file.get("completion", [])):
                groups.setdefault(("completion", None), []).append(row)
        found, terms, folder, complete, self_reported = [], set(), False, False, False
        for (kind, term), candidates in groups.items():
            for row in candidates:
                checked += 1
                verified = verify(row)
                if verified is None:
                    continue
                used[row["id"]] = verified
                found.append(row["id"])
                if kind == "folder":
                    folder = True
                    if term:
                        terms.add(term)
                else:
                    complete = True
                    self_reported |= data["files"][row["file"]].get("kind") == "memory"
                break
        if found:
            courses.append({"course": code, "folder_evidence": folder,
                            "explicit_completion": complete, "self_reported_completion": self_reported,
                            "terms": sorted(terms),
                            "sources": list(dict.fromkeys(found))})
    return {"taken": sum(x["folder_evidence"] for x in courses),
            "completed": sum(x["explicit_completion"] for x in courses),
            "courses": courses}, list(used.values()), checked


def general_question(question):
    """Conservative auto-fallback: personal/source-specific recall stays grounded."""
    q = question.casefold()
    if (index._course_keys(q)
            or re.search(r"\b(?:i|me|my|mine|we|our|ours|us|previous|earlier|notes|vault|transcript|according to|this file|this document|this passage|today|latest|current|now)\b", q)):
        # Common conversational wording is harmless; remove it and recheck.
        q = re.sub(r"\b(?:tell me|teach me|show me|help me understand|can you tell me|can you explain)\b",
                   "explain", q)
        if (index._course_keys(q)
                or re.search(r"\b(?:i|me|my|mine|we|our|ours|us|previous|earlier|notes|vault|transcript|according to|this file|this document|this passage|today|latest|current|now)\b", q)):
            return False
    return bool(re.match(r"^\s*(?:what|why|how|when|where|who|explain|describe|define|compare|contrast|tell|teach|can you explain|could you explain)\b", q))


def wants_supplement(question):
    """Educational expansion, not requests to invent facts about the user's history."""
    q = question.casefold()
    if re.search(r"\b(?:my|our|i|we)\s+(?:grade|grades|assignment|assignments|submission|submissions|code|notes|work|wrote|submitted|completed|implemented|learned|did|took|project)\b", q):
        return False
    if re.search(r"\b(?:exact|verbatim|original|from (?:my|the) notes|only (?:my|the) notes|according to)\b", q):
        return False
    return bool(re.search(r"\b(?:examples?|illustrat(?:e|ion)|explain|teach|demonstrat(?:e|ion)|how (?:does|do|would|can)|why (?:does|do|is|are))\b", q))


def example_followup(question):
    return bool(re.fullmatch(r"\s*(?:(?:can|could) you )?(?:show|give|write|provide)(?: me)?(?: an?| some)? (?:code|examples?|example code|code examples?)(?: please)?[.?!]*\s*",
                             question.casefold()))


def ask(store, conf, question, context=None, mode="auto", collection=None, learn=True, *, focus_course=None, prior_question=None):
    question = question.strip()
    if not question or len(question) > 4000:
        raise ValueError("Provide a question or statement of 1–4000 characters")
    if mode == "calc":
        if collection:
            raise ValueError("A calculation does not use a note collection.")
        return reasoning.report(reasoning.expression_of(question) or question, explicit=True)
    if mode == "auto" and not collection:
        if (expression := reasoning.expression_of(question)) is not None:
            return reasoning.report(expression)
    lookup_only = mode == "lookup"
    if lookup_only:
        # A deliberate model-free evidence path, retaining the existing index,
        # source verification and scope constraints. Queries are not memories.
        mode = "cover" if collection else "find"
        learn = False
    scope = scope_name(context) if context is not None else workspace_hint()
    if mode == "auto" and not collection and (reply := greeting(question)):
        return {"summary": reply, "suggestions": [], "used": [], "claims": [],
                "gaps": [], "saved_memories": [], "workspace": None, "evidence": None,
                "limits": {"reason": "conversation", "model_used": False}}
    model = None if lookup_only else model_of(conf)
    if mode == "general":
        report = advice.general_answer(question, model)
        return dict(report, routing={"mode": "general", "by": "explicit"})
    auto_general = mode == "auto" and not collection and general_question(question)
    allow_supplement = mode == "auto" and not collection
    explicit_codes = index._course_keys(question)
    candidate_course = (next(iter(explicit_codes)) if len(explicit_codes) == 1
                        else focus_course if not explicit_codes else None)
    if mode == "auto" and candidate_course and infer_mode(question, collection) == "find":
        mode, routed_by = "find", "rule"
    else:
        mode, routed_by = choose_mode(question, collection, model) if mode == "auto" else (mode, "explicit")
    with store.lock():
        added = memory.capture(store, question, scope=scope) if learn else []
        existing = store.read_json(_INDEX)
        data = (refresh(store, conf, scan_sources=False)
                if added or not isinstance(existing, dict) or existing.get("version") != index.VERSION
                else existing)
        approved_memories = {row["source"] for row in memory.records(store)
                             if row["status"] == "active"}
    folder = conf["contexts"].get(scope) if scope else None
    # CTX is a ranking hint, not a constraint. Ignore it for global inventories.
    active_scope = None if mode == "count" else scope
    contextual_example = bool(prior_question and example_followup(question))
    lookup_question = prior_question if contextual_example else question
    focused = (index.course_topic(data, lookup_question, candidate_course)
               if candidate_course and mode == "find" and not collection else None)
    strict_course = None
    if focused:
        mode, routed_by, active_scope = "topic", "course_context", None
        strict_course = candidate_course
        result = focused
    elif (len(explicit_codes) == 1 or (contextual_example and candidate_course)) and mode != "count":
        # Explicit course identifiers are constraints, not ranking hints.
        # Even a missing course or topic cannot trigger global recall.
        strict_course = candidate_course
        mode, routed_by, active_scope = "cover", "course_scope", None
        result = index.course_collection(data, question, strict_course, collection)
    else:
        result = index.retrieve(data, question, scope=(folder or scope) if active_scope else None,
                                mode="collection" if mode == "cover" else mode,
                                collection=collection, scope_hint=active_scope,
                                max_hops=3 if mode == "deep" else 1)
    course_files = set(index.course_files(data, strict_course)) if strict_course else None
    coverage = result.setdefault("coverage", {})
    gaps = coverage.setdefault("gaps", [])
    if coverage.get("errors"):
        gaps.append("Some sources could not be indexed; coverage may be incomplete.")
    if coverage.get("missing"):
        gaps.append("Not covered: " + ", ".join(map(str, coverage["missing"][:12])))
    if coverage.get("truncated"):
        gaps.append("The traversal or coverage limit omitted some candidates.")
    candidates = iter(result["candidates"])
    failures = []
    def source_allowed(source):
        if course_files is not None and source not in course_files:
            return False
        return source in approved_memories or index.source_allowed(source, conf["roots"], store.state_name)

    def verify(row):
        try:
            if not source_allowed(row["file"]):
                raise ValueError("Source outside approved roots")
            original = index.read_passage(store.vault, row)
        except (OSError, ValueError, UnicodeError) as error:
            failures.append({"file": row["file"], "reason": type(error).__name__})
            return None
        return dict(row, text=original)

    def take(n):
        batch = []
        for row in candidates:
            verified = verify(row)
            if verified is not None:
                batch.append(verified)
            if len(batch) == n:
                break
        return batch

    if mode == "count":
        count, rows, checked = course_inventory(data, verify)
        # Inventory does not use the ordinary passage traversal limit.
        coverage.update(available=len(data["courses"]), selected=len(count["courses"]),
                        truncated=False, checked_sources=checked)
        gaps[:] = [g for g in gaps if g != "The traversal or coverage limit omitted some candidates."]
        summary = (f"Courses with folder evidence in the index: {count['taken']}. "
                   f"Explicit completions in the index: {count['completed']}.")
        for item in count["courses"]:
            code = re.sub(r"([a-z]+)(\d)", r"\1 \2", item["course"]).upper()
            term = ", ".join(item["terms"]) or "term unknown"
            status = ("self-reported completion" if item["self_reported_completion"] else
                      "explicit completion" if item["explicit_completion"] else "completion unverified")
            summary += f"\n- {code}: {term} ({status})"
        summary += "\nNote folders support coursework, not a complete enrollment or transcript record."
        if failures or coverage.get("errors"):
            summary += " Some indexed evidence could not be verified; treat these counts as partial."
        report = {"summary": summary, "suggestions": [], "used": rows, "count": count, "gaps": []}
    else:
        full_collection = mode == "cover"
        if full_collection:
            # Enumerate and verify each candidate; exact coverage stays visible
            # even if the bounded model transcript represents only some sections.
            available = take(len(result["candidates"])) if result["candidates"] else []
            collected = iter(available)

            def take_for_advice(n):
                return [item for _, item in zip(range(n), collected)]

            model_question = (question + "\nOnly report activities or concepts supported by notes in " + course_label(strict_course) + "."
                              if strict_course else question)
            report = advice.advise(model_question, take_for_advice, model,
                                   coverage=coverage, initial=32, max_sources=32)
            report["checked_count"] = len(available)
            report["available_count"] = coverage.get("available", len(result["candidates"]))
            checked_files = {item["file"] for item in available}
            cited = {identity for claim in report.get("claims", []) for identity in claim["source_ids"]}
            represented = {item["file"] for item in report["used"] if str(item["id"]) in cited}
            omitted = sorted((set(coverage.get("files", [])) | checked_files) - represented)
            if omitted:
                gaps.append("Not summarized within the evidence budget: " + ", ".join(omitted[:20]))
        else:
            model_question = (question + "\nCourse context: " + course_label(candidate_course)
                              if focused else question)
            if contextual_example:
                model_question += "\nEarlier user question: " + prior_question[:1000]
            report = advice.advise(model_question, take, model, coverage=coverage,
                                   initial=8 if focused else 4)
            if focused and report["limits"]["reason"] == "unsupported":
                # The model can overlook relevant verified notes. Show them as
                # excerpts, not as a generated answer or proof of learning.
                excerpts = advice._extract(question, report["used"])
                if excerpts:
                    report["claims"] = excerpts
                    report["summary"] = "\n".join(x["text"] for x in excerpts)
                    report["suggestions"] = []
                    report["gaps"] = ["The model did not produce a supported answer; showing relevant course-note excerpts."]
                    report["limits"]["reason"] = "topic_excerpts"
                    report["limits"]["model_used"] = False

    if (allow_supplement and mode != "count" and wants_supplement(question)
            and (report.get("used") or contextual_example)
            and not failures):
        # Keep generated content separate from note-backed claims and citations.
        # Pass only already-verified, bounded excerpts, never paths or tools.
        request = question
        if contextual_example:
            request += "\nEarlier user question: " + prior_question[:1000]
        require_code = bool(re.search(r"\b(?:code|snippet|implementation)\b", question, re.I))
        outcome = advice.supplement(request, report.get("used", []), model,
                                    require_code=require_code)
        report["supplement_status"] = {k: outcome[k] for k in ("status", "attempts")}
        if outcome["status"] == "ok":
            report["supplement"] = outcome["content"]
            report["knowledge_origin"] = "hybrid" if report.get("claims") else "model_knowledge"
            report["suggestions"] = []
        elif require_code or example_followup(question):
            report["suggestions"] = []
            report["gaps"].append("Requested example could not be generated (" + outcome["status"] + "). "
                                  "The retrieved notes are shown separately.")
    if (auto_general and not report.get("supplement") and strict_course is None and mode in {"find", "deep"} and not report.get("claims")
            and report.get("limits", {}).get("reason") in {"no_evidence", "unsupported"}
            and not failures and not coverage.get("errors")
            and callable(getattr(model, "general", None))):
        # The fallback sees the user's question alone, not prior notes or model claims.
        general = advice.general_answer(question, model)
        if general["limits"]["model_used"]:
            general["gaps"] = ["No supporting notes were found in the attempted recall."]
            general["saved_memories"] = [row["id"] for row in added]
            return dict(general, routing={"mode": "general", "by": "fallback"})
    if failures:
        coverage["unreadable_or_stale"] = failures
        gaps.append("Some indexed passages changed or could not be read; run solus scan.")
    report["gaps"] = list(dict.fromkeys([*report.get("gaps", []), *gaps]))
    with store.lock():
        trace = write_trace(store, result, report.get("used", []), scope)
    # Source passages are not emitted again in structured output. The trace
    # carries source locations; these are the bounded, verified selections.
    report["used"] = [{k: x[k] for k in ("id", "file", "heading", "start", "end") if k in x}
                      for x in report.get("used", [])]
    routing = {"mode": mode, "by": routed_by}
    if lookup_only:
        routing = {"mode": "lookup", "by": routed_by, "retrieval_mode": mode}
    return dict(report, evidence=trace, workspace=active_scope, scope_folder=folder if active_scope else None,
                routing=routing,
                coverage=coverage, saved_memories=[row["id"] for row in added])


def display(report, stream=None, *, details=False):
    """Readable chat presentation; JSON output remains unchanged."""
    stream = sys.stdout if stream is None else stream
    styled = stream.isatty() and not os.environ.get("NO_COLOR")

    def emit(value=""):
        print(safe_value(str(value)), file=stream)

    def heading(value):
        print(("\033[1m" + value + "\033[0m") if styled else value, file=stream)

    emit()
    heading("Solus")
    emit()
    if report.get("coverage", {}).get("collection") and report.get("routing", {}).get("by") in {"course_scope", "course_context"}:
        heading("Course sources · " + course_label(report["coverage"]["collection"]))
        emit()
    if report.get("knowledge_origin") == "model_knowledge":
        heading("General knowledge · not verified against your notes")
        emit()
    elif report.get("knowledge_origin") == "deterministic":
        heading("Deterministic calculation · no model used")
        emit()
    elif report.get("routing", {}).get("mode") == "lookup":
        heading("Offline lookup · verified note excerpts")
        emit()
    count = report.get("count")
    claims = report.get("claims", [])
    if count is not None:
        heading(f"Courses · {count['taken']} with notes · {count['completed']} recorded completed")
        groups = {}
        for item in count["courses"]:
            for term in item["terms"] or ["Term unknown"]:
                groups.setdefault(term, []).append(item)
        def term_order(term):
            match = re.fullmatch(r"(Winter|Spring|Summer|Fall) (\d{4})", term)
            return (int(match[2]), ("Winter", "Spring", "Summer", "Fall").index(match[1])) if match else (9999, 0)
        for term in sorted(groups, key=term_order):
            emit()
            heading(term)
            for item in groups[term]:
                status = ("self-reported" if item.get("self_reported_completion") else
                          "completion recorded" if item["explicit_completion"] else "completion unverified")
                emit(f"  {course_label(item['course']):<10} {status}")
        emit()
        emit("Note folders are evidence of coursework, not a complete transcript.")
        if "partial" in report["summary"]:
            emit("Some records could not be verified; this inventory is partial.")
    elif claims:
        passage_numbers = {str(row["id"]): n for n, row in enumerate(report["used"], 1)}
        for claim in claims:
            refs = [str(passage_numbers[ref]) for ref in claim["source_ids"] if ref in passage_numbers]
            label = " [" + ", ".join(refs) + "]" if refs else ""
            emit(("• " if len(claims) > 1 else "") + claim["text"] + label)
    else:
        emit(report["summary"])
    if extra := report.get("supplement"):
        emit()
        heading("General knowledge · generated example" if extra["code"] else "General knowledge · additional explanation")
        emit(extra["answer"])
        if extra["code"]:
            emit()
            emit("Code example (" + extra["language"] + ")")
            emit(extra["code"])
        emit()
        emit("Generated for illustration; not original coursework.")
    if report["suggestions"]:
        emit()
        heading("Suggestions")
        for idea in report["suggestions"]:
            emit("• " + idea)
    gaps = report.get("gaps", [])
    if gaps:
        emit()
        heading("Limitations")
        for gap in gaps:
            gap = str(gap)
            if not details and gap.startswith("Not summarized within the evidence budget:"):
                gap = "Some indexed notes were not summarized. Use /details for the file list."
            emit("• " + gap)
    if "interpretation" in report.get("claim_support", []):
        emit("Model interpretations are cited, not independently verified.")
    if report.get("saved_memories"):
        emit(f"Saved {len(report['saved_memories'])} memory record(s).")
        if details:
            emit("Memory IDs: " + ", ".join(report["saved_memories"]))
    if details and report.get("workspace"):
        emit("Workspace: " + report["workspace"])
    if details and report.get("routing"):
        emit("Routing: " + str(report["routing"]))
    if details and report.get("supplement_status"):
        emit("Supplement: " + str(report["supplement_status"]))
    evidence = report.get("evidence")
    if evidence:
        emit()
        label = "Sources"
        if styled:
            print(f"\033]8;;{evidence['uri']}\033\\{label}\033]8;;\033\\  ({evidence['id']})", file=stream)
        else:
            print(f"[{label}]({evidence['uri']})", file=stream)
        if details:
            for n, row in enumerate(report.get("used", []), 1):
                emit(f"  [{n}] {row['file']}:{row['start']}-{row['end']}")
    emit()


def positive(low, high):
    def parse(text):
        try:
            n = int(text)
        except ValueError as e:
            raise argparse.ArgumentTypeError("expected an integer") from e
        if not low <= n <= high:
            raise argparse.ArgumentTypeError(f"expected {low}–{high}")
        return n
    return parse


def parser():
    p = argparse.ArgumentParser(prog="solus", description="Offline Obsidian recall and advice",
                                epilog="Separate user-operated CTX controls: solus control --help")
    p.add_argument("--vault", help="local Obsidian vault (default: SOLUS_VAULT, then current directory)")
    p.add_argument("--state-folder", default=os.environ.get("SOLUS_STATE_FOLDER") or STATE_NAME,
                   help="one writable vault subfolder (default: SOLUS_STATE_FOLDER or Solus)")
    p.add_argument("--version", action="version", version=__version__)
    commands = p.add_subparsers(dest="command")
    setup = commands.add_parser("setup", help="create state in the vault and index approved sources")
    setup.add_argument("path", nargs="?")
    setup.add_argument("--root", action="append", help="approved relative source folder; repeat to allow more")
    setup.add_argument("--model", help="installed local Ollama model, or none for extractive reports")
    setup.add_argument("--port", type=positive(1, 65535))
    setup.add_argument("--interval", type=positive(2, 86400), help="seconds between scans")
    commands.add_parser("scan", help="refresh the local key map")
    watch = commands.add_parser("watch", help="refresh immediately and periodically while running")
    watch.add_argument("--once", action="store_true")
    entries = commands.add_parser("ask", help="ask a question or share a decision")
    entries.add_argument("question", nargs="+")
    entries.add_argument("--context", help="override CTX workspace")
    entries.add_argument("--mode", choices=("auto", "find", "cover", "deep", "count", "general", "calc", "lookup"), default="auto")
    entries.add_argument("--collection", help="relative indexed folder for cover or count")
    entries.add_argument("--no-learn", action="store_true")
    entries.add_argument("--json", action="store_true", help="machine-readable report")
    chat = commands.add_parser("chat", help="interactive recall and periodic indexing")
    chat.add_argument("--context")
    chat.add_argument("--no-learn", action="store_true")
    gui = commands.add_parser("gui", help="open the graphical chat application")
    gui.add_argument("--context")
    gui.add_argument("--no-learn", action="store_true")
    mem = commands.add_parser("memory", help="inspect, remember, correct, or forget")
    subs = mem.add_subparsers(dest="memory_command", required=True)
    subs.add_parser("list")
    remember = subs.add_parser("remember")
    remember.add_argument("text", nargs="+")
    remember.add_argument("--context")
    correction = subs.add_parser("correct")
    correction.add_argument("id")
    correction.add_argument("text", nargs="+")
    forget = subs.add_parser("forget")
    forget.add_argument("id")
    bind = commands.add_parser("bind", help="associate a CTX slug with a vault folder")
    bind.add_argument("slug")
    bind.add_argument("folder")
    evidence = commands.add_parser("evidence", help="show the code-built trace for an answer")
    evidence.add_argument("id")
    return p


def scan_loop(store, conf, stop=None):
    while not (stop and stop.is_set()):
        try:
            with store.lock():
                refresh(store, conf)
        except (OSError, ValueError, BoundaryError) as e:
            print(f"solus: scan did not finish: {safe_value(str(e))}", file=sys.stderr)
        if stop is None:
            time.sleep(conf["interval"])
        elif stop.wait(conf["interval"]):
            break


def course_label(code):
    return re.sub(r"([a-z]+)(\d)", r"\1 \2", code).upper()


def conversational_route(question, history, model, *, prior_course=None):
    """Return chat only for conversation; explicit personal recall always wins."""
    q = question.casefold().strip()
    if (index._course_keys(q) or infer_mode(q) in {"count", "cover"}
            or re.search(r"\b(?:remember|recall|forget|my notes|my vault|my grades?|my transcript|"
                         r"my coursework|my classes|my assignments?|my records|my saved|my project status|"
                         r"according to|from (?:my|the) notes|what did (?:i|we)|"
                         r"where did (?:i|we)|what was (?:i|my)|what is my|when did (?:i|we)|"
                         r"i (?:decided|completed)|we decided|decision:)\b", q)):
        return None
    # Preserve established course-follow-up behavior; natural social turns
    # are handled before this function.
    if prior_course and (example_followup(q) or re.match(
            r"^(?:tell|explain|describe|show|give|what|why|how|teach)\b", q)):
        return None
    if re.match(r"^(?:how are you|how's it going|what do you think|what are your thoughts|"
                r"let's (?:talk|chat|brainstorm)|i (?:feel|think|hope|wish|had a|am feeling)|"
                r"i'm (?:feeling|excited|tired|bored)|can we (?:talk|chat|brainstorm))\b", q):
        return "rule"
    method = getattr(model, "conversation_route", None)
    if not callable(method):
        return None
    try:
        reply = advice._call_before(method, {"question": question[:2000],
                                            "history": advice.recent_conversation(history)}, 12)
        if isinstance(reply, dict) and set(reply) == {"mode"} and reply["mode"] == "chat":
            return "model"
    except Exception:
        pass
    return None


class ChatSession:
    """Bounded in-memory context; only explicit user confirmation writes memories."""

    def __init__(self):
        self.courses = []
        self.pending = []
        self.last_course_question = None
        self.last_report = None
        self.history = []

    def remember_turn(self, question, report):
        if report.get("limits", {}).get("reason") in {"conversation", "general"}:
            self.history = advice.recent_conversation(
                self.history + [{"role": "user", "text": question},
                                {"role": "assistant", "text": report["summary"]}])

    def converse(self, question, model, route, stream):
        report = advice.conversation_answer(question, self.history, model)
        report["routing"] = {"mode": "chat", "by": route}
        self.last_course_question = None
        self.courses = []
        self.last_report = report
        self.remember_turn(question, report)
        display(report, stream)

    def respond(self, store, conf, question, *, context=None, learn=True, stream=None):
        def emit(*values):
            print(*values, file=stream)

        q = question.strip().casefold().rstrip(".!?")
        stripped = question.strip()
        explicit_calc = q == "/calc" or q.startswith("/calc ")
        expression = (stripped[len("/calc"):].strip() if explicit_calc
                      else reasoning.expression_of(question))
        if expression is not None:
            self.pending = []
            self.last_report = reasoning.report(expression, explicit=explicit_calc)
            # Calculations neither overwrite topic context nor become memories.
            display(self.last_report, stream)
            return
        if q == "/lookup" or q.startswith("/lookup "):
            self.pending = []
            query = stripped[len("/lookup"):].strip()
            if not query:
                emit("Usage: /lookup QUERY")
                return
            self.last_report = ask(store, conf, query, context=context, mode="lookup", learn=False)
            display(self.last_report, stream)
            return
        if q.startswith("/chat "):
            self.pending = []
            self.converse(question.strip()[len("/chat "):], model_of(conf), "explicit", stream)
            return
        if q.startswith("/general "):
            self.pending = []
            report = ask(store, conf, question.strip()[len("/general "):],
                         mode="general", learn=False)
            self.last_report = report
            self.last_course_question = None
            self.courses = []
            self.remember_turn(question.strip()[len("/general "):], report)
            display(report, stream)
            return
        if q.startswith("/"):
            # Commands are parsed only from direct terminal input, not model text.
            self.pending = []
            if q == "/details":
                if self.last_report is None:
                    emit("No previous answer.")
                else:
                    display(self.last_report, stream, details=True)
            elif q == "/scan":
                with store.lock():
                    refresh(store, conf)
                emit("Index refreshed.")
            elif q == "/ctx":
                emit("Workspace: " + (workspace_hint() or "none"))
                emit("For CTX controls, use solus control --help in your shell.")
            elif q == "/help":
                emit("/details  Show full sources and limitations\n"
                      "/scan     Refresh the vault index\n"
                      "/ctx      Show the current workspace hint\n"
                      "/calc EXPRESSION  Calculate exactly without a model\n"
                      "/lookup QUERY  Retrieve verified note excerpts without a model\n"
                      "/general QUESTION  Answer from the local model only\n"
                      "/chat MESSAGE  Converse without vault retrieval\n"
                      "/exit     Leave chat")
            else:
                emit("Unknown chat command. Type /help.")
            return
        if self.pending:
            pending, self.pending = self.pending, []
            if q in {"yes", "confirm", "yes, confirm"}:
                if not learn:
                    emit("Memory is disabled. No completion records were saved.")
                    return
                with store.lock():
                    saved = []
                    for code in pending:
                        saved.extend(memory.capture(store, "I completed " + course_label(code) + ".",
                                                    explicit=True))
                    refresh(store, conf, scan_sources=False)
                self.courses = []
                emit(f"Saved {len(saved)} self-reported completion records. "
                      "Existing or previously forgotten records may be skipped.")
                return
            if q in {"no", "cancel"}:
                emit("Cancelled. No completion records were saved.")
                return
        if re.fullmatch(r"(?:mark|record|save) (?:them|those|all of them|these)(?: down)? as (?:completed|complete|done)", q):
            if not self.courses:
                emit("List your courses first, then specify which ones you completed.")
            elif not learn:
                emit("Memory is disabled. No completion records were saved.")
            else:
                self.pending = list(self.courses)
                emit("Confirm you completed every course in this list: "
                      + ", ".join(course_label(code) for code in self.pending)
                      + ". Reply yes to save this as your self-report, or cancel.")
            return
        if q in {"tell me more", "more details", "explain more", "go into more detail"} and self.last_course_question:
            question = self.last_course_question + " Explain the specific topics in more detail."
        prior_codes = index._course_keys(self.last_course_question or "")
        prior_course = next(iter(prior_codes)) if len(prior_codes) == 1 else None
        previous_topic = self.last_course_question
        if not greeting(question):
            model = model_of(conf)
            route = conversational_route(question, self.history, model, prior_course=prior_course)
            if route:
                self.converse(question, model, route, stream)
                return
        report = ask(store, conf, question, context=context, learn=learn, focus_course=prior_course,
                     prior_question=previous_topic)
        if report.get("limits", {}).get("reason") == "conversation":
            # Acknowledgments do not start a new subject or invalidate a course list.
            self.last_report = report
            self.remember_turn(question, report)
            display(report, stream)
            return
        self.courses = [item["course"] for item in report.get("count", {}).get("courses", [])
                        if item["folder_evidence"] and not item["explicit_completion"]]
        route = report.get("routing", {}).get("mode")
        if previous_topic and example_followup(question) and route in {"topic", "cover"}:
            self.last_course_question = previous_topic
        elif route == "topic":
            code = report["coverage"]["collection"]
            self.last_course_question = (course_label(code) + ": " + question[:900]
                                         if not index._course_keys(question) else question[:1000])
        elif route == "cover" and len(index._course_keys(question)) == 1:
            self.last_course_question = question[:1000]
        else:
            self.last_course_question = None
        self.last_report = report
        self.remember_turn(question, report)
        display(report, stream)


def chat_loop(store, conf, args):
    session = ChatSession()
    stop = threading.Event()
    # A thread created after the write boundary is applied inherits it.
    worker = threading.Thread(target=scan_loop, args=(store, conf, stop), daemon=True)
    worker.start()
    try:
        print("\nSolus\nYour local knowledge assistant.\nType /help for commands or /exit to leave.\n")
        while True:
            try:
                question = input("You  › ").strip()
            except EOFError:
                break
            if question == "/exit":
                break
            if question:
                try:
                    session.respond(store, conf, question, context=args.context, learn=not args.no_learn)
                except (OSError, ValueError, BoundaryError) as e:
                    print(f"solus: {safe_value(str(e))}", file=sys.stderr)
    finally:
        stop.set()
        worker.join()


def main(argv=None):
    raw_args = list(sys.argv[1:] if argv is None else argv)
    if raw_args[:1] == ["control"]:
        from . import control
        return control.main(raw_args[1:])
    args = parser().parse_args(raw_args)
    command = args.command or "chat"
    if not args.command:
        args.context, args.no_learn = None, False
    if sys.platform != "linux":
        print("solus: this build requires Linux with Landlock or bubblewrap", file=sys.stderr)
        return 1
    try:
        path = vault_path(getattr(args, "path", None) or args.vault, args.state_folder)
        wrapped = bool(os.environ.get("SOLUS_MOUNT_BOUNDARY"))
        with Store(path, args.state_folder, create=command == "setup" and not wrapped) as store:
            if not store.mount_boundary():
                try:
                    store.restrict()
                except BoundaryError as error:
                    store.bubblewrap(raw_args, error)
            if command == "setup":
                configure(store, args)
                print(f"Solus is ready. State: {store.root}")
                return 0
            conf = load_config(store)
            if command == "scan" or (command == "watch" and args.once):
                with store.lock():
                    refresh(store, conf)
                print("Index refreshed.")
            elif command == "watch":
                scan_loop(store, conf)
            elif command == "ask":
                report = ask(store, conf, " ".join(args.question), args.context, args.mode,
                             args.collection, not args.no_learn)
                if args.json:
                    print(json.dumps(report, ensure_ascii=False))
                else:
                    display(report)
            elif command == "chat":
                chat_loop(store, conf, args)
            elif command == "gui":
                from . import gui
                gui.run(store, conf, args)
            elif command == "evidence":
                if not _TRACE.fullmatch(args.id):
                    raise ValueError("Invalid evidence ID")
                value = store.read_text(f"evidence-{args.id}.md")
                if value is None:
                    raise ValueError("No evidence branch with that ID")
                print(safe_value(value), end="")
            elif command == "bind":
                slug = scope_name(args.slug)
                if not slug:
                    raise ValueError("Context slug is required")
                with store.lock():
                    conf = load_config(store)
                    conf["contexts"][slug] = relative_folder(store.vault, args.folder, store.state_name)
                    store.write_json(_CONFIG, conf)
                print(f"Workspace {slug} bound to {conf['contexts'][slug]}.")
            elif command == "memory":
                with store.lock():
                    if args.memory_command == "list":
                        print(json.dumps(memory.records(store), ensure_ascii=False, indent=2))
                        return 0
                    if args.memory_command == "remember":
                        value = memory.capture(store, " ".join(args.text),
                                               scope=scope_name(args.context) or workspace_hint(),
                                               explicit=True)
                    elif args.memory_command == "correct":
                        value = memory.correct(store, args.id, " ".join(args.text))
                    else:
                        memory.forget(store, args.id)
                        value = {"forgotten": args.id}
                    refresh(store, conf, scan_sources=False)
                print(json.dumps(value, ensure_ascii=False, indent=2))
    except KeyboardInterrupt:
        return 0
    except (ValueError, OSError, BoundaryError, KeyError) as e:
        print(f"solus: {safe_value(str(e))}", file=sys.stderr)
        return 1
    return 0

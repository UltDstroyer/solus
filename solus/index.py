"""Code-owned Obsidian indexing, graph search, and source verification."""
from __future__ import annotations

import hashlib
import heapq
import os
import posixpath
import re
import stat
import unicodedata
from collections import defaultdict
from pathlib import Path, PurePosixPath
from urllib.parse import unquote, urlsplit

VERSION = 2
MAX_NOTE = 2_000_000
MAX_PASSAGE = 24
MAX_WORDS = 64
MAX_KEYS = 256
MAX_EDGES = 2_048
MAX_CANDIDATES = 256
COURSE = re.compile(r"(?<![\w])([a-z]{2,6})[ _-]*(\d{3}[a-z]?)(?![\w])", re.I)
COMPLETED = re.compile(r"^(?:[-*]\s+)?(?:I\s+)?completed\s+(?:the course\s+)?(.+?)[.!]?$", re.I)
WORD = re.compile(r"[^\W_]+(?:[+#]+)?", re.UNICODE)
HEADING = re.compile(r"^\s{0,3}(#{1,6})\s+(.*?)\s*#*\s*$")
WIKI = re.compile(r"\[\[([^|\]\r\n]+?)(?:\|[^\]\r\n]*)?\]\]")
MD_LINK = re.compile(r"(?<!!)\[[^]\r\n]+\]\((<[^>\r\n]+>|[^()\r\n]+)\)")
STOP = set(("a an and are as at be by can could did do does for from give had has have how i in is it "
            "last me most my of on or our out please should show so than that the their them there these "
            "they this those to up use was were what when where which who will with would you your "
            "summarize summary cover find search list recall count many notes").split())
TYPED_FIELDS = {"solus-related": "related", "solus-same-thing": "same-thing",
                "solus-builds-on": "builds-on", "solus-implements": "builds-on",
                "solus-updates": "updates"}


def _norm(value: str) -> str:
    return unicodedata.normalize("NFKC", value).casefold().strip()


def _key(value: str) -> str:
    return "/".join("-".join(WORD.findall(part)) for part in _norm(value).split("/") if WORD.search(part))


def _course_keys(value: str) -> set[str]:
    # Restrict course-like identifiers to letters and the conventional
    # three-digit number. Do not count plain mentions as enrollment evidence.
    return {f"{m[1].lower()}{m[2].lower()}" for m in COURSE.finditer(value)
            if m[1].casefold() not in STOP and m[1].casefold() not in {"http", "iso", "rfc", "pr"}}


def _words(value: str, stop: bool = True, limit: int | None = MAX_WORDS) -> list[str]:
    words = [m[0] for m in WORD.finditer(_norm(value)) if len(m[0]) <= 120]
    out = list(dict.fromkeys(words[:limit] + sorted(_course_keys(value))))
    return [x for x in out if len(x) > 1 and (not stop or x not in STOP)]


def _parts(value: str, *, root_ok: bool = False) -> tuple[str, ...]:
    if value == "." and root_ok:
        return ()
    if not isinstance(value, str) or not value or value.startswith("/") or "\x00" in value:
        raise ValueError("Expected a vault-relative path")
    parts = tuple(value.split("/"))
    if any(p in {"", ".", ".."} for p in parts):
        raise ValueError("Unsafe vault-relative path")
    return parts


def _open_dir(vault: Path, parts: tuple[str, ...]) -> int:
    flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
    fd = os.open(vault, flags)
    try:
        for part in parts:
            next_fd = os.open(part, flags, dir_fd=fd)
            os.close(fd)
            fd = next_fd
        return fd
    except BaseException:
        os.close(fd)
        raise


def _signature(info: os.stat_result) -> list[int]:
    return [info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns]


def _read(vault: Path, rel: str) -> tuple[bytes, list[int]]:
    parts = _parts(rel)
    dfd = _open_dir(vault, parts[:-1])
    try:
        fd = os.open(parts[-1], os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=dfd)
        with os.fdopen(fd, "rb") as handle:
            info = os.fstat(handle.fileno())
            if not stat.S_ISREG(info.st_mode) or info.st_size > MAX_NOTE:
                raise ValueError("Not an indexable regular note")
            data = handle.read(MAX_NOTE + 1)
            if len(data) > MAX_NOTE or _signature(info) != _signature(os.fstat(handle.fileno())):
                raise ValueError("File changed while reading")
            return data, _signature(info)
    finally:
        os.close(dfd)


def read_passage(vault: Path, row: dict) -> str:
    """Read only a selected source and reject the passage if its revision changed."""
    data, _ = _read(vault, row["file"])
    if hashlib.sha256(data).hexdigest() != row["revision"]:
        raise ValueError("Source changed since indexing")
    lines = data.decode("utf-8-sig").splitlines()
    if not (1 <= row["start"] <= row["end"] <= len(lines)):
        raise ValueError("Invalid source range")
    return "\n".join(lines[row["start"] - 1:row["end"]])


def _collect(vault: Path, root: str, state_name: str, errors: list[dict]):
    parts = _parts(root, root_ok=True)
    if not _source_path(parts, state_name):
        if parts:
            errors.append({"path": root, "reason": "state or hidden folder is not a source"})
            return
    try:
        start = _open_dir(vault, parts)
    except OSError:
        errors.append({"path": root, "reason": "source root unavailable or symlinked"})
        return

    def walk(fd: int, prefix: tuple[str, ...]):
        try:
            with os.scandir(fd) as entries:
                for ent in sorted(entries, key=lambda e: e.name.casefold()):
                    rel = prefix + (ent.name,)
                    if not _source_path(rel, state_name):
                        continue
                    path = "/".join(rel)
                    try:
                        info = ent.stat(follow_symlinks=False)
                        if stat.S_ISDIR(info.st_mode):
                            child = os.open(ent.name, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=fd)
                            yield from walk(child, rel)
                        elif stat.S_ISREG(info.st_mode) and ent.name.lower().endswith(".md"):
                            if info.st_size > MAX_NOTE:
                                errors.append({"path": path, "reason": "note exceeds index size limit"})
                            else:
                                yield path, _signature(info)
                    except OSError:
                        errors.append({"path": path, "reason": "source changed or is unreadable"})
        except OSError:
            errors.append({"path": "/".join(prefix) or ".", "reason": "folder is unreadable"})
        finally:
            os.close(fd)

    yield from walk(start, parts)


def _source_path(parts: tuple[str, ...], state_name: str) -> bool:
    return not any(part.startswith(".") for part in parts) and (
        not parts or parts[0] != state_name)


def source_allowed(file: str, roots: list[str], state_name: str) -> bool:
    """Check a cached source path against currently approved source roots."""
    try:
        parts = _parts(file)
        return (file.lower().endswith(".md") and _source_path(parts, state_name)
                and any(parts[:len(prefix)] == prefix
                        for root in roots if len(prefix := _parts(root, root_ok=True)) < len(parts)))
    except ValueError:
        return False


def _frontmatter(lines: list[str]) -> tuple[dict[str, list[tuple[str, int]]], int]:
    if not lines or lines[0].strip() != "---":
        return {}, 0
    end = next((i for i in range(1, min(len(lines), 1000)) if lines[i].strip() == "---"), None)
    if end is None:
        return {}, 0
    fields: dict[str, list[tuple[str, int]]] = defaultdict(list)
    active = ""
    for i, line in enumerate(lines[1:end], 2):
        match = re.fullmatch(r"([\w-]+):\s*(.*?)\s*", line)
        if match:
            active, value = match[1].casefold(), match[2]
        elif active and (match := re.fullmatch(r"\s+-\s+(.*?)\s*", line)):
            value = match[1]
        else:
            active = ""
            continue
        if value:
            if value.startswith("[") and value.endswith("]") and not value.startswith("[["):
                values = value[1:-1].split(",")
            else:
                values = [value]
            fields[active].extend((x.strip().strip("\"'"), i) for x in values if x.strip())
    return fields, end + 1


def _note_key(rel: str) -> str:
    return _key(str(PurePosixPath(rel).with_suffix(""))) or "note"


def _parse(rel: str, data: bytes, sig: list[int], memory: dict | None = None) -> dict:
    lines = data.decode("utf-8-sig").splitlines()
    revision = hashlib.sha256(data).hexdigest()
    path = PurePosixPath(rel)
    file_key = _note_key(rel)
    fields, first = _frontmatter(lines)
    title = path.stem
    base_keys = {*_words(path.stem), *_course_keys(rel), file_key}
    passages = []
    link_specs = []
    completions: list[tuple[str, int]] = []
    course_folders = {k for p in path.parts[:-1] for k in _course_keys(p)} if memory is None else set()
    course_mentions = _course_keys(path.stem) if memory is None else set()
    for field in ("status", "course-status"):
        for value, line in fields.get(field, []):
            if _norm(value) in {"completed", "passed"}:
                codes = set(course_folders | course_mentions)
                for source_field in ("course", "course-code", "course-id"):
                    for source_value, _ in fields.get(source_field, []):
                        codes.update(_course_keys(source_value))
                if len(codes) == 1:
                    completions.append((next(iter(codes)), line))
    fenced_lines = set()
    fence = ""
    for i in range(first, len(lines)):
        marker = re.match(r"^\s{0,3}(```+|~~~+)", lines[i])
        if marker or fence:
            fenced_lines.add(i)
        if marker:
            token = marker[1]
            if not fence:
                fence = token
            elif token[0] == fence[0] and len(token) >= len(fence):
                fence = ""
        if i not in fenced_lines and not memory and (match := COMPLETED.fullmatch(lines[i].strip())):
            # Match an unambiguous statement, not a question or a conditional.
            if not re.search(r"\b(?:if|maybe|not|possibly)\b|[?]", match[1], re.I):
                for code in sorted(_course_keys(match[1])):
                    completions.append((code, i + 1))

    def add(start0: int, end0: int, heading: str):
        if end0 <= start0 or not any(x.strip() for x in lines[start0:end0]):
            return
        phrase = _key(heading)
        scoped = file_key + "/" + phrase if phrase else file_key
        text = "\n".join(lines[start0:end0])
        pid = hashlib.sha256(f"{rel}\0{revision}\0{start0}\0{end0}".encode()).hexdigest()[:24]
        weight = dict.fromkeys(_words(text, limit=None), 1)
        weight.update(dict.fromkeys(base_keys | set(_words(heading)), 3))
        weight[scoped] = 4
        row = {"id": pid, "file": rel, "heading": heading, "start": start0 + 1, "end": end0,
               "revision": revision, "key": scoped, "terms": weight}
        if memory is not None:
            row["memory"] = {k: memory[k] for k in ("id", "scope", "kind", "key", "date", "source", "supersedes")
                             if k in memory}
            if memory.get("created_at"):
                row["memory"]["created_at"] = memory["created_at"]
            if isinstance(memory.get("scope"), str) and (scope_key := _key(memory["scope"])):
                row["terms"][scope_key] = 4
        passages.append(row)
        if start0 >= first and (memory is None or isinstance(memory.get("start"), int)):
            for idx in range(start0, end0):
                if idx in fenced_lines:
                    continue
                markup = re.sub(r"(`+).*?\1", "", lines[idx])
                for match in WIKI.finditer(markup):
                    if match.start() and markup[match.start()-1] == "\\":
                        continue
                    link_specs.append({"target": match[1], "type": "wikilink", "source": pid})
                for match in MD_LINK.finditer(markup):
                    if match.start() and markup[match.start()-1] == "\\":
                        continue
                    target = match[1].strip("<>")
                    # Wiki links may land through this regex when followed by unrelated parentheses.
                    if target:
                        link_specs.append({"target": target, "type": "markdown", "source": pid})

    if memory is not None and isinstance(memory.get("start"), int):
        start, end = memory["start"] - 1, memory.get("end", len(lines))
        if not 0 <= start < end <= len(lines):
            raise ValueError("Invalid saved memory range")
        add(start, end, "")
    else:
        # Keep frontmatter only if it contains explicit completion evidence or relationships.
        if first and (completions or any(f in fields for f in TYPED_FIELDS)):
            add(0, first, "")
        section = ""
        start = first
        for i in range(first, len(lines)):
            match = HEADING.match(lines[i]) if i not in fenced_lines else None
            if match:
                add(start, i, section)
                section = match[2]
                start = i
            elif i - start >= MAX_PASSAGE and not lines[i].strip():
                add(start, i, section)
                start = i + 1
            elif i - start >= MAX_PASSAGE * 2:
                add(start, i, section)
                start = i
        add(start, len(lines), section)

    def source_at(line: int) -> str | None:
        return next((p["id"] for p in passages if p["start"] <= line <= p["end"]), None)

    if memory is None:
        for f, edge in TYPED_FIELDS.items():
            for target, line in fields.get(f, []):
                wiki = WIKI.fullmatch(target)
                link_specs.append({"target": wiki[1] if wiki else target, "type": edge,
                                   "source": source_at(line)})

    aliases = [a for field in ("alias", "aliases", "solus-aliases") for a, _ in fields.get(field, [])]
    # Only active, validated direct-user memories with an exact completion
    # statement can contribute a self-reported completion. Never parse a
    # generated report or the other metadata lines in a memory note.
    if memory is not None and memory.get("source_type") == "direct-user-statement":
        statement = memory.get("text", "")
        match = re.fullmatch(r"I completed ([a-z]{2,6} [0-9]{3}[a-z]?)\.", statement, re.I)
        if match and isinstance(memory.get("start"), int):
            for code in _course_keys(match[1]):
                completions.append((code, memory["start"]))
    completion_sources = [{"course": code, "source": pid} for code, line in completions if (pid := source_at(line))]
    return {"sig": sig, "revision": revision, "canonical": file_key, "title": title,
            "passages": passages, "aliases": aliases, "links": link_specs, "course_folders": sorted(course_folders),
            "completion": completion_sources, "kind": "memory" if memory is not None else "source"}


def _edge(graph: dict, origin: str, target: str, kind: str, evidence: list[str]):
    if origin and target and origin != target:
        graph[origin][(target, kind)] |= set(evidence)


def _link_target(spec: dict, source: str, files: dict, stems: dict, aliases: dict) -> tuple[str, str] | None:
    target = spec["target"].strip()
    if len(target) > 4096 or "://" in target:
        return None
    if spec["type"] == "markdown":
        if re.match(r"^[a-z][a-z0-9+.-]*:", target, re.I) or target.startswith("//"):
            return None
        try:
            parsed = urlsplit(target)
        except ValueError:
            return None
        target = unquote(parsed.path)
        heading = unquote(parsed.fragment)
    else:
        target, _, heading = target.partition("#")
    target = target.strip().replace("\\", "/")
    if not target:
        return (source, heading) if heading else None
    if not target.lower().endswith(".md"):
        target += ".md"

    if target.startswith("/"):
        variants = [posixpath.normpath(target.lstrip("/"))]
    else:
        nearby = posixpath.normpath(posixpath.join(posixpath.dirname(source), target))
        variants = [nearby, posixpath.normpath(target)]
    for variant in variants:
        if variant in files and (files[variant]["kind"] == "source" or "/" in target):
            # Only persisted, active memory records are in files at all. An
            # explicit path may target one, but do not guess by memory basename.
            return variant, heading
    if "/" not in target:
        candidates = stems.get(_norm(PurePosixPath(target).stem), set())
        if not candidates:
            candidates = aliases.get(_key(PurePosixPath(target).stem), set())
        if len(candidates) == 1:
            return next(iter(candidates)), heading
    return None


def _memory_file(record: dict, state_name: str) -> str | None:
    path = record.get("source", record.get("file"))
    if not isinstance(path, str) or record.get("status", "active") != "active":
        return None
    try:
        parts = _parts(path)
    except ValueError:
        return None
    if len(parts) >= 2 and parts[0] == state_name and path.lower().endswith(".md"):
        return path
    return None


def build_index(vault: Path, roots: list[str], state_name: str, previous: dict | None = None,
                memories: list[dict] | None = None, *, scan_sources: bool = True) -> dict:
    """Build an index snapshot, optionally refreshing only managed memory/edges."""
    vault = Path(vault)
    if len(_parts(state_name)) != 1:
        raise ValueError("State name must be a single folder")
    normalized_roots = sorted(set(roots))
    reusable = (isinstance(previous, dict) and previous.get("version") == VERSION
                and previous.get("roots") == normalized_roots
                and previous.get("state_name") == state_name)
    old = previous.get("files", {}) if reusable else {}
    files = {}
    errors: list[dict] = []
    renew = scan_sources or not reusable
    if not renew:
        files.update((rel, note) for rel, note in old.items()
                     if note.get("kind") == "source" and source_allowed(rel, normalized_roots, state_name))
        errors.extend(error for error in previous.get("errors", [])
                      if not error["path"].startswith(state_name + "/"))
    for root in normalized_roots if renew else []:
        try:
            for rel, sig in _collect(vault, root, state_name, errors):
                if rel in files:
                    continue
                cached = old.get(rel)
                if cached and cached.get("sig") == sig and cached.get("kind") == "source":
                    files[rel] = cached
                else:
                    try:
                        data, actual = _read(vault, rel)
                        files[rel] = _parse(rel, data, actual)
                    except (OSError, ValueError) as exc:
                        errors.append({"path": rel, "reason": str(exc)[:200]})
        except ValueError:
            errors.append({"path": root, "reason": "invalid source root"})
    for memory in sorted(memories or [], key=lambda row: str(row.get("id", ""))):
        if (rel := _memory_file(memory, state_name)) is None:
            continue
        try:
            data, sig = _read(vault, rel)
            if memory.get("start") and memory["start"] > 1:
                lines = data.decode("utf-8-sig").splitlines()
                start, end = memory["start"], memory.get("end", len(lines))
                if not 1 <= start <= end <= len(lines):
                    raise ValueError("Invalid saved memory range")
                if isinstance(memory.get("text"), str) and "\n".join(lines[start-1:end]) != memory["text"].rstrip("\n"):
                    raise ValueError("Saved memory source differs from its record")
                note = _parse(rel, data, sig, memory)
            else:
                note = _parse(rel, data, sig, memory)
            files[rel] = note
        except (OSError, ValueError) as exc:
            errors.append({"path": rel, "reason": str(exc)[:200]})

    by_stem: dict[str, set[str]] = defaultdict(set)
    alias_notes: dict[str, set[str]] = defaultdict(set)
    posting: dict[str, dict[str, int]] = defaultdict(dict)
    graph: dict[str, dict[tuple[str, str], set[str]]] = defaultdict(lambda: defaultdict(set))
    passages, collections, course_map = {}, defaultdict(set), {}
    ids_by_course: dict[str, set[str]] = defaultdict(set)
    scopes: dict[str, set[str]] = defaultdict(set)

    def course_row(code: str) -> dict:
        return course_map.setdefault(code, {"course": code, "folder_evidence": False,
                                            "explicit_completion": False, "sources": []})

    for file, data in sorted(files.items()):
        file_key = data["canonical"]
        if data["kind"] == "source":
            by_stem[_norm(data["title"])].add(file)
            for alias in data["aliases"]:
                if k := _key(alias):
                    alias_notes[k].add(file)
        if data["kind"] == "source":
            parent = PurePosixPath(file).parent
            for p in [parent, *parent.parents]:
                pkey = "." if str(p) == "." else _key(str(p))
                collections[pkey].add(file)
                for code in _course_keys(str(p)):
                    collections[code].add(file)
        for p in data["passages"]:
            row = {k: x for k, x in p.items() if k != "terms"}
            passages[p["id"]] = row
            if data["kind"] == "memory":
                if isinstance(p.get("memory", {}).get("scope"), str):
                    scopes[_key(p["memory"]["scope"])].add(p["id"])
            else:
                directory = PurePosixPath(file).parent
                for parent in [directory, *directory.parents]:
                    if str(parent) != ".":
                        scopes[_key(str(parent))].add(p["id"])
                        scopes[_key(parent.name)].add(p["id"])
            for k, weight in p["terms"].items():
                posting[k][p["id"]] = weight
            if p["key"] != file_key:
                _edge(graph, file_key, p["key"], "section", [p["id"]])
                # Scoped heading aliases give the caller a genuine key-to-key route.
                heading_key = _key(p["heading"])
                if heading_key and "/" in file_key:
                    scope_key = file_key.rsplit("/", 1)[0] + "/" + heading_key
                    _edge(graph, scope_key, p["key"], "section", [p["id"]])
                    if heading_key in p["terms"] and _words(heading_key):
                        _edge(graph, heading_key, scope_key, "scoped-topic", [p["id"]])

        for code in data["course_folders"]:
            row = course_row(code)
            row["folder_evidence"] = True
            if data["passages"]:
                ids_by_course[code].add(data["passages"][0]["id"])
        for item in data["completion"]:
            row = course_row(item["course"])
            row["explicit_completion"] = True
            ids_by_course[item["course"]].add(item["source"])

    for alias, matches in sorted(alias_notes.items()):
        if len(matches) == 1:
            data = files[next(iter(matches))]
            _edge(graph, alias, data["canonical"], "alias", [p["id"] for p in data["passages"][:1]])

    for file, data in sorted(files.items()):
        for spec in data["links"]:
            if spec["source"] not in passages:
                continue
            found = _link_target(spec, file, files, by_stem, alias_notes)
            if not found:
                # `key:scope/topic` is an explicit key-to-key reference rather
                # than a fuzzy filename guess. It must resolve to an existing key.
                if spec["type"] in TYPED_FIELDS.values() and spec["target"].startswith("key:"):
                    target_key = _key(spec["target"].removeprefix("key:"))
                    if target_key in posting:
                        target_pid = min(posting[target_key],
                                         key=lambda x: (-posting[target_key][x], x))
                        origin = passages[spec["source"]]["key"]
                        _edge(graph, origin, target_key, spec["type"], [spec["source"], target_pid])
                continue
            target, heading = found
            dest = files[target]
            target_rows = [p for p in dest["passages"] if not heading or _key(heading) == _key(p["heading"])]
            if not target_rows:
                continue
            p = target_rows[0]
            origin = passages[spec["source"]]["key"]
            kind = spec["type"]
            to = p["key"] if heading else dest["canonical"]
            evidence = [spec["source"], p["id"]]
            _edge(graph, origin, to, kind, evidence)
            if origin != data["canonical"]:
                _edge(graph, data["canonical"], to, kind, evidence)
            _edge(graph, to, origin, "backlink", evidence)
            if to != p["key"]:
                _edge(graph, p["key"], origin, "backlink", evidence)

    for code, row in course_map.items():
        row["sources"] = sorted(ids_by_course[code])

    def scope_order(pid: str):
        row = passages[pid]
        mem = row.get("memory", {})
        # The ISO timestamp from saved memory is lexicographically sortable.
        # Fallback to file time for older memory records.
        return (bool(mem), mem.get("created_at", ""), files[row["file"]]["sig"][3],
                row["file"], -row["start"])

    return {"version": VERSION, "roots": normalized_roots, "state_name": state_name, "files": files,
            "passages": passages, "postings": posting,
            "graph": {key: [{"from": key, "to": target, "type": kind, "evidence": sorted(evidence)}
                            for (target, kind), evidence in sorted(edges.items())]
                      for key, edges in sorted(graph.items())},
            "collections": {key: sorted(paths) for key, paths in collections.items()},
            "scopes": {key: sorted(ids, key=scope_order, reverse=True)
                       for key, ids in scopes.items() if key},
            "courses": course_map, "errors": errors}


_TOPIC_STOP = set("about explain describe discuss tell details detail more specific topic topics "
                  "learn learned learnt class classes course courses notes note study studied covered "
                  "understand help example examples work works meaning mean".split())


def _variants(word):
    """Conservative English singular/plural matching, not semantic equivalence."""
    result = {word}
    if len(word) >= 4 and word.isalpha():
        if word.endswith("ies") and len(word) > 4:
            result.add(word[:-3] + "y")
        if word.endswith("s") and not word.endswith(("ss", "us", "is")):
            result.add(word[:-1])
        else:
            result.add(word + "s")
    return result


def topic_words(question):
    return [word for word in _words(COURSE.sub(" ", question)) if word not in _TOPIC_STOP]


def course_files(index, code):
    """Use actual course-folder membership, never mentions or memory text."""
    return [file for file in index["collections"].get(code, [])
            if index["files"][file].get("kind") == "source"
            and set(index["files"][file].get("course_folders", [])) == {code}]


def course_collection(index, question, code, collection=None, max_candidates=80):
    """A bounded, course-only overview. An explicit folder can narrow this set."""
    files = course_files(index, code)
    if collection is not None:
        key = _collection_key(index, question, collection)
        allowed = set(index["collections"].get(key, []))
        files = [file for file in files if file in allowed]
    rows = [index["files"][file]["passages"] for file in files]
    ids = [row["id"] for i in range(max(map(len, rows), default=0))
           for passages in rows for row in passages[i:i+1]]
    selected = [dict(index["passages"][pid], branch=[code, index["passages"][pid]["key"]])
                for pid in ids[:max_candidates]]
    represented = {row["file"] for row in selected}
    coverage = _coverage(index, len(ids), len(selected), index.get("errors", []),
                         truncated=len(ids) > len(selected),
                         missing=([code] if not files else
                                  [file for file in files if file not in represented]),
                         files=files, files_selected=len(represented))
    coverage["collection"] = code
    return {"keys": [code], "edges": [], "count": None,
            "candidates": selected, "coverage": coverage}


def course_topic(index, question, code, max_candidates=32):
    """Rank actual indexed term matches inside one known course collection."""
    files = course_files(index, code)
    topics = topic_words(question)
    if not files or not topics:
        return None
    variants = [_variants(word) for word in topics]
    ranked = []
    for file in files:
        for row in index["files"][file]["passages"]:
            terms = row["terms"]
            matches = [max((terms.get(term, 0) for term in forms), default=0)
                       for forms in variants]
            if not any(matches):
                continue
            heading = set(_words(PurePosixPath(file).stem + " " + row["heading"]))
            title_hits = sum(bool(forms & heading) for forms in variants)
            score = sum(bool(x) for x in matches) * 10 + sum(matches) + title_hits * 8
            ranked.append((-score, row["id"]))
    if not ranked:
        return None
    ranked.sort()
    selected = [pid for _, pid in ranked[:max_candidates]]
    passages = index["passages"]
    coverage = _coverage(index, len(ranked), len(selected), index.get("errors", []),
                         truncated=len(ranked) > len(selected))
    coverage["collection"] = code
    return {"keys": [code, *topics], "edges": [], "count": None,
            "candidates": [dict(passages[pid], branch=[code, passages[pid]["key"]])
                           for pid in selected], "coverage": coverage}


def _query_keys(question: str, index: dict) -> list[str]:
    tokens = _words(question)
    pairs = ["-".join(tokens[i:i+n])
             for n in (4, 3, 2) for i in range(len(tokens)-n+1)]
    variants = [form for word in tokens for form in sorted(_variants(word) - {word})]
    proposed = list(dict.fromkeys([_key(question), *sorted(_course_keys(question)), *pairs, *tokens, *variants]))
    return [k for k in proposed if k in index["postings"] or k in index["graph"]][:24]


def _coverage(index: dict, available: int, selected: int, errors: list[dict],
              *, truncated: bool = False, missing: list[str] | None = None, **kwargs) -> dict:
    return {"available": available, "selected": selected, "truncated": truncated,
            "missing": missing or [], "errors": errors, "collection": None, **kwargs}


def _collection_key(index: dict, question: str, explicit: str | None) -> str | None:
    folders = index["collections"]
    if explicit is not None:
        key = "." if explicit.strip() == "." else _key(explicit)
        if key in folders:
            return key
        names = [k for k in folders if k.rsplit("/", 1)[-1] == key]
        return names[0] if len(names) == 1 else None
    for code in sorted(_course_keys(question)):
        if code in folders:
            return code
    tokens = _words(question)
    proposed = [_key(question)]
    proposed += ["-".join(tokens[i:i+n]) for n in (4, 3, 2, 1) for i in range(len(tokens)-n+1)]
    for key in proposed:
        if key in folders and key != ".":
            return key
        names = [k for k in folders if k.rsplit("/", 1)[-1] == key]
        if len(names) == 1:
            return names[0]
    return None


def _scope_bonus(row: dict, scope: tuple[str, ...]) -> float:
    if not scope:
        return 0.0
    memory = row.get("memory", {})
    observed = [row["key"], _key(row["file"])]
    if isinstance(memory.get("scope"), str):
        observed.append(_key(memory["scope"]))
    return 4.0 if any(preferred == candidate or candidate.startswith(preferred + "/") or
                      preferred in candidate.split("/") for candidate in observed
                      for preferred in scope) else 0.0


def retrieve(index: dict, question: str, scope: str | None = None, mode: str = "find",
             collection: str | None = None, max_candidates: int = 80, max_hops: int = 2,
             scope_hint: str | None = None) -> dict:
    """Choose source references deterministically; no vault walking, file reads, or model calls."""
    if mode not in {"find", "collection", "count", "deep"}:
        raise ValueError("Unexpected recall mode")
    max_candidates = min(MAX_CANDIDATES, max(1, int(max_candidates)))
    max_hops = min(6, max(0, int(max_hops)))
    passages, postings, graph = index["passages"], index["postings"], index["graph"]
    keys = _query_keys(question, index)
    errors = index.get("errors", [])
    scope_keys = tuple(dict.fromkeys(_key(x) for x in (scope, scope_hint) if x and _key(x)))
    result = {"candidates": [], "keys": keys, "edges": [], "coverage": None, "count": None}
    if mode == "count":
        courses = [index["courses"][k] for k in sorted(index["courses"])]
        result["count"] = {"taken": sum(x["folder_evidence"] for x in courses),
                                   "completed": sum(x["explicit_completion"] for x in courses),
                                   "courses": courses}
        # Show one representative source per course before filling with repeats.
        ids = list(dict.fromkeys(pid for i in range(max((len(x["sources"]) for x in courses), default=0))
                                 for x in courses for pid in x["sources"][i:i+1]))
        result["candidates"] = [dict(passages[pid], branch=[passages[pid]["key"]])
                                for pid in ids[:max_candidates] if pid in passages]
        result["coverage"] = _coverage(index, len(ids), len(result["candidates"]), errors,
                                       truncated=len(ids) > max_candidates)
        return result

    if mode == "collection":
        k = _collection_key(index, question, collection)
        if k is None:
            result["coverage"] = _coverage(index, 0, 0, errors,
                                           missing=[collection or "No matching collection"])
            return result
        files = index["collections"][k]
        rows = [index["files"][f]["passages"] for f in files]
        ids = [p["id"] for i in range(max(map(len, rows), default=0))
               for notes in rows for p in notes[i:i+1]]
        result["keys"] = [k]
        result["candidates"] = [dict(passages[pid], branch=[k, passages[pid]["key"]]) for pid in ids[:max_candidates]]
        selected_files = {p["file"] for p in result["candidates"]}
        result["coverage"] = _coverage(index, len(ids), len(result["candidates"]), errors,
                                       truncated=len(ids) > max_candidates,
                                       missing=[f for f in files if f not in selected_files],
                                       files=files, files_selected=len(selected_files))
        result["coverage"]["collection"] = k
        return result

    scores: dict[str, float] = defaultdict(float)
    branches: dict[str, list[str]] = {}
    direct_keys: set[str] = set()
    posting_limit = max(64, max_candidates * 4)
    queue: list[tuple[int, int, str, tuple[str, ...]]] = []
    truncated = False
    # A generic status question has no subject noun. In that case the
    # configured CTX scopes supply useful seed references, without a scan.
    subjectless = bool(re.fullmatch(
        r"(?:where did i leave off|what was i working on|what did i (?:decide|last decide)|"
        r"what(?:'s| is) next|(?:what(?:'s| is) the )?status)"
        r"(?: (?:here|on this(?: project)?|for this(?: project)?))?[?.!]*", _norm(question)))
    if subjectless and scope_keys:
        scopes = index.get("scopes", {})
        # Preserve each index's recency ordering but prefer saved memories
        # across both the mapped folder and the raw context slug.
        scoped_ids = list(dict.fromkeys(
            pid for k in scope_keys for pid in scopes.get(k, [])[:posting_limit]))
        scoped_ids = sorted(scoped_ids, key=lambda p: bool(passages[p].get("memory")), reverse=True)
        for rank, pid in enumerate(scoped_ids):
            row = passages[pid]
            memory = row.get("memory", {})
            matching = _key(memory.get("scope") or "") if memory else ""
            label = "ctx:" + (matching if matching in scope_keys else scope_keys[0])
            scores[pid] = (100 if memory else 50) + 1 / (rank + 1)
            branches[pid] = [label, row["key"]]
        result["keys"] = list(dict.fromkeys(["ctx:" + k for k in scope_keys if k in scopes] + keys))
        truncated |= any(len(scopes.get(k, [])) > posting_limit for k in scope_keys)
    for key in keys:
        posting = postings.get(key, {})
        rare = 1.0 + 1.0 / max(1, len(posting)) ** 0.5
        direct_keys.add(key)
        # Sort candidate metadata, not note content. Larger postings are handled
        # independently so a frequent keyword cannot starve the whole query.
        ordered = heapq.nsmallest(posting_limit, posting.items(),
                                  key=lambda item: (-item[1] - _scope_bonus(passages[item[0]], scope_keys), item[0]))
        truncated |= len(posting) > len(ordered)
        for pid, weight in ordered:
            scores[pid] += weight * rare
            branches.setdefault(pid, [key])
        heapq.heappush(queue, (0, 1, key, (key,)))

    best = heapq.nsmallest(min(32, max_candidates), scores,
                            key=lambda pid: (-scores[pid] - _scope_bonus(passages[pid], scope_keys),
                                                 passages[pid]["file"], passages[pid]["start"]))
    for pid in best:
        row = passages[pid]
        key, seed = row["key"], branches[pid][0]
        if key != seed:
            heapq.heappush(queue, (0, 1, key, (seed, key)))
        canonical = index["files"][row["file"]]["canonical"]
        if canonical != key and canonical != seed:
            heapq.heappush(queue, (0, 2, canonical, (seed, canonical)))

    traversed: list[dict] = []
    visited: dict[str, tuple[int, int]] = {}
    seen_edges = set()
    while queue and len(visited) < MAX_KEYS and len(traversed) < MAX_EDGES:
        depth, priority, key, path = heapq.heappop(queue)
        if key in visited and visited[key] <= (depth, priority):
            continue
        visited[key] = (depth, priority)
        if len(path) > 1:
            posting = postings.get(key, {})
            # Seen direct candidates get no repeated bonus from graph routes.
            ordered = heapq.nsmallest(posting_limit, posting.items(),
                                      key=lambda x: (-x[1] - _scope_bonus(passages[x[0]], scope_keys), x[0]))
            truncated |= len(posting) > len(ordered)
            for pid, weight in ordered:
                if pid not in scores:
                    scores[pid] = max(1.0, weight) / (1 + depth)
                    branches[pid] = list(path)
        if depth >= max_hops:
            # The boundary can cut off relevant branches; disclose this.
            truncated |= any(e["to"] not in visited for e in graph.get(key, []))
            continue
        outgoing = graph.get(key, [])
        # Explicit references beat derived section/scope edges.
        typed = {"alias": 0, "wikilink": 1, "markdown": 1, "backlink": 2,
                 "same-thing": 1, "builds-on": 1, "updates": 1, "related": 1,
                 "section": 3, "scoped-topic": 4}
        for edge in heapq.nsmallest(48, outgoing, key=lambda e: (typed.get(e["type"], 9), e["to"], e["type"])):
            dest = edge["to"]
            if dest in path or dest in direct_keys:
                continue
            ident = (key, dest, edge["type"])
            if ident not in seen_edges and len(traversed) < MAX_EDGES:
                seen_edges.add(ident)
                traversed.append(edge)
                heapq.heappush(queue, (depth + 1, typed.get(edge["type"], 9), dest, (*path, dest)))
        truncated |= len(outgoing) > 48

    # Reserve a modest share for genuine graph discoveries on deep recall;
    # otherwise a large number of direct mentions can drown out references.
    ranked = sorted(scores, key=lambda pid: (-scores[pid] - _scope_bonus(passages[pid], scope_keys),
                        passages[pid]["file"], passages[pid]["start"], pid))
    selected = ranked[:max_candidates]
    if mode == "deep":
        hidden = [pid for pid in ranked[max_candidates:] if len(branches[pid]) > 1]
        replace = min(len(hidden), max_candidates // 8)
        if replace:
            selected[-replace:] = hidden[:replace]
    result["candidates"] = [dict(passages[pid], branch=branches[pid]) for pid in selected]
    result["edges"] = traversed
    result["coverage"] = _coverage(index, len(ranked), len(selected), errors,
                                   truncated=truncated or bool(queue) or len(ranked) > len(selected))
    return result

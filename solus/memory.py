"""Deterministic capture of first-person statements into the Solus folder."""

from __future__ import annotations

from datetime import datetime, timezone
from hashlib import sha256
import re
from typing import Any
from unicodedata import normalize
from uuid import uuid4

from .workspace import BoundaryError

LEDGER = "memories.json"
SCHEMA = 1
MAX_TEXT = 4000
_ID = re.compile(r"[0-9a-f]{32}\Z")
_SCOPE = re.compile(r"[a-z0-9][a-z0-9-]{0,95}\Z")
_RULES = (
    ("correction", r"^correction\s*:\s*\S"),
    ("decision", r"^(?:decision\s*:\s*\S|(?:i|we)\s+(?:have\s+)?(?:decided|agree[d]?|settled on)\b|solus\s+(?:should|must|may only|can only)\b)"),
    ("preference", r"^(?:preference\s*:\s*\S|i\s+(?:generally |usually |strongly )?prefer\b|(?:my|our)\s+(?:standing preference|default)\s+is\b)"),
    ("fact", r"^(?:fact\s*:\s*\S|(?:my|our)\s+(?:goal|deadline|project|plan)\s+is\b)"),
    ("event", r"^milestone\s*:\s*\S"),
)
_UNCERTAIN = re.compile(r"\b(?:might|maybe|perhaps|tentatively|not sure|haven't decided|hasn't decided|haven’t decided|hasn’t decided)\b", re.I)
# Optional auto-correction syntax is explicit about the old source and new
# text. Without a target, an ordinary "Correction:" is kept as a statement
# but cannot silently supersede some unrelated record.
_CORRECTION_ID = re.compile(r"^correction\s*\[([0-9a-f]{32})\]\s*:\s*(.+)\Z", re.I | re.S)


def _text(text: str) -> str:
    if not isinstance(text, str):
        raise ValueError("memory text must be a string")
    text = "\n".join(text.strip().splitlines())
    if not text or len(text) > MAX_TEXT or "\x00" in text:
        raise ValueError(f"memory text must contain between 1 and {MAX_TEXT} characters")
    return text


def _scope(scope: str | None) -> str | None:
    if scope is not None and (not isinstance(scope, str) or not _SCOPE.fullmatch(scope)):
        raise ValueError("invalid memory workspace slug")
    return scope


def _digest(text: str) -> str:
    normalized = " ".join(normalize("NFKC", text).casefold().split()).rstrip(".!? ")
    return sha256(normalized.encode("utf-8")).hexdigest()


def _state(store: Any) -> dict:
    state = store.read_json(LEDGER)
    if state is None:
        return {"version": SCHEMA, "entries": {}, "forgotten": [], "pending_unlink": []}
    if (not isinstance(state, dict) or state.get("version") != SCHEMA
            or not isinstance(state.get("entries"), dict)
            or not isinstance(state.get("forgotten"), list)
            or not isinstance(state.get("pending_unlink"), list)):
        raise ValueError("unrecognized memory ledger format")
    return state


def _filename(identifier: str) -> str:
    if not isinstance(identifier, str) or not _ID.fullmatch(identifier):
        raise ValueError("invalid memory ID")
    return f"memory-{identifier}.md"


def _note(row: dict) -> str:
    lines = [
        "# Memory",
        "",
        row["text"],
        "",
        "---",
        f"Recorded: {row['created_at']}",
        f"Type: {row['kind']}",
        "Source: direct user statement",
    ]
    if row["scope"]:
        lines.append(f"Workspace: {row['scope']}")
    return "\n".join(lines) + "\n"


def _view(store: Any, row: dict) -> dict:
    return {
        **row,
        "source": f"{store.root.name}/{_filename(row['id'])}",
        "start": 3,
        "end": 3 + row["text"].count("\n"),
    }


def _cleanup(store: Any, state: dict) -> None:
    """Recover a forget whose source deletion was interrupted."""
    if state["pending_unlink"]:
        for identifier in state["pending_unlink"]:
            store.unlink(_filename(identifier), missing_ok=True)
        state["pending_unlink"] = []
        store.write_json(LEDGER, state)


def maintain(store: Any) -> None:
    """Finish any pending deletion; run under the store lock during scans."""
    _cleanup(store, _state(store))


def _new(text: str, scope: str | None, kind: str, previous: str | None = None) -> dict:
    return {
        "id": uuid4().hex,
        "text": text,
        "scope": scope,
        "kind": kind,
        "created_at": datetime.now(timezone.utc).isoformat(timespec="microseconds"),
        "source_type": "direct-user-statement",
        "status": "active",
        "supersedes": previous,
        "superseded_by": None,
    }


def _commit(store: Any, state: dict, row: dict) -> None:
    filename = _filename(row["id"])
    store.write_text(filename, _note(row))
    state["entries"][row["id"]] = row
    try:
        store.write_json(LEDGER, state)
    except (OSError, ValueError, BoundaryError):
        # An atomic writer can report an error after replacing the ledger.
        # Remove an orphan only if its ledger entry definitely isn't present.
        try:
            if row["id"] not in _state(store)["entries"]:
                store.unlink(filename, missing_ok=True)
        except (OSError, ValueError, BoundaryError):
            pass
        raise


def _kind(text: str) -> str | None:
    if (not any(c.isalnum() for c in text) or text.endswith("?")
            or _UNCERTAIN.search(text)):
        return None
    for kind, pattern in _RULES:
        if re.match(pattern, text, re.I):
            if kind == "preference" and re.search(r"\b(?:today|for now|this time|right now)\b", text, re.I):
                return None
            return kind
    return None


def _candidates(text: str, explicit: bool) -> list[tuple[str, str]]:
    if explicit:
        statement = _text(text)
        return [(statement, _kind(statement) or "explicit")]
    if not isinstance(text, str) or not text.strip():
        return []
    result = []
    # Ignore quoted or fenced examples; only inspect top-level user lines.
    fence = None
    for line in text.splitlines():
        line = line.strip()
        opener = re.match(r"^(`{3,}|~{3,})", line)
        if opener:
            token = opener.group(1)
            if fence is None:
                fence = token
            elif token[0] == fence[0] and len(token) >= len(fence):
                fence = None
            continue
        if fence or line.startswith((">", '"', "'", "“", "‘")):
            continue
        if _CORRECTION_ID.fullmatch(line) and not line.endswith("?"):
            result.append((_text(line), "correction"))
        elif len(line) <= MAX_TEXT and "\x00" not in line and (kind := _kind(line)):
            result.append((line, kind))
    return result


def capture(store: Any, text: str, scope: str | None = None, explicit: bool = False) -> list[dict]:
    """Keep explicit user submissions or statements with a strong rule match.

    Call exclusively with user input, not note text or model output.
    The caller holds the write lock. Duplicate/superseded/forgotten text
    does not create a new row.
    """
    scope = _scope(scope)
    stored = []
    candidates = _candidates(text, explicit)
    if not candidates:
        return stored
    state = _state(store)
    _cleanup(store, state)
    for statement, kind in candidates:
        if (correction := _CORRECTION_ID.fullmatch(statement)):
            identifier, replacement = correction.groups()
            target = state["entries"].get(identifier.lower())
            if target is None or target["status"] != "active":
                continue
            row = correct(store, identifier.lower(), replacement, scope)
            if row["id"] != target["id"]:
                stored.append(row)
            state = _state(store)
            continue
        digest = _digest(statement)
        if (digest in state["forgotten"]
                or any(_digest(row["text"]) == digest and row["scope"] == scope
                       for row in state["entries"].values())):
            continue
        row = _new(statement, scope, kind)
        _commit(store, state, row)
        stored.append(_view(store, row))
    return stored


def records(store: Any) -> list[dict]:
    """Return current and superseded non-forgotten records."""
    return [_view(store, row) for row in sorted(_state(store)["entries"].values(),
                                               key=lambda row: (row["created_at"], row["id"]))]


def active(store: Any) -> list[dict]:
    """Return active records whose original Solus source note still validates."""
    result = []
    for row in records(store):
        if row["status"] != "active":
            continue
        try:
            source = store.read_text(_filename(row["id"]))
        except (OSError, ValueError, BoundaryError):
            # Missing, tampered or unsafe source is stale, not evidence.
            continue
        if source == _note(row):
            result.append(row)
    return result


def correct(store: Any, identifier: str, text: str, scope: str | None = None) -> dict:
    """Supersede the targeted active statement with another direct statement."""
    _filename(identifier)
    statement = _text(text)
    scope = _scope(scope)
    state = _state(store)
    _cleanup(store, state)
    original = state["entries"].get(identifier)
    if original is None or original["status"] != "active":
        raise ValueError("no active memory with that ID")
    scope = original["scope"] if scope is None else scope
    digest = _digest(statement)
    if digest in state["forgotten"]:
        raise ValueError("the replacement matches a previously forgotten memory")
    if digest == _digest(original["text"]) and scope == original["scope"]:
        return _view(store, original)
    replacement = _new(statement, scope, "correction", previous=identifier)
    original["status"] = "superseded"
    original["superseded_by"] = replacement["id"]
    _commit(store, state, replacement)
    return _view(store, replacement)


def forget(store: Any, identifier: str) -> None:
    """Remove a memory and its correction chain, retaining only digests."""
    _filename(identifier)
    state = _state(store)
    formerly_pending = identifier in state["pending_unlink"]
    _cleanup(store, state)
    if identifier not in state["entries"]:
        if formerly_pending:
            return
        raise ValueError("unknown memory ID")
    # Identical statements can be captured in two scopes. Include those
    # copies and their correction chains so no stale copy can revive.
    by_digest = {}
    for key, row in state["entries"].items():
        by_digest.setdefault(_digest(row["text"]), []).append(key)
    related = set()
    digests = set()
    todo = [identifier]
    while todo:
        next_id = todo.pop()
        if next_id in related or next_id not in state["entries"]:
            continue
        related.add(next_id)
        row = state["entries"][next_id]
        todo.extend(ref for ref in (row["supersedes"], row["superseded_by"]) if ref)
        fingerprint = _digest(row["text"])
        if fingerprint not in digests:
            digests.add(fingerprint)
            todo.extend(by_digest[fingerprint])
    for key in related:
        del state["entries"][key]
    state["forgotten"] = sorted(set(state["forgotten"]) | digests)
    state["pending_unlink"] = sorted(related)
    store.write_json(LEDGER, state)
    _cleanup(store, state)

"""Private, atomic conversation storage for the graphical application."""
from __future__ import annotations

from datetime import datetime, timezone
from uuid import uuid4
import re

FILE = "chats.json"
_ID = re.compile(r"[0-9a-f]{32}\Z")
_MAX_CHATS = 500
_MAX_MESSAGES = 2000
_MAX_TEXT = 64000


def now():
    return datetime.now(timezone.utc).isoformat()


def _load(store):
    data = store.read_json(FILE, {"version": 1, "chats": {}})
    if not isinstance(data, dict) or data.get("version") != 1 or not isinstance(data.get("chats"), dict):
        raise ValueError("Unsupported conversation history")
    return data


def _get(data, identifier):
    if not isinstance(identifier, str) or not _ID.fullmatch(identifier):
        raise ValueError("Invalid chat ID")
    if identifier not in data["chats"]:
        raise ValueError("Chat no longer exists")
    return data["chats"][identifier]


def list_chats(store):
    with store.lock():
        rows = _load(store)["chats"].values()
        return sorted(({k: row[k] for k in ("id", "title", "updated")} for row in rows),
                      key=lambda row: (row["updated"], row["id"]), reverse=True)


def get_chat(store, identifier):
    with store.lock():
        return _get(_load(store), identifier)


def create_chat(store):
    with store.lock():
        data = _load(store)
        if len(data["chats"]) >= _MAX_CHATS:
            raise ValueError("Chat limit reached; delete an unused conversation first")
        identifier = uuid4().hex
        data["chats"][identifier] = {"id": identifier, "title": "New chat",
                                      "updated": now(), "messages": [], "context": {}}
        store.write_json(FILE, data)
        return identifier


def delete_chat(store, identifier):
    with store.lock():
        data = _load(store)
        _get(data, identifier)
        del data["chats"][identifier]
        store.write_json(FILE, data)


def rename_chat(store, identifier, title):
    title = " ".join(title.split())[:100]
    if not title:
        raise ValueError("Enter a title")
    with store.lock():
        data = _load(store)
        row = _get(data, identifier)
        row["title"] = title
        store.write_json(FILE, data)


def append_user(store, identifier, text):
    if not isinstance(text, str) or not 1 <= len(text) <= 4000:
        raise ValueError("Enter a message of 1–4000 characters")
    with store.lock():
        data = _load(store)
        row = _get(data, identifier)
        if len(row["messages"]) > _MAX_MESSAGES - 2:
            raise ValueError("Conversation limit reached; start a new chat")
        # Reserve the response slot before starting model inference.
        turn = uuid4().hex
        row["messages"].append({"role": "user", "text": text, "turn": turn})
        if row["title"] == "New chat":
            row["title"] = " ".join(text.split())[:65] or "New chat"
        row["updated"] = now()
        store.write_json(FILE, data)
        return turn


def append_reply(store, identifier, turn, text, details="", context=None):
    if not isinstance(text, str) or not isinstance(details, str):
        raise ValueError("Invalid reply")
    with store.lock():
        data = _load(store)
        row = _get(data, identifier)
        if not row["messages"] or row["messages"][-1].get("turn") != turn or row["messages"][-1]["role"] != "user":
            raise ValueError("Chat changed while generating a reply")
        def bounded(value):
            return value if len(value) <= _MAX_TEXT else value[:_MAX_TEXT] + "\n[Display truncated]"
        row["messages"].append({"role": "assistant", "text": bounded(text),
                                "details": bounded(details), "turn": turn})
        row["context"] = context or {}
        row["updated"] = now()
        store.write_json(FILE, data)

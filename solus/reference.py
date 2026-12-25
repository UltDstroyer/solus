"""Read a short-lived VS Code topic and select verified Obsidian excerpts."""
import os
from pathlib import Path
import stat
import time

from . import index

TOPICS = {
    "rust": ("Rust", "Rust", "book/"),
    "trees": ("Binary trees", "binary tree", "book/ch15-01-box.html"),
    "borrowing": ("References and borrowing", "borrowing", "book/ch04-02-references-and-borrowing.html"),
    "E0382": ("E0382 · Use after move", "ownership", "error_codes/E0382.html"),
    "E0502": ("E0502 · Conflicting borrows", "borrowing", "error_codes/E0502.html"),
}


def signal():
    folder = Path(os.environ.get("XDG_RUNTIME_DIR", ""))
    if not folder.is_absolute():
        return None
    try:
        fd = os.open(folder / "solus-reference", os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        try:
            info = os.fstat(fd)
            if (not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid()
                    or info.st_mode & 0o077 or not 0 <= time.time() - info.st_mtime < 10):
                return None
            token = os.read(fd, 32).decode("ascii")
            return token if token in TOPICS else None
        finally:
            os.close(fd)
    except (OSError, UnicodeError):
        return None


def excerpts(store, roots, topic):
    data = store.read_json("recall-index.json")
    if not isinstance(data, dict) or data.get("version") != index.VERSION:
        return "Refresh the Solus index to see notes."
    result = index.retrieve(data, TOPICS[topic][1])
    blocks = []
    for row in result["candidates"][:12]:
        if not index.source_allowed(row["file"], roots, store.state_name):
            continue
        try:
            passage = index.read_passage(store.vault, row)
        except (ValueError, OSError):
            continue
        blocks.append(f'{row["file"]} · line {row["start"]}\n{passage[:1200]}')
        if len(blocks) == 3:
            break
    return "\n\n".join(blocks) or "No matching verified notes. Refresh the index if your notes changed."


class Selection:
    def __init__(self):
        self.current = None
        self.pinned = False

    def update(self, topic):
        if self.pinned or self.current == topic:
            return False
        self.current = topic
        return True

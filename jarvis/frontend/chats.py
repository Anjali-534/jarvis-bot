"""Past chats for the chat window's sidebar: one JSON file per chat in DATA_DIR/chats (local only).

    store = Chats()
    store.current()                       # the chat being written to (made on first use)
    store.add("user" | "jarvis", text, source="web" | "voice", files=[...])
    store.new(), store.open(id), store.list(), store.load(id), store.clear()

Typed and spoken turns both land in the current chat, as they share one conversation with the AI.
"""
import json
import re
import secrets
import threading
import time

import config

TITLE_CHARS = 48
KEEP_MESSAGES = 2000   # per chat
_ID = re.compile(r"^[0-9a-f]{12}$")


def folder():
    return config.DATA_DIR / "chats"


class Chats:
    def __init__(self):
        self._lock = threading.Lock()
        self._current = None

    # ------------------------------------------------------------ files
    def _path(self, chat_id):
        if not _ID.match(chat_id or ""):
            raise KeyError(chat_id)
        return folder() / f"{chat_id}.json"

    def load(self, chat_id):
        """The chat, or None."""
        try:
            return json.loads(self._path(chat_id).read_text(encoding="utf-8"))
        except (KeyError, OSError, ValueError):
            return None

    def _save(self, chat):
        folder().mkdir(parents=True, exist_ok=True)
        target = self._path(chat["id"])
        temp = target.with_suffix(".tmp")
        temp.write_text(json.dumps(chat, ensure_ascii=False), encoding="utf-8")
        temp.replace(target)

    # ------------------------------------------------------------ the current chat
    def _blank(self):
        now = time.time()
        return {"id": secrets.token_hex(6), "title": "", "created": now, "updated": now, "messages": []}

    def current(self):
        with self._lock:
            if self._current is None:
                self._current = self._blank()
            return self._current

    def new(self):
        """Start a fresh chat (the old one stays in the sidebar if it had messages)."""
        with self._lock:
            self._current = self._blank()
            return self._current

    def open(self, chat_id):
        """Make a past chat the current one again. Returns it, or None."""
        chat = self.load(chat_id)
        if chat is not None:
            with self._lock:
                self._current = chat
        return chat

    def add(self, role, text, source="web", files=None):
        """Append a message to the current chat and save it. Returns the message."""
        message = {"role": role, "text": text, "source": source, "at": time.time()}
        if files:
            message["files"] = [{"id": f["id"], "name": f["name"], "kind": f["kind"]} for f in files]
        with self._lock:
            chat = self._current = self._current or self._blank()
            chat["messages"].append(message)
            del chat["messages"][:-KEEP_MESSAGES]
            chat["updated"] = message["at"]
            if not chat["title"] and role == "user" and text.strip():
                title = re.sub(r"\s+", " ", text.strip())
                chat["title"] = title if len(title) <= TITLE_CHARS else title[:TITLE_CHARS].rsplit(" ", 1)[0] + "..."
            self._save(chat)
        return message

    # ------------------------------------------------------------ the sidebar
    def list(self):
        """[{id, title, updated, count}], newest first."""
        if not folder().exists():
            return []
        out = []
        for path in folder().glob("*.json"):
            chat = self.load(path.stem)
            if chat and chat.get("messages"):
                out.append({"id": chat["id"], "title": chat.get("title") or "Voice chat",
                            "updated": chat.get("updated", 0), "count": len(chat["messages"])})
        return sorted(out, key=lambda c: -c["updated"])

    def delete(self, chat_id):
        try:
            self._path(chat_id).unlink()
        except (KeyError, OSError):
            return False
        with self._lock:
            if self._current and self._current["id"] == chat_id:
                self._current = None
        return True

    def clear(self):
        """Delete every saved chat."""
        count = 0
        for path in folder().glob("*.json") if folder().exists() else []:
            try:
                path.unlink()
                count += 1
            except OSError:
                pass
        with self._lock:
            self._current = None
        return count

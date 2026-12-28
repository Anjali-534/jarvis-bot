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

    def add(self, role, text, source="web", files=None, **extra):
        """Append a message to the current chat and save it. Returns the message. extra: md (Markdown), about (the
        files a follow-up is about)."""
        message = {"id": secrets.token_hex(4), "role": role, "text": str(text), "source": source, "at": time.time()}
        message.update({k: v for k, v in extra.items() if v})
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

    def tag(self, ids, skill, stopped=False, did=False):
        """Remember which skill gave these replies (only chat replies can be regenerated). stopped: the last one was
        cut off by the user. did: the turn changed something (a message sent, a file moved)."""
        with self._lock:
            chat = self._current
            found = [m for m in (chat or {}).get("messages", ())[-40:] if m.get("id") in ids]
            for message in found:
                message["skill"] = skill
                if did:
                    message["did"] = True
            if found and stopped:
                found[-1]["stopped"] = True
            if found:
                self._save(chat)

    def drop_last_reply(self):
        """Take Jarvis's replies after the last message of the user's out of the current chat (it's being written
        again). Returns (the user's message, the replies), or (None, [])."""
        with self._lock:
            messages = (self._current or {}).get("messages", [])
            last = next((i for i in range(len(messages) - 1, -1, -1) if messages[i]["role"] == "user"), None)
            if last is None:
                return None, []
            replies = messages[last + 1:]
            del messages[last + 1:]
            self._save(self._current)
            return messages[last], replies

    def drop_last_exchange(self):
        """Take the user's last message and the replies to it out of the current chat (it was edited)."""
        with self._lock:
            messages = (self._current or {}).get("messages", [])
            last = next((i for i in range(len(messages) - 1, -1, -1) if messages[i]["role"] == "user"), None)
            if last is None:
                return
            if last == 0:
                self._current["title"] = ""  # the edited message names the chat
            del messages[last:]
            self._save(self._current)

    def last_exchange(self):
        """(the user's last message, Jarvis's replies to it) in the current chat."""
        with self._lock:
            messages = (self._current or {}).get("messages", [])
            last = next((i for i in range(len(messages) - 1, -1, -1) if messages[i]["role"] == "user"), None)
            return (None, []) if last is None else (messages[last], messages[last + 1:])

    def pin(self, chat_id, on):
        with self._lock:
            chat = self._current if self._current and self._current["id"] == chat_id else self.load(chat_id)
            if chat is None or not chat.get("messages"):
                return False
            chat["pinned"] = bool(on)
            self._save(chat)
        return True

    # ------------------------------------------------------------ the sidebar
    def list(self, query=""):
        """[{id, title, updated, count, pinned, found}], pinned first, then newest. query: only chats with every word
        of it in the title or a message (found: that message's text around it)."""
        words = query.lower().split()
        if not folder().exists():
            return []
        out = []
        for path in folder().glob("*.json"):
            chat = self.load(path.stem)
            if not chat or not chat.get("messages"):
                continue
            found = ""
            if words:
                title = (chat.get("title") or "").lower()
                hit = next((m["text"] for m in reversed(chat["messages"])
                            if all(w in m["text"].lower() for w in words)), None)
                if hit is None and not all(w in title for w in words):
                    continue
                if hit:
                    at = max(0, hit.lower().find(words[0]) - 24)
                    found = ("..." if at else "") + re.sub(r"\s+", " ", hit[at:at + 90])
            out.append({"id": chat["id"], "title": chat.get("title") or "Voice chat", "found": found,
                        "updated": chat.get("updated", 0), "count": len(chat["messages"]),
                        "pinned": bool(chat.get("pinned"))})
        return sorted(out, key=lambda c: (not c["pinned"], -c["updated"]))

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

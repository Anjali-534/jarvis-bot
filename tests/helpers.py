"""Shared test helpers."""
from jarvis.router import Context


class FakeVoice:
    text_mode = False

    def __init__(self, answers=None, stop_when_empty=False):
        self.said = []
        self.answers = list(answers or [])
        self.stop_when_empty = stop_when_empty  # main-loop tests: Ctrl+C instead of looping forever

    def speak(self, text, wait=True):
        self.said.append(text)

    def listen(self, timeout=8, phrase_time_limit=12):
        if not self.answers and self.stop_when_empty:
            raise KeyboardInterrupt
        return self.answers.pop(0) if self.answers else ""

    @property
    def last(self):
        return self.said[-1] if self.said else ""


def make_ctx(answers=None):
    return Context(FakeVoice(answers))


class StreamResponse:
    """A fake streaming HTTP response: server-sent events, or an error with a body."""

    def __init__(self, events=(), status_code=200, text=""):
        self.status_code, self.text, self.encoding = status_code, text, None
        self._lines = [f"data: {e}" if isinstance(e, str) else "data: " + __import__("json").dumps(e) for e in events]

    def iter_lines(self, decode_unicode=False):
        for line in self._lines:
            yield line
            yield ""


def openai_stream(text, size=7):
    """An OpenAI-style stream that delivers `text` in small chunks, ending with [DONE]."""
    events = [{"choices": [{"delta": {"role": "assistant"}}]}]
    events += [{"choices": [{"delta": {"content": text[i:i + size]}}]} for i in range(0, len(text), size)]
    return StreamResponse(events + ["[DONE]"])


def gemini_stream(text, size=12, finish="STOP"):
    events = [{"candidates": [{"content": {"role": "model", "parts": [{"text": text[i:i + size]}]}}]}
              for i in range(0, len(text), size)]
    events.append({"candidates": [{"content": {"parts": []}, "finishReason": finish}], "usageMetadata": {}})
    return StreamResponse(events)


class FakeWhatsApp:
    """A logged-in WhatsApp Desktop session with the real Session's API (nothing on the desktop is touched).

    results: what a search shows (a list for any name, or {name: [titles]}); echo: whether a sent message shows up
    in the chat; draft_shows: what the message box reads back (default: what was pasted); number: what number()
    returns; busy: raise wa_desktop.Busy at this step ("paste" | "send"), as when the user takes the laptop."""

    def __init__(self, results=(), echo=True, draft_shows=None, incoming=(), number=None, busy=None):
        self.results = results if isinstance(results, dict) else list(results)
        self.echo, self.draft_shows, self.phone, self.busy = echo, draft_shows, number, busy
        self.log, self.typed, self.chat, self.sent, self._found = [], "", None, [], []
        self.incoming = list(incoming)

    def _check(self, step):
        if self.busy == step:
            from jarvis import wa_desktop

            self.busy = None  # once: a retry goes through
            raise wa_desktop.Busy("another window is in front")

    def search(self, name):
        self.log.append(("search", name))
        self._found = list(self.results.get(name, []) if isinstance(self.results, dict) else self.results)
        return self._found

    def open(self, index):
        self.chat = self._found[index]
        self.log.append(("open", self.chat))
        return self.chat

    def open_self(self):
        self.chat = "Me (You)"
        self.log.append(("open", "Message yourself"))
        return self.chat

    def open_number(self, number, name=""):
        self.chat = name.title() if name else number
        self.log.append(("number", number))
        return self.chat

    def number(self):
        return self.phone

    def paste_message(self, text):
        self._check("paste")
        self.typed = text
        self.log.append(("paste", text))

    def draft(self):
        return self.typed if self.draft_shows is None else self.draft_shows

    def clear_draft(self):
        self.typed = ""
        self.log.append(("clear",))
        return True

    def send(self):
        self._check("send")
        self.log.append(("enter",))
        if self.echo:
            self.sent.append(self.typed)

    def sent_ok(self, text, any_direction=False):
        from jarvis import wa_desktop

        mine = [t for d, t in self.messages() if any_direction or d == "out"]
        if mine and wa_desktop.shows(text, mine[-1]):
            return True, None
        return False, "not the last message" if mine else "no message"

    def messages(self):
        return [("in", t) for t in self.incoming] + [("out", t) for t in self.sent]

    def call(self, video=False):
        self.log.append(("call", "video" if video else "voice"))

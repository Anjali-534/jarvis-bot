"""The chat window by itself, to look at it or drive it with a browser: temp data folder, fake voice, a slow fake AI
on this PC, no keychain, nothing sent anywhere. Ends by itself.

    python scripts/demo_window.py <repo folder> <where to write {url, pid, data}> <seconds>

scripts/stop_button_check.mjs drives it: the box stays usable while Jarvis is busy, and Stop, Esc, a new message,
editing and "Regenerate" work."""
import json
import os
import sys
import tempfile
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

repo = sys.argv[1]
os.chdir(repo)
sys.path[:0] = [repo, str(Path(repo) / "tests")]
tmp = Path(tempfile.mkdtemp(prefix="jarvis-demo-"))
os.environ.update(JARVIS_TESTING="1", JARVIS_NO_VAULT="1", JARVIS_HOME=str(tmp))
import config  # noqa: E402

config.DATA_DIR = config.LOCAL_DIR = tmp
from helpers import FakeVoice  # noqa: E402
from jarvis import http, settings_store, vault  # noqa: E402

store = {}
vault.get = lambda name, *a, **k: store.get(name)
vault.set = lambda name, value, *a, **k: store.update({name: value})
vault.delete = lambda name, *a, **k: store.pop(name, None)
assert config.DATA_DIR == tmp
config.AI_API_KEY, config.AI_PROVIDER, config.AI_BASE_URL = "demo", "openai", "http://127.0.0.1:9/v1"
config.AI_MODEL, config.GEMINI_API_KEY, config.UPLOAD_SEND = "demo", "", "ask"
config.USER_NAME = config.NICKNAME = "Meera"


class SlowAI(BaseHTTPRequestHandler):
    """"long ...": a sentence every 0.7 s for a minute. Anything else: one sentence at once."""

    def log_message(self, *args):
        pass

    def do_POST(self):
        asked = str(json.loads(self.rfile.read(int(self.headers["Content-Length"])))["messages"][-1]["content"])
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.end_headers()
        try:
            for i in range(80 if "long" in asked else 1):
                text = f"Sentence number {i + 1} of the long answer. " if "long" in asked else "Here is a quick answer."
                self.wfile.write(b"data: " + json.dumps({"choices": [{"delta": {"content": text}}]}).encode() + b"\n\n")
                self.wfile.flush()
                if "long" in asked:
                    time.sleep(0.7)
            self.wfile.write(b"data: [DONE]\n\n")
        except OSError:
            print("the AI connection was closed by Jarvis", flush=True)


ai_server = ThreadingHTTPServer(("127.0.0.1", 0), SlowAI)
ai_server.daemon_threads = True
threading.Thread(target=ai_server.serve_forever, daemon=True).start()
config.AI_BASE_URL = f"http://127.0.0.1:{ai_server.server_port}/v1"
http.post_json = lambda *a, **k: (_ for _ in ()).throw(ConnectionError("demo"))
http.get_json = lambda *a, **k: {"data": []}
import jarvis.skills  # noqa: E402,F401
from jarvis import router, turns  # noqa: E402
from jarvis.frontend import bridge as bridge_mod, server  # noqa: E402


class Voice(FakeVoice):
    until = 0

    def speak(self, text, wait=True):
        self.said.append(text)
        self.until = time.monotonic() + 1.2

    def is_speaking(self):
        return time.monotonic() < self.until

    def stop_speaking(self):
        self.until = 0


class Assistant:
    LISTENING, IN_CONVERSATION, WAITING, SLEEPING, MUTED, MIC_PROBLEM = "l", "c", "w", "s", "m", "p"
    status, conversation = "w", False

    def _hear(self, words):
        self.status = "l"

        def run():
            text = ""
            for word in words.split():
                text = f"{text} {word}".strip()
                chat.publish({"type": "partial", "text": text})
                for level in (.3, .8, .5):
                    chat.publish({"type": "level", "value": level})
                    time.sleep(.12)
            chat.publish({"type": "level", "value": 0})
            router.handle(ctx, words)
            self.status = "c" if self.conversation else "w"

        threading.Thread(target=run, daemon=True).start()

    def wake(self, chime=True):
        turns.control(ctx.state).cancel("the mic button")
        self._hear("what time is it")

    def hold(self, down):
        self.status = "l" if down else "w"

    def start_conversation(self):
        self.conversation = True

    def end_conversation(self, why=""):
        self.conversation, self.status = False, "w"

    def cancel_listening(self):
        self.status = "w"

    def run_command(self, text):
        self._hear(text)


ctx = router.Context(Voice())
ctx.state["assistant"] = Assistant()
chat = bridge_mod.Bridge(ctx)
httpd, url = server.serve(chat, port=0)
Path(sys.argv[2]).write_text(json.dumps({"url": url, "pid": os.getpid(), "data": str(tmp)}), encoding="utf-8")
print(url, flush=True)
time.sleep(float(sys.argv[3]))
httpd.shutdown()

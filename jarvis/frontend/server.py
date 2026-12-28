"""The chat window's local web server: 127.0.0.1 only, never reachable from the network.

Started with Jarvis (a startup hook, like the Telegram remote), on FRONTEND_PORT (another free port if that one
is taken). Python's own http.server: nothing extra to install or bundle.

Safety:
* It listens on 127.0.0.1 only.
* Every API call needs this launch's random token (in the window's address), so another program or a web page
  can't use it, and the Host / Origin headers must be this server's own (no DNS-rebinding tricks).
* It serves only the files in jarvis/frontend/static and the API: never keys, settings or data files.
* Strict Content-Security-Policy: the page loads nothing from the internet.

    server.start(ctx)        # run_startup does this
    server.open_window()     # Edge (or Chrome) as an app window, else the default browser
"""
import json
import logging
import mimetypes
import os
import re
import secrets
import shutil
import subprocess
import threading
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, unquote, urlsplit

import config
from jarvis.frontend import uploads
from jarvis.frontend.bridge import Bridge
from jarvis.router import on_startup

log = logging.getLogger(__name__)

STATIC = Path(__file__).resolve().parent / "static"
URL_FILE = "frontend.json"     # in LOCAL_DIR: the running window's address, for "--chat" from a second launch
HEADERS = {
    "Content-Security-Policy": "default-src 'self'; img-src 'self' blob: data:; style-src 'self'; font-src 'self'; "
                               "script-src 'self'; connect-src 'self'; object-src 'none'; base-uri 'none'; "
                               "frame-ancestors 'none'; form-action 'none'",
    "X-Content-Type-Options": "nosniff",
    "Referrer-Policy": "no-referrer",
    "X-Frame-Options": "DENY",
    "Cross-Origin-Resource-Policy": "same-origin",
}
_server = {"httpd": None, "bridge": None, "token": None, "url": None}


class Handler(BaseHTTPRequestHandler):
    server_version = "Jarvis"
    sys_version = ""
    protocol_version = "HTTP/1.1"

    # ------------------------------------------------------------ plumbing
    def log_message(self, fmt, *args):  # quiet: no request lines in the log
        log.debug("[chat-server] " + fmt, *args)

    @property
    def bridge(self):
        return self.server.bridge

    def _send(self, status, body=b"", content_type="application/json", extra=None):
        if isinstance(body, (dict, list)):
            body = json.dumps(body).encode("utf-8")
        elif isinstance(body, str):
            body = body.encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        for name, value in {**HEADERS, **(extra or {})}.items():
            self.send_header(name, value)
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def _json(self, status, data):
        self._send(status, data)

    def _origin_ok(self):
        port = self.server.server_address[1]
        hosts = {f"127.0.0.1:{port}", f"localhost:{port}"}
        if (self.headers.get("Host") or "") not in hosts:
            return False
        origin = self.headers.get("Origin")
        return origin is None or origin in {f"http://{h}" for h in hosts}

    def _token_ok(self, query):
        given = self.headers.get("X-Jarvis-Token") or (query.get("t") or [""])[0]
        return bool(given) and secrets.compare_digest(given, self.server.token)

    @property
    def panel(self):
        if self.server.panel is None:
            from jarvis.frontend.settings_panel import Panel

            self.server.panel = Panel(self.bridge.publish)
        return self.server.panel

    def _body(self, limit=1024 * 1024):
        length = int(self.headers.get("Content-Length") or 0)
        if length > limit:
            raise ValueError("too big")
        return self.rfile.read(length) if length else b""

    def _json_body(self):
        try:
            data = json.loads(self._body() or b"{}")
        except ValueError:
            return {}
        return data if isinstance(data, dict) else {}

    # ------------------------------------------------------------ requests
    def do_GET(self):
        self._route("GET")

    def do_HEAD(self):
        self._route("GET")

    def do_POST(self):
        self._route("POST")

    def do_DELETE(self):
        self._route("DELETE")

    def _route(self, method):
        if not self._origin_ok():
            return self._json(403, {"error": "forbidden"})
        parts = urlsplit(self.path)
        path, query = unquote(parts.path), parse_qs(parts.query)
        if not path.startswith("/api/"):
            if method != "GET":
                return self._json(405, {"error": "method not allowed"})
            return self._static(path)
        if not self._token_ok(query):
            return self._json(401, {"error": "Open the chat from the Jarvis tray menu (the link has expired)."})
        try:
            return self._api(method, path, query)
        except (BrokenPipeError, ConnectionResetError):
            return None
        except ValueError as exc:
            return self._json(413 if "too big" in str(exc) else 400, {"error": str(exc)})
        except Exception:
            log.exception("[chat-server] %s %s failed", method, path)
            return self._json(500, {"error": "Something went wrong. See the Jarvis log."})

    def _static(self, path):
        name = "index.html" if path in ("/", "/index.html") else path.removeprefix("/static/")
        target = (STATIC / name).resolve()
        if path != "/" and not path.startswith("/static/") and path != "/index.html":
            return self._json(404, {"error": "not found"})
        if STATIC.resolve() not in target.parents or not target.is_file():
            return self._json(404, {"error": "not found"})
        kind = mimetypes.guess_type(target.name)[0] or "application/octet-stream"
        if target.suffix == ".js":
            kind = "text/javascript"
        if kind.startswith("text/"):
            kind += "; charset=utf-8"
        cache = {"Cache-Control": "no-cache"}
        return self._send(200, target.read_bytes(), kind, cache)

    def _api(self, method, path, query):
        bridge = self.bridge
        route = (method, path)
        if route == ("GET", "/api/state"):
            return self._json(200, {"state": bridge.current_state(), "settings": bridge.settings(),
                                    "chat": bridge.chats.current(), "uploads": [uploads.public(m) for m in
                                                                                 uploads.all_files()]})
        if route == ("GET", "/api/events"):
            return self._events()
        if route == ("POST", "/api/chat"):
            data = self._json_body()
            files = [f for f in data.get("files") or [] if isinstance(f, str)][:10]
            waiting = bridge.needs_consent(files) if not bridge._answering() else []
            if waiting:
                return self._json(409, {"needs_consent": waiting})
            result = bridge.submit(str(data.get("text") or "")[:4000], files, followup=bool(data.get("followup")),
                                   edit=bool(data.get("edit")))  # the answer comes through /api/events
            return self._json(400 if "error" in result else 200, result)
        if route == ("POST", "/api/upload"):
            return self._upload()
        if route == ("GET", "/api/uploads"):
            return self._json(200, [uploads.public(m) for m in uploads.all_files()])
        if route == ("DELETE", "/api/uploads"):
            return self._json(200, {"deleted": uploads.delete_all()})
        match = re.fullmatch(r"/api/uploads/([0-9a-f]{16})(/consent|/raw)?", path)
        if match:
            return self._one_upload(method, match.group(1), match.group(2))
        if route == ("GET", "/api/settings"):
            return self._json(200, bridge.settings())
        if route == ("POST", "/api/settings"):
            return self._json(200, bridge.update_settings(self._json_body()))
        if route == ("POST", "/api/mic"):
            action = self._json_body().get("action")
            run = {"hold": lambda: bridge.hold(True), "release": lambda: bridge.hold(False),
                   "voice_chat": lambda: bridge.voice_chat(True), "end": lambda: bridge.voice_chat(False)}
            ok = run.get(action, bridge.mic)()
            return self._json(200 if ok else 409, {"ok": bridge.assistant is not None})
        if route == ("POST", "/api/stop"):
            bridge.stop()
            return self._json(200, {"ok": True})
        if route == ("POST", "/api/speak"):
            ok = bridge.speak_again(str(self._json_body().get("text") or ""))
            return self._json(200 if ok else 409, {"ok": ok} if ok else {"error": "There's no voice to say it with."})
        if route == ("POST", "/api/regenerate"):
            result = bridge.regenerate(wait=False)
            return self._json(400 if "error" in result else 200, result)
        if route == ("POST", "/api/run"):
            if bridge.run_by_voice(str(self._json_body().get("text") or "")[:200]):
                return self._json(200, {"ok": True})
            return self._json(409, {"error": "That needs the microphone, and it isn't free right now."})
        if route == ("GET", "/api/apps"):
            return self._json(200, {"apps": bridge.apps()})
        if route == ("GET", "/api/characters"):
            return self._json(200, {"characters": bridge.characters()})
        if path.startswith("/api/panel"):
            return self._panel(route, query)
        if route == ("POST", "/api/voice"):
            bridge.set_voice(bool(self._json_body().get("on")))
            return self._json(200, {"voice": bridge.voice_on})
        if route == ("GET", "/api/chats"):
            return self._json(200, {"chats": bridge.chats.list((query.get("q") or [""])[0][:100]), "current": bridge.chats.current()["id"]})
        if route == ("POST", "/api/chats/new"):
            return self._json(200, bridge.new_chat())
        if route == ("DELETE", "/api/chats"):
            return self._json(200, {"deleted": bridge.clear_history()})
        match = re.fullmatch(r"/api/chats/([0-9a-f]{12})/pin", path)
        if match and method == "POST":
            done = bridge.chats.pin(match.group(1), self._json_body().get("on"))
            return self._json(200 if done else 404, {"ok": done})
        match = re.fullmatch(r"/api/chats/([0-9a-f]{12})(/open)?", path)
        if match:
            if method == "GET":
                chat = bridge.chats.load(match.group(1))
            elif method == "POST" and match.group(2):
                chat = bridge.open_chat(match.group(1))
            elif method == "DELETE":
                return self._json(200, bridge.delete_chat(match.group(1)))
            else:
                chat = None
            return self._json(200, chat) if chat else self._json(404, {"error": "No such chat."})
        return self._json(404, {"error": "not found"})

    def _panel(self, route, query):
        """Settings inside the window (jarvis.frontend.settings_panel)."""
        from jarvis import profile

        if route == ("GET", "/api/panel"):
            tab = self.panel.tab((query.get("tab") or ["profile"])[0]) or self.panel.tab("profile")
            return self._json(200, {"tabs": self.panel.titles(), "tab": tab})
        if route == ("POST", "/api/panel/save"):
            data = self._json_body()
            result = self.panel.save(str(data.get("tab") or ""), data.get("values"))
            if "errors" not in result:
                self.bridge.publish({"type": "settings"})
            return self._json(400 if "errors" in result else 200, result)
        if route == ("POST", "/api/panel/action"):
            data = self._json_body()
            return self._json(200, self.panel.action(str(data.get("name") or ""), data.get("args")))
        if route == ("GET", "/api/panel/photo"):
            if not profile.photo_path().exists():
                return self._json(404, {"error": "No photo."})
            return self._send(200, profile.photo_path().read_bytes(), "image/png")
        if route == ("POST", "/api/panel/photo"):
            import tempfile

            data = self._body(profile.PHOTO_MAX_BYTES)
            with tempfile.TemporaryDirectory(prefix="jarvis-photo-") as folder:
                picked = Path(folder) / "photo"
                picked.write_bytes(data)
                try:
                    profile.save_photo(picked)
                except profile.ProfileError as exc:
                    return self._json(415, {"error": str(exc)})
            return self._json(200, {"ok": True})
        if route == ("DELETE", "/api/panel/photo"):
            profile.remove_photo()
            return self._json(200, {"ok": True})
        return self._json(404, {"error": "not found"})

    def _upload(self):
        name = unquote(self.headers.get("X-File-Name") or "")
        length = int(self.headers.get("Content-Length") or 0)
        if length > uploads.MAX_BYTES:
            self.close_connection = True  # don't read 100 MB just to refuse it
            limit = uploads.MAX_BYTES // uploads.MB
            return self._json(413, {"error": f"That file is too big (the limit is {limit} MB)."})
        data = self._body(uploads.MAX_BYTES)
        try:
            meta = uploads.save(name, data)
        except uploads.Rejected as exc:
            return self._json(415, {"error": str(exc)})
        return self._json(200, uploads.public(meta))

    def _one_upload(self, method, file_id, action):
        meta = uploads.get(file_id)
        if meta is None:
            return self._json(404, {"error": "That file isn't here any more."})
        if method == "DELETE" and not action:
            return self._json(200, {"deleted": uploads.delete(file_id)})
        if method == "POST" and action == "/consent":
            data = self._json_body()
            meta = uploads.set_consent(file_id, bool(data.get("allow")))
            if data.get("always") and data.get("allow"):
                self.bridge.update_settings({"upload_send": "always"})
            return self._json(200, uploads.public(meta))
        if method == "GET" and action == "/raw" and meta["kind"] == "image":
            return self._send(200, uploads.path_of(meta).read_bytes(), meta["mime"])
        return self._json(405, {"error": "method not allowed"})

    def _events(self):
        """Server-sent events: what's said, state changes. One line of JSON per event."""
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream; charset=utf-8")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Connection", "keep-alive")
        for name, value in HEADERS.items():
            self.send_header(name, value)
        self.end_headers()
        self.close_connection = True
        q = self.bridge.subscribe()
        try:
            self.wfile.write(b"retry: 1500\n\n")
            self.wfile.flush()
            while not self.server.stopping.is_set():
                try:
                    event = q.get(timeout=15)
                    line = f"data: {json.dumps(event, ensure_ascii=False)}\n\n"
                except Exception:
                    line = ": keep-alive\n\n"
                self.wfile.write(line.encode("utf-8"))
                self.wfile.flush()
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError, OSError):
            pass
        finally:
            self.bridge.unsubscribe(q)


class ChatServer(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = False  # Windows: True would let two servers share the port

    def __init__(self, bridge, token, port):
        self.bridge, self.token, self.stopping, self.panel = bridge, token, threading.Event(), None
        try:
            super().__init__(("127.0.0.1", port), Handler)
        except OSError:
            if not port:
                raise
            log.info("[chat] port %s is taken; using another one", port)
            super().__init__(("127.0.0.1", 0), Handler)

    def shutdown(self):
        self.stopping.set()
        super().shutdown()


def serve(bridge=None, port=None, token=None):
    """Start a server in a background thread. Returns (server, url)."""
    bridge = bridge or Bridge()
    token = token or secrets.token_urlsafe(24)
    httpd = ChatServer(bridge, token, config.FRONTEND_PORT if port is None else port)
    threading.Thread(target=httpd.serve_forever, name="chat-server", daemon=True).start()
    threading.Thread(target=bridge.watch_state, name="chat-state", daemon=True).start()
    url = f"http://127.0.0.1:{httpd.server_address[1]}/?t={token}"
    return httpd, url


def _save_url(url):
    try:
        config.LOCAL_DIR.mkdir(parents=True, exist_ok=True)
        (config.LOCAL_DIR / URL_FILE).write_text(json.dumps({"url": url, "pid": os.getpid()}), encoding="utf-8")
    except OSError:
        log.debug("couldn't save the chat address", exc_info=True)


def saved_url():
    """The running Jarvis's chat address (a second launch with --chat opens it)."""
    try:
        return json.loads((config.LOCAL_DIR / URL_FILE).read_text(encoding="utf-8")).get("url")
    except (OSError, ValueError):
        return None


@on_startup
def start(ctx):
    """Start the chat server with Jarvis (once); after a supervisor restart, join the new voice loop."""
    if not getattr(config, "FRONTEND", True):
        return None
    if _server["httpd"] is not None:
        _server["bridge"].attach(ctx)
        return _server["url"]
    try:
        uploads.clear_old()
    except OSError:
        pass
    bridge = Bridge(ctx)
    port, token = _handed_over()
    httpd, url = serve(bridge, port=port, token=token)
    waiting = token is not None and httpd.server_address[1] == port  # a window from before the restart reconnects
    _server.update(httpd=httpd, bridge=bridge, token=httpd.token, url=url)
    _save_url(url)
    log.info("[chat] chat window ready on 127.0.0.1:%s (tray menu: Open chat)", httpd.server_address[1])
    _server["hotkey"] = _start_hotkey()
    if not waiting and (_server.get("open_on_start") or getattr(config, "CHAT_OPEN_ON_START", False)):
        open_window(url)
    return url


# ---------------------------------------------------------------- restarting with the window open
HANDOVER = "JARVIS_CHAT_HANDOVER"   # "port token", from the old copy to the one it starts


def on_restart(fn):
    """The tray registers how to restart Jarvis; "Restart now" in the settings uses it."""
    _server["restart"] = fn


def restart_jarvis():
    """Restart in a moment (this request is answered first). False: nothing here can restart Jarvis (a console)."""
    fn = _server.get("restart")
    if fn is None:
        return False
    timer = threading.Timer(0.5, fn)
    timer.daemon = True
    timer.start()
    return True


def hand_over():
    """Just before restarting: the new copy keeps this address, so an open window carries on by itself."""
    httpd, bridge = _server.get("httpd"), _server.get("bridge")
    if httpd is not None and bridge._subscribers:
        os.environ[HANDOVER] = f"{httpd.server_address[1]} {httpd.token}"


def _handed_over():
    """(port, token) from the copy that started this one, or (None, None). Taken out of the environment at once, so
    nothing Jarvis starts ever sees it."""
    port, _, token = os.environ.pop(HANDOVER, "").partition(" ")
    return (int(port), token) if port.isdigit() and len(token) >= 20 else (None, None)


def show_settings():
    """Open the settings inside the chat window. False if there's no chat window server."""
    if _server.get("httpd") is None:
        return False
    if _server["bridge"]._subscribers:
        _server["bridge"].publish({"type": "open_settings"})
        return bool(show_window())
    return bool(open_window(_server["url"] + "&settings=1"))


def _start_hotkey():
    """CHAT_HOTKEY (Ctrl+Alt+Space): open the chat window, or bring it back if it's already open."""
    spec = getattr(config, "CHAT_HOTKEY", "")
    if not spec or getattr(config, "HOTKEY", "").replace(" ", "").lower() == spec.replace(" ", "").lower():
        return None  # off, or the same keys as "wake up": that one wins
    from jarvis import hotkey

    return hotkey.start(show_window, spec, what="open the chat window")


def stop():
    listener = _server.pop("hotkey", None)
    if listener is not None:
        listener.stop()
    httpd = _server.get("httpd")
    if httpd is not None:
        httpd.shutdown()
        httpd.server_close()
        _server["bridge"].close()
    _server.update(httpd=None, bridge=None, token=None, url=None)


# ---------------------------------------------------------------- the window
def _edge_or_chrome():
    """msedge.exe (always there on Windows 10/11), else chrome.exe, or None."""
    candidates = []
    for base in (os.getenv("PROGRAMFILES(X86)"), os.getenv("PROGRAMFILES"), os.getenv("LOCALAPPDATA")):
        if base:
            candidates += [Path(base) / "Microsoft" / "Edge" / "Application" / "msedge.exe",
                           Path(base) / "Google" / "Chrome" / "Application" / "chrome.exe"]
    for exe in candidates:
        if exe.is_file():
            return str(exe)
    return shutil.which("msedge") or shutil.which("chrome")


def open_window(url=None):
    """Open the chat in its own app window (Edge or Chrome --app: no tabs or address bar), else the browser."""
    url = url or _server.get("url") or saved_url()
    if not url:
        return False
    exe = _edge_or_chrome()
    if exe:
        try:
            flags = getattr(subprocess, "DETACHED_PROCESS", 0) | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
            subprocess.Popen([exe, f"--app={url}", "--window-size=1180,800"], creationflags=flags, close_fds=True)
            return True
        except OSError:
            log.info("[chat] couldn't start %s; opening the default browser", exe)
    return webbrowser.open(url)


def _titles():
    """The app window's title: index.html's <title>, then the assistant's own name once the page has loaded."""
    return {"Jarvis", config.ASSISTANT_NAME}


def _find_window():
    """The open chat window (an Edge or Chrome app window titled like the page), or None."""
    if os.name != "nt":
        return None
    import ctypes
    from ctypes import wintypes

    user32 = ctypes.windll.user32
    found = []

    @ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    def each(hwnd, _):
        if not user32.IsWindowVisible(hwnd) and not user32.IsIconic(hwnd):
            return True
        title, kind = ctypes.create_unicode_buffer(256), ctypes.create_unicode_buffer(64)
        user32.GetWindowTextW(hwnd, title, 256)
        user32.GetClassNameW(hwnd, kind, 64)
        if title.value in _titles() and kind.value.startswith("Chrome_WidgetWin"):
            found.append(hwnd)
            return False
        return True

    user32.EnumWindows(each, 0)
    return found[0] if found else None


def _bring_forward(hwnd):
    import ctypes

    user32 = ctypes.windll.user32
    if user32.IsIconic(hwnd):
        user32.ShowWindow(hwnd, 9)  # SW_RESTORE
    if not user32.SetForegroundWindow(hwnd):
        # Windows only lets the app the user last used take the focus: a tap of Alt counts as using this one
        user32.keybd_event(0x12, 0, 0, 0)
        user32.keybd_event(0x12, 0, 2, 0)
        user32.SetForegroundWindow(hwnd)
    return True


def show_window():
    """The hotkey: bring the chat window forward if it's open, otherwise open it."""
    try:
        hwnd = _find_window()
        if hwnd:
            return _bring_forward(hwnd)
    except Exception:
        log.debug("couldn't look for the chat window", exc_info=True)
    return open_window()


def open_on_start():
    """--chat: open the window as soon as the server is up."""
    _server["open_on_start"] = True

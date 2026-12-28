"""Shared HTTP session. Skills call these via ``http.get_json`` so tests can monkeypatch them.

`requests` is imported on the first network call, not at startup (it takes ~1 s to import on a slow laptop).

A request belongs to the turn that made it (jarvis.turns): when the user stops the turn, its connection is shut down
at once, whether it's waiting for an answer or in the middle of a stream.
"""
import json
import socket
import sys
import threading

from jarvis import cache, turns

_SESSION = None
_local = threading.local()   # .call: the request this thread is making


def session():
    global _SESSION
    if _SESSION is None:
        import requests

        _SESSION = requests.Session()
        for prefix in ("https://", "http://"):
            _SESSION.mount(prefix, _adapter())
        _SESSION.headers.update({
            "User-Agent": "JarvisVoiceAssistant/1.0 (personal desktop assistant; python-requests)",
            "Accept-Language": "en-IN,en;q=0.9",
        })
    return _SESSION


class _Call:
    """One request's connections, so that a stop can cut them off."""

    def __init__(self):
        self.sockets, self.killed = [], False

    def using(self, sock):
        self.sockets.append(sock)
        if self.killed:
            self.kill()

    def kill(self):
        self.killed = True
        for sock in list(self.sockets):
            try:  # not close(): another thread is reading it. After a shutdown that read ends at once
                socket.socket.shutdown(sock, socket.SHUT_RDWR)
            except (OSError, AttributeError, TypeError):
                pass


def _adapter():
    """requests' normal adapter, whose connections tell the current _Call which socket they use."""
    from requests.adapters import HTTPAdapter
    from urllib3.connection import HTTPConnection, HTTPSConnection
    from urllib3.connectionpool import HTTPConnectionPool, HTTPSConnectionPool

    def noted(base):
        class Connection(base):
            def request(self, *args, **kwargs):
                super().request(*args, **kwargs)
                call = getattr(_local, "call", None)
                if call is not None and self.sock is not None:
                    call.using(self.sock)

        return Connection

    http_pool = type("HTTPConnectionPool", (HTTPConnectionPool,), {"ConnectionCls": noted(HTTPConnection)})
    https_pool = type("HTTPSConnectionPool", (HTTPSConnectionPool,), {"ConnectionCls": noted(HTTPSConnection)})

    class Adapter(HTTPAdapter):
        def init_poolmanager(self, *args, **kwargs):
            super().init_poolmanager(*args, **kwargs)
            self.poolmanager.pool_classes_by_scheme = {"http": http_pool, "https": https_pool}

    return Adapter()


def send(method, url, **kwargs):
    """session().get / .post for the current turn: Cancelled at once if the user stops it."""
    token = turns.current()
    if token is None or token.finishing:
        return getattr(session(), method)(url, **kwargs)
    call = _Call()

    def work():
        _local.call = call
        try:
            return getattr(session(), method)(url, **kwargs)
        finally:
            _local.call = None

    forget = token.on_cancel(call.kill)
    streaming = False
    try:
        response = turns.run(work, late=lambda r: r.close(), name="http")
        if kwargs.get("stream"):
            streaming = True
            try:
                response.release_turn = forget  # the body is still to be read: see lines()
            except AttributeError:
                pass
        return response
    finally:
        if not streaming:
            forget()


def lines(response):
    """The lines of a streamed response. A stop ends it at once and closes the connection."""
    try:
        yield from turns.iterate(response.iter_lines(decode_unicode=True))
    finally:
        release(response)


def release(response):
    """This streamed response has been read (or given up): a later stop of the turn has nothing to do with it."""
    forget = getattr(response, "release_turn", None)
    if forget is not None:
        forget()


def is_request_error(exc):
    """True for requests' network errors (without importing requests if it was never used)."""
    requests = sys.modules.get("requests")
    return requests is not None and isinstance(exc, requests.RequestException)

DEFAULT_TIMEOUT = 6   # normal APIs; the AI uses config.AI_TIMEOUT (15 s)


def _cache_key(url, params):
    """URL + params, leaving out secrets (tokens/keys) so they're never written to data/cache.json."""
    safe = {k: v for k, v in (params or {}).items() if not any(s in k.lower() for s in ("token", "key"))}
    return url + "?" + json.dumps(safe, sort_keys=True, default=str)


def get_json(url, params=None, timeout=DEFAULT_TIMEOUT, cache_ttl=None, **kwargs):
    """GET JSON. cache_ttl (seconds) serves a saved copy from data/cache.json while it's fresh."""
    key = _cache_key(url, params) if cache_ttl else None
    if key:
        cached = cache.get(key, cache_ttl)
        if cached is not None:
            return cached
    response = send("get", url, params=params, timeout=timeout, **kwargs)
    response.raise_for_status()
    data = response.json()
    if key:
        cache.put(key, data)
    return data


def get_text(url, params=None, timeout=DEFAULT_TIMEOUT, **kwargs):
    response = send("get", url, params=params, timeout=timeout, **kwargs)
    response.raise_for_status()
    return response.text


def post_stream(url, payload, headers=None, timeout=DEFAULT_TIMEOUT):
    """POST JSON and return the response without reading the body (for server-sent-event streams)."""
    return send("post", url, json=payload, headers=headers or {}, timeout=timeout, stream=True)


def post_json(url, payload, headers=None, timeout=DEFAULT_TIMEOUT):
    """POST JSON and return the raw response (callers inspect status codes)."""
    return send("post", url, json=payload, headers=headers or {}, timeout=timeout)

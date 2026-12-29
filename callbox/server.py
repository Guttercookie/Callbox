"""Local web server for Callbox's pages. OBS browser sources load http://127.0.0.1:<port>/... and get
live updates over Server-Sent Events at /events. Core serves web/; each plugin that's on adds its own
folder and page names (add_web)."""
import json
import mimetypes
import os
import queue
import secrets
import threading
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from .paths import WEB_DIR


class StripServer:
    def __init__(self, port, log):
        self.port, self.log = port, log
        self.clients = set()
        self.lock = threading.Lock()
        self.state = {}
        self.httpd = None
        self.media = lambda key: None   # v0.5.0: "/media/<key>" -> file path (venue images)
        # v0.6.0: local API for the designer. api(method, path, query, body) -> (status, dict).
        # Every call needs this run's key, which only pages served from here get (pages on
        # other websites can't read it), and a request from another site's page is refused.
        self.api = lambda method, path, query, body: (404, {"error": "no api"})
        self.key = secrets.token_urlsafe(24)
        self.web_dirs = [WEB_DIR]
        self.pages = {"/": "index.html", "/log": "log.html"}

    def add_web(self, folder, pages):
        """A plugin's page folder and its short addresses ({"/venue": "venue.html"})."""
        if folder and folder not in self.web_dirs:
            self.web_dirs.append(folder)
        self.pages.update(pages or {})

    def find_file(self, rel):
        """A file from the first web folder that has it, never anything outside them."""
        for d in self.web_dirs:
            full = os.path.normpath(os.path.join(d, rel))
            if full.startswith(os.path.normpath(d) + os.sep) and os.path.isfile(full):
                return full
        return None

    def publish(self, state):
        payload = json.dumps(state)
        with self.lock:
            self.state = state
            for q in list(self.clients):
                q.put(payload)

    def publish_part(self, key, value):
        """Change one part of the state and send only that part (talking changes often)."""
        payload = json.dumps({key: value})
        with self.lock:
            self.state = dict(self.state, **{key: value})
            for q in list(self.clients):
                q.put(payload)

    def client_count(self):
        with self.lock:
            return len(self.clients)

    def start(self):
        server = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def _local(self):
                """Only this PC's own addresses. A website that points its name at 127.0.0.1 is refused."""
                host = (self.headers.get("Host") or "").rsplit(":", 1)[0].lower()
                if host in ("127.0.0.1", "localhost"):
                    return True
                self.send_error(403)
                return False

            def do_GET(self):
                if not self._local():
                    return
                path = self.path.split("?", 1)[0]
                if path == "/events":
                    return self._events()
                if path.startswith("/media/"):
                    return self._media(urllib.parse.unquote(path[len("/media/"):]))
                if path.startswith("/api/"):
                    return self._api("GET", path)
                short = path.rstrip("/") or "/"
                if short in server.pages:
                    path = "/" + server.pages[short]
                full = server.find_file(urllib.parse.unquote(path).lstrip("/"))
                if not full:
                    self.send_error(404)
                    return
                with open(full, "rb") as f:
                    body = f.read()
                if full.endswith(".html"):
                    body = body.replace(b"__CALLSTRIP_KEY__", server.key.encode())
                self.send_response(200)
                self.send_header("Content-Type", mimetypes.guess_type(full)[0] or "application/octet-stream")
                self.send_header("Cache-Control", "no-store")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def do_POST(self):
                if not self._local():
                    return
                path = self.path.split("?", 1)[0]
                if not path.startswith("/api/"):
                    self.send_error(404)
                    return
                self._api("POST", path)

            def _api(self, method, path):
                origin = self.headers.get("Origin")
                ok_origins = {f"http://127.0.0.1:{server.port}", f"http://localhost:{server.port}"}
                if origin and origin not in ok_origins:
                    return self._json(403, {"error": "not allowed"})
                if not secrets.compare_digest(self.headers.get("X-CallStrip-Key", ""), server.key):
                    return self._json(403, {"error": "missing key"})
                body = {}
                if method == "POST":
                    n = int(self.headers.get("Content-Length") or 0)
                    if n > (8_000_000 if path.startswith("/api/remote/picture") else 2_000_000):
                        return self._json(413, {"error": "too big"})
                    try:
                        body = json.loads(self.rfile.read(n) or b"{}")
                    except ValueError:
                        return self._json(400, {"error": "bad json"})
                query = dict(urllib.parse.parse_qsl(self.path.split("?", 1)[1])) if "?" in self.path else {}
                try:
                    status, data = server.api(method, path[len("/api"):], query, body)
                except Exception as e:
                    server.log(f"API error on {path}: {e}")
                    # phones only hear that it broke, not how
                    status, data = 500, {"error": "Something went wrong." if path.startswith("/api/remote/") else str(e)}
                self._json(status, data)

            def _json(self, status, data):
                out = json.dumps(data).encode()
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Cache-Control", "no-store")
                self.send_header("Content-Length", str(len(out)))
                self.end_headers()
                self.wfile.write(out)

            def _media(self, key):
                # only files picked in the app are served, never arbitrary paths
                full = server.media(key)
                if not full or not os.path.isfile(full):
                    self.send_error(404)
                    return
                size = os.path.getsize(full)
                ctype = mimetypes.guess_type(full)[0] or "application/octet-stream"
                start, end = 0, size - 1
                rng = self.headers.get("Range", "")
                if rng.startswith("bytes="):   # videos seek with ranges
                    a, _, b = rng[6:].split(",")[0].partition("-")
                    try:
                        if a:
                            start = int(a)
                            end = min(int(b), size - 1) if b else size - 1
                        elif b:
                            start = max(0, size - int(b))
                    except ValueError:
                        start, end = 0, size - 1
                    self.send_response(206)
                    self.send_header("Content-Range", f"bytes {start}-{end}/{size}")
                else:
                    self.send_response(200)
                self.send_header("Content-Type", ctype)
                self.send_header("Accept-Ranges", "bytes")
                self.send_header("Cache-Control", "no-cache")
                self.send_header("Content-Length", str(end - start + 1))
                self.end_headers()
                with open(full, "rb") as f:
                    f.seek(start)
                    left = end - start + 1
                    try:
                        while left > 0:
                            chunk = f.read(min(1 << 16, left))
                            if not chunk:
                                break
                            self.wfile.write(chunk)
                            left -= len(chunk)
                    except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
                        pass

            def _events(self):
                q = queue.Queue()
                with server.lock:
                    server.clients.add(q)
                    first = json.dumps(server.state)
                try:
                    self.send_response(200)
                    self.send_header("Content-Type", "text/event-stream")
                    self.send_header("Cache-Control", "no-store")
                    self.end_headers()
                    self.wfile.write(f"event: state\ndata: {first}\n\n".encode())
                    self.wfile.flush()
                    while True:
                        try:
                            msg = q.get(timeout=15)
                            self.wfile.write(f"event: state\ndata: {msg}\n\n".encode())
                        except queue.Empty:
                            self.wfile.write(b": ping\n\n")
                        self.wfile.flush()
                except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError, OSError):
                    pass
                finally:
                    with server.lock:
                        server.clients.discard(q)

        self.httpd = ThreadingHTTPServer(("127.0.0.1", int(self.port)), Handler)
        self.httpd.daemon_threads = True
        threading.Thread(target=self.httpd.serve_forever, daemon=True, name="callbox-http").start()
        self.log(f"Pages: http://127.0.0.1:{self.port}/")

    def stop(self):
        if self.httpd:
            self.httpd.shutdown()
            try:
                self.httpd.server_close()    # free the port now (a restart starts right after)
            except OSError:
                pass

"""Local-only server for OBS browser-source overlays (the promo ticker).
Bound to 127.0.0.1 so it never goes through the tunnel. Runs for as long as the
app is open, so OBS never shows an error page. New overlays: drop an .html file in
web/overlays/ and it's served at /<name>."""
import json
import os
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from . import bridge, config


class OverlayServer:
    def __init__(self, cfg, log):
        self.cfg = cfg
        self.log = log
        self.httpd = None
        self.lock = threading.Lock()
        self.state = {"seq": 0, "at": 0, "text": "", "live": False, "rev": 0, "preview_until": 0}
        self.events = []               # recent popups: {"n", "at", "kind", "name", "text", "avatar"}
        self.event_seq = 0
        self.on_prompt = lambda text: None     # v1.4.0: Call Strip asks for the QR + a line of text

    @property
    def port(self):
        return int(self.cfg["overlay"]["port"])

    def url(self, name="ticker"):
        return f"http://127.0.0.1:{self.port}/{name}"

    def play(self, text):
        with self.lock:
            self.state.update(seq=self.state["seq"] + 1, at=time.time(), text=text)

    def preview(self, seconds=40):
        """Lets the overlays play while the remote is off, for trying out looks."""
        with self.lock:
            self.state["preview_until"] = time.time() + seconds

    def _live(self):
        return self.state["live"] or time.time() < self.state["preview_until"]

    def restyle(self):
        """Look settings changed: open overlays pick it up on their next poll."""
        with self.lock:
            self.state["rev"] += 1

    def push_event(self, kind, name, text, avatar="", **extra):
        with self.lock:
            self.event_seq += 1
            self.events.append({"n": self.event_seq, "at": time.time(), "kind": kind,
                                "name": name, "text": text, "avatar": avatar, **extra})
            self.events = self.events[-20:]

    def events_after(self, n):
        p = self.cfg["popups"]
        with self.lock:
            ev = [e for e in self.events if e["n"] > n and time.time() - e["at"] < 15]
            return {"last": self.event_seq, "live": self._live(), "events": ev,
                    "style": dict(p), "rev": self.state["rev"]}

    def set_live(self, live):
        with self.lock:
            self.state["live"] = bool(live)

    def snapshot(self):
        t = self.cfg["ticker"]
        with self.lock:
            s = dict(self.state)
            s["live"] = self._live()
        s.update(speed=t["speed_px_per_sec"], passes=t["passes"], font=t["font"],
                 size=t["font_size_pct"], weight=t["font_weight"],
                 c1=t["color_from"], c2=t["color_to"], band=t["band_opacity"],
                 bandc=t["band_color"], edges=t["edge_lines"], dir=t["direction"],
                 mode=t["mode"], hold=t["hold_seconds"])
        return s

    def _page(self, name):
        p = config.code_path("web", "overlays", f"{name}.html")
        if not os.path.isfile(p):
            return None
        raw = open(p, encoding="utf-8").read()
        return "\n".join(l.strip() for l in raw.splitlines() if l.strip())

    def start(self):
        if self.httpd:
            return
        srv = self

        class Handler(BaseHTTPRequestHandler):
            server_version = "httpd"
            sys_version = ""

            def log_message(self, *a):
                pass

            def _send(self, code, body, ctype):
                data = body.encode()
                self.send_response(code)
                self.send_header("Content-Type", ctype)
                self.send_header("Cache-Control", "no-store")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def _local(self):
                host = (self.headers.get("Host") or "").rsplit(":", 1)[0].lower()
                return host in ("127.0.0.1", "localhost")

            def do_GET(self):
                if not self._local():
                    return self._send(403, "", "text/plain")
                p = self.path.split("?")[0].strip("/")
                if p == "state":
                    return self._send(200, json.dumps(srv.snapshot()), "application/json")
                if p == "events":
                    q = self.path.partition("?")[2]
                    try:
                        after = int(dict(x.split("=", 1) for x in q.split("&") if "=" in x).get("after", 0))
                    except ValueError:
                        after = 0
                    return self._send(200, json.dumps(srv.events_after(after)), "application/json")
                if p and "/" not in p and "." not in p:
                    page = srv._page(p)
                    if page:
                        return self._send(200, page, "text/html; charset=utf-8")
                self._send(404, "", "text/plain")

            def do_POST(self):
                # only Call Strip (holding our bridge key) can use this
                if not self._local() or self.headers.get("X-Bridge-Key") != bridge.KEY:
                    return self._send(403, "{}", "application/json")
                n = int(self.headers.get("Content-Length") or 0)
                try:
                    body = json.loads(self.rfile.read(min(n, 10000)) or b"{}")
                except ValueError:
                    body = {}
                if self.path.split("?")[0] == "/control/prompt":
                    srv.on_prompt(str(body.get("text") or "")[:120])
                    return self._send(200, '{"ok": true}', "application/json")
                self._send(404, "{}", "application/json")

        try:
            self.httpd = ThreadingHTTPServer(("127.0.0.1", self.port), Handler)
        except OSError as e:
            self.log(f"Overlay server couldn't start on port {self.port} ({e}). Change overlay → port in config.json.")
            return
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()
        bridge.write_mine(self.port)

    def stop(self):
        bridge.remove_mine()
        if self.httpd:
            self.httpd.shutdown()
            self.httpd.server_close()
            self.httpd = None

"""The little web server behind the link. Every button on the page is built
from effects.json, so the page never needs editing when effects change."""
import base64
import hashlib
import html
import json
import secrets
import threading
import time
import urllib.parse
from http.cookies import SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from . import config
from .auth import AuthError
from .bridge import CallStrip

UPLOAD_MAX = 5 * 1024 * 1024
WS_GUID = "258EAFA5-E914-47DA-95CA-C5AB0DC85B11"
# Call Strip files the phone may load through us (pictures, venue backdrop, the stick)
CS_PATHS = ("/media/pic/", "/media/pic%2F", "/media/v%2F", "/media/v/", "/media/item%2F", "/media/sfx%2F",
            "/media/splat%2F")
CS_FILES = ("/media/stick", "/assets/stick.png")
CS_ACTIONS = ("picture_reset", "seat", "swap", "swap_answer", "sm", "fun", "fx", "motion", "outfit",
              "touch", "touch_answer", "sign", "mute_pokes")   # mic levels only come over the WebSocket
POST_MAX, POST_WINDOW = 40, 10      # calls one person can make per this many seconds
UPLOAD_GAP = 2                      # seconds between picture uploads from one person
PHONES_MAX, PHONES_EACH = 80, 4     # open joystick connections: everyone, and one person


def safe_cs_path(path):
    """True if a phone may load this core address through us: only pictures, venue images, sounds and the
    stick. Anything with a .. in it (also hidden as %2e) is refused."""
    p = path.split("?")[0]
    plain = urllib.parse.unquote(urllib.parse.unquote(p))
    if ".." in plain or "\\" in plain or "\0" in plain:
        return False
    return p in CS_FILES or p.startswith(CS_PATHS)


def ws_frame(text):
    data = text.encode()
    n = len(data)
    head = bytes([0x81, n]) if n < 126 else bytes([0x81, 126]) + n.to_bytes(2, "big") if n < 65536 \
        else bytes([0x81, 127]) + n.to_bytes(8, "big")
    return head + data

COOKIE = "s"


class RemoteServer:
    def __init__(self, cfg, actions, log, on_press, auth=None, on_join=None):
        self.cfg = cfg
        self.on_join = on_join or (lambda user: None)
        self.auth = auth
        self.actions = actions
        self.log = log
        self.on_press = on_press
        self.token = secrets.token_urlsafe(9)
        self.accepting = False         # remote "live" switch
        self.httpd = None
        self.last_global = 0.0
        self.last_effect = {}          # effect_id -> time
        self.last_person = {}          # person (Discord ID, or ip without login) -> time
        self.person_hits = {}          # person -> [times]
        self.lock = threading.Lock()
        # v1.4.0: puppets, seats and the joystick live in Call Strip
        self.callstrip = CallStrip()
        self.mics = {}                 # discord id -> newest mic bounce level (0..1)
        self.is_calm = lambda: False   # Callbox sets this (calm mode pauses the buttons)
        self.sticks = {}               # discord id -> [x, y, changed?, last sent]
        threading.Thread(target=self._stick_pump, daemon=True).start()
        # v1.5.0: sounds. Phones keep the WebSocket open; Call Strip's sound cues get pushed to all of them
        self.phones = {}               # id -> (wfile, lock)
        self.phone_count = {}          # discord id -> how many connections they have open
        self.posts = {}                # discord id -> times of their recent calls
        self.uploads = {}              # discord id -> time of their last upload
        self._sfx_t = time.time()
        threading.Thread(target=self.callstrip.listen, args=(self._on_cs_state, lambda: False),
                         daemon=True, name="cs-feed").start()

    def _on_cs_state(self, s):
        sfx = s.get("sfx")
        if not sfx or not self.accepting or float(sfx.get("t", 0)) <= self._sfx_t:
            return
        self._sfx_t = float(sfx["t"])
        if time.time() - self._sfx_t > 3:
            return
        frame = ws_frame(json.dumps({"sfx": self.cs_rewrite({"list": sfx.get("list", []),
                                                              "volume": sfx.get("volume", 0.8)})}))
        for key, (wf, lock) in list(self.phones.items()):
            try:
                with lock:
                    wf.write(frame)
                    wf.flush()
            except OSError:
                self.phones.pop(key, None)

    def _stick_pump(self):
        """Joystick: send each person's newest position to Call Strip, at most 30 times a second.
        Mic bounce levels ride along the same way (the newest level only)."""
        while True:
            time.sleep(1 / 30)
            now = time.time()
            if self.mics:
                levels, self.mics = self.mics, {}
                self.callstrip.request("POST", "/api/remote/mic", {"uid": "-", "levels": levels})
            for uid, st in list(self.sticks.items()):
                x, y, changed, sent = st
                # keep a held stick alive (Call Strip lets go after 1.5 s without news)
                if changed or ((x or y) and now - sent > 0.5):
                    st[2], st[3] = False, now
                    self.callstrip.request("POST", "/api/remote/stick", {"uid": uid, "x": x, "y": y})
                if not (x or y) and not changed and now - sent > 2:
                    self.sticks.pop(uid, None)

    def cs_rewrite(self, obj):
        """Call Strip's /media/... addresses -> our /r/<link>/cs/... so the phone can load them."""
        if isinstance(obj, dict):
            return {k: self.cs_rewrite(v) for k, v in obj.items()}
        if isinstance(obj, list):
            return [self.cs_rewrite(v) for v in obj]
        if isinstance(obj, str) and obj.startswith(("/media/", "/assets/")):
            return self.base_path + "cs" + obj
        return obj

    def too_fast(self, uid, upload=False):
        """Keeps one person from flooding the PC with calls or uploads."""
        now = time.time()
        with self.lock:
            hits = [t for t in self.posts.get(uid, []) if now - t < POST_WINDOW]
            if len(hits) >= POST_MAX or (upload and now - self.uploads.get(uid, 0) < UPLOAD_GAP):
                self.posts[uid] = hits
                return True
            self.posts[uid] = hits + [now]
            if upload:
                self.uploads[uid] = now
        return False

    def new_token(self):
        self.token = secrets.token_urlsafe(9)
        if self.auth:
            self.auth.end_all()

    @property
    def base_path(self):
        return f"/r/{self.token}/"

    # ------------------------------------------------------------ lifecycle
    def start(self):
        if self.httpd:
            return
        server = self
        raw = open(config.code_path("web", "index.html"), encoding="utf-8").read()
        page = "\n".join(l.strip() for l in raw.splitlines() if l.strip())
        raw = open(config.code_path("web", "message.html"), encoding="utf-8").read()
        self.message_page = "\n".join(l.strip() for l in raw.splitlines() if l.strip())

        class Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"     # needed for the joystick WebSocket
            timeout = 30                      # a connection that goes quiet mid-request is dropped
            server_version = "httpd"
            sys_version = ""

            def log_message(self, *a):
                pass

            def _send(self, code, body, ctype="application/json"):
                data = body.encode() if isinstance(body, str) else body
                self.send_response(code)
                self.send_header("Content-Type", ctype)
                self.send_header("Cache-Control", "no-store")
                self.send_header("X-Content-Type-Options", "nosniff")
                self.send_header("X-Frame-Options", "DENY")
                self.send_header("Referrer-Policy", "no-referrer")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def _ip(self):
                return self.headers.get("CF-Connecting-IP") or self.client_address[0]

            def _user(self):
                c = SimpleCookie(self.headers.get("Cookie") or "")
                return server.auth.user_for(c[COOKIE].value if COOKIE in c else None) if server.auth else None

            def _redirect(self, url, cookie=None):
                self.send_response(302)
                self.send_header("Location", url)
                self.send_header("Cache-Control", "no-store")
                if cookie is not None:
                    self.send_header("Set-Cookie", f"{COOKIE}={cookie}; Path=/; HttpOnly; Secure; SameSite=Lax"
                                     + ("" if cookie else "; Max-Age=0"))
                self.send_header("Content-Length", "0")
                self.end_headers()

            def _message(self, code, text):
                body = server.message_page.replace("{{TITLE}}", html.escape(server.cfg["remote"]["page_title"])) \
                                          .replace("{{MSG}}", html.escape(text)) \
                                          .replace("{{BACK}}", server.base_path)
                self._send(code, body, "text/html; charset=utf-8")

            def _callback(self):
                q = urllib.parse.parse_qs(urllib.parse.urlsplit(self.path).query)
                state, code = (q.get("state") or [""])[0], (q.get("code") or [""])[0]
                try:
                    server.auth.check_state(state, self.headers.get("Host", ""), server.token)
                    if not code:
                        raise AuthError("Sign-in was cancelled.")
                    try:
                        user = server.auth.fetch_user(code)
                    except AuthError:
                        raise
                    except Exception as e:
                        server.log(f"Sign-in failed: {e}")
                        raise AuthError("Discord didn't let that sign-in through. Try again.")
                    tok, _info = server.auth.admit(user)
                except AuthError as e:
                    return self._message(403, str(e))
                self._redirect(server.base_path, cookie=tok)

            def _websocket(self, u):
                """Joystick over a WebSocket: the phone sends {"x", "y"} (-1..1) whenever it moves."""
                key = self.headers.get("Sec-WebSocket-Key")
                if not key or "websocket" not in (self.headers.get("Upgrade") or "").lower():
                    return self._send(400, "{}")
                origin = self.headers.get("Origin")
                if origin and urllib.parse.urlsplit(origin).netloc != self.headers.get("Host"):
                    return self._send(403, "{}")
                with server.lock:
                    if len(server.phones) >= PHONES_MAX or server.phone_count.get(u["id"], 0) >= PHONES_EACH:
                        full = True
                    else:
                        full = False
                        server.phone_count[u["id"]] = server.phone_count.get(u["id"], 0) + 1
                if full:
                    return self._send(429, "{}")
                accept = base64.b64encode(hashlib.sha1((key + WS_GUID).encode()).digest()).decode()
                self.send_response(101)
                self.send_header("Upgrade", "websocket")
                self.send_header("Connection", "Upgrade")
                self.send_header("Sec-WebSocket-Accept", accept)
                self.end_headers()
                self.close_connection = True
                self.connection.settimeout(None)      # a phone may sit still for as long as it likes
                uid = u["id"]
                rf = self.rfile
                lock = threading.Lock()
                me = object()
                server.phones[me] = (self.wfile, lock)
                try:
                    while server.accepting:
                        h = rf.read(2)
                        if server.auth.is_banned(uid):
                            break
                        if len(h) < 2:
                            break
                        op, ln = h[0] & 0x0F, h[1] & 0x7F
                        if ln == 126:
                            ln = int.from_bytes(rf.read(2), "big")
                        elif ln == 127:
                            ln = int.from_bytes(rf.read(8), "big")
                        if ln > 4096:
                            break
                        mask = rf.read(4) if h[1] & 0x80 else b"\0\0\0\0"
                        data = bytes(b ^ mask[i % 4] for i, b in enumerate(rf.read(ln)))
                        if op == 8:
                            break
                        if op == 9:
                            with lock:
                                self.wfile.write(bytes([0x8A, len(data)]) + data)
                            continue
                        if op != 1:
                            continue
                        try:
                            m = json.loads(data)
                            if "mic" in m:          # mic bounce: just a loudness number, never audio
                                server.mics[uid] = max(0.0, min(1.0, float(m.get("mic") or 0)))
                                continue
                            x = max(-1.0, min(1.0, float(m.get("x", 0))))
                            y = max(-1.0, min(1.0, float(m.get("y", 0))))
                        except (ValueError, TypeError, AttributeError):
                            continue
                        st = server.sticks.setdefault(uid, [0.0, 0.0, False, 0.0])
                        st[0], st[1], st[2] = x, y, True
                except OSError:
                    pass
                finally:
                    server.phones.pop(me, None)
                    with server.lock:
                        server.phone_count[uid] = max(0, server.phone_count.get(uid, 1) - 1)
                    st = server.sticks.setdefault(uid, [0.0, 0.0, False, 0.0])
                    st[0], st[1], st[2] = 0.0, 0.0, True     # let go when they leave

            def _route(self):
                bp = server.base_path
                if not server.accepting or not self.path.startswith(bp):
                    return None
                return self.path[len(bp):].split("?")[0]

            def do_GET(self):
                if self.path.startswith("/auth/callback") and server.accepting and server.auth:
                    return self._callback()
                r = self._route()
                if r is None:
                    return self._send(404, "<h2 style='font-family:sans-serif'>This remote is off.</h2>",
                                      "text/html")
                if r == "":
                    title = server.cfg["remote"]["page_title"]
                    return self._send(200, page.replace("{{TITLE}}", html.escape(title)), "text/html; charset=utf-8")
                if r == "api/effects":
                    return self._send(200, json.dumps(server.public_effects(self._user())))
                if r == "api/me":
                    return self._send(200, json.dumps(server.me(self._user())))
                if r == "api/puppet" or r.startswith("cs/") or r == "ws/stick":
                    u = self._user()
                    if not u:
                        return self._send(401, json.dumps({"login": True}))
                    if r == "api/puppet":
                        q = urllib.parse.urlencode({"uid": u["id"], "name": u["name"], "avatar": u.get("avatar") or ""})
                        st, data = server.callstrip.request("GET", "/api/remote/me?" + q)
                        if not st:
                            return self._send(200, json.dumps({"offline": True}))
                        return self._send(st, json.dumps(server.cs_rewrite(data)))
                    if r == "ws/stick":
                        return self._websocket(u)
                    path = "/" + self.path[len(server.base_path) + 3:]
                    if not safe_cs_path(path):
                        return self._send(404, "{}")
                    st, res = server.callstrip.request("GET", path, raw=True)
                    if st != 200:
                        return self._send(404, "{}")
                    return self._send(200, res[0], res[1])
                if r == "login" and server.auth and server.auth.active():
                    return self._redirect(server.auth.login_url(self.headers.get("Host", ""), server.token))
                if r == "logout":
                    return self._redirect(server.base_path, cookie="")
                self._send(404, "{}")

            def _body(self, limit):
                """The request body, or None if it's too big (or its length makes no sense)."""
                try:
                    n = int(self.headers.get("Content-Length") or 0)
                except ValueError:
                    n = -1
                if n < 0 or n > limit:
                    self.close_connection = True     # its unread body mustn't be taken for the next request
                    return None
                return self.rfile.read(n) if n else b""

            def do_POST(self):
                r = self._route()
                if r is not None and (r.startswith("api/picture/") or (r.startswith("api/") and r[4:] in CS_ACTIONS)):
                    u = self._user()
                    if not u:
                        self.close_connection = True
                        return self._send(401, json.dumps({"login": True, "error": "Sign in first."}))
                    if server.too_fast(u["id"], upload=r.startswith("api/picture/")):
                        self.close_connection = True
                        return self._send(429, json.dumps({"error": "Slow down a bit 🙂"}))
                    if r.startswith("api/picture/"):
                        raw = self._body(UPLOAD_MAX)
                        if raw is None:
                            return self._send(413, json.dumps({"error": "Pictures can be up to 5 MB."}))
                        body = {"uid": u["id"], "slot": r[len("api/picture/"):],
                                "data": base64.b64encode(raw).decode()}
                        st, data = server.callstrip.request("POST", "/api/remote/picture", body)
                    else:
                        raw = self._body(20000)
                        if raw is None:
                            return self._send(413, json.dumps({"error": "That's too much at once."}))
                        try:
                            body = json.loads(raw or b"{}")
                        except ValueError:
                            body = {}
                        body = dict(body if isinstance(body, dict) else {}, uid=u["id"])
                        st, data = server.callstrip.request("POST", "/api/remote/" + r[4:], body)
                    if not st:
                        return self._send(503, json.dumps({"error": "Callbox isn't ready yet. Try again in a moment."}))
                    return self._send(st, json.dumps(data))
                if self._body(2000) is None or r is None or not r.startswith("api/fire/"):
                    return self._send(404, "{}")
                u = self._user()          # Discord sign-in is always needed (1.2.0)
                if not u:
                    return self._send(401, json.dumps({"ok": False, "login": True, "msg": "Sign in first."}))
                res = server.press(r[len("api/fire/"):], u["id"], u["name"], u)
                self._send(200, json.dumps(res))

        port = int(self.cfg["server"]["port"])
        # the tunnel runs on this PC, so nothing else on the network needs to reach us (except in lan mode)
        host = "0.0.0.0" if self.cfg["tunnel"]["mode"] == "lan" else "127.0.0.1"
        self.httpd = ThreadingHTTPServer((host, port), Handler)
        self.httpd.daemon_threads = True
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()

    def stop(self):
        if self.httpd:
            self.httpd.shutdown()
            self.httpd.server_close()
            self.httpd = None

    # ------------------------------------------------------------ logic
    def power(self, uid):
        """Cooldown multiplier for a signed-in person: 1 normal, 0.5 twice as fast, 0 instant."""
        if not uid:
            return 1.0
        p = (self.cfg["auth"].get("powers") or {}).get(str(uid))
        try:
            return max(0.0, float(p["cooldown"])) if p else 1.0
        except (KeyError, TypeError, ValueError):
            return 1.0

    def public_effects(self, user=None):
        now = time.time()
        k = self.power(user["id"]) if user else 1.0
        out = []
        for e in self.actions.effects.values():
            if e["enabled"] and e["remote"]:
                cd = e["cooldown"] * k
                left = max(0, cd - (now - self.last_effect.get(e["id"], 0)))
                out.append({"id": e["id"], "label": e["label"], "icon": e["icon"],
                            "cooldown": round(cd, 1), "wait": round(left, 1)})
        return out

    def me(self, user):
        if not user:
            return {"login": True, "user": None}
        return {"login": True, "user": {"name": user["name"], "avatar": self.auth.avatar_url(user)}}

    def press(self, effect_id, ip, name=None, user=None):
        rc = self.cfg["remote"]
        now = time.time()
        k = self.power(user["id"]) if user else 1.0
        e = self.actions.effects.get(effect_id)
        if not e or not e["enabled"] or not e["remote"]:
            return {"ok": False, "msg": "That button doesn't exist."}
        if self.is_calm():
            return {"ok": False, "msg": "Calm mode is on right now."}
        with self.lock:
            hits = [t for t in self.person_hits.get(ip, []) if now - t < 60]
            self.person_hits[ip] = hits
            cap = rc["max_presses_per_minute_per_person"] / k if k else float("inf")
            if len(hits) >= cap:
                return {"ok": False, "msg": "Slow down a bit 🙂", "wait": round(60 - (now - hits[0]), 1)}
            left = rc["per_person_cooldown_seconds"] * k - (now - self.last_person.get(ip, 0))
            if left > 0:
                return {"ok": False, "msg": "You just pressed one!", "wait": round(left, 1)}
            left = e["cooldown"] * k - (now - self.last_effect.get(effect_id, 0))
            if left > 0:
                return {"ok": False, "msg": "Recharging…", "wait": round(left, 1)}
            left = rc["global_cooldown_seconds"] * k - (now - self.last_global)
            if left > 0:
                return {"ok": False, "msg": "Someone else just pressed one.", "wait": round(left, 1)}
            if not self.actions.run_effect(effect_id, who=name or f"remote {ip_tag(ip)}"):
                return {"ok": False, "msg": "Already playing."}
            self.last_global = now
            self.last_effect[effect_id] = now
            self.last_person[ip] = now
            hits.append(now)
        if name and self.auth:
            self.auth.note_press(ip)
        self.on_press(effect_id, ip, user)
        return {"ok": True, "msg": f"{e['label']}!", "wait": round(e["cooldown"] * k, 1)}


def ip_tag(ip):
    """Short anonymous tag so the log can tell people apart without showing IPs."""
    return "#" + str(abs(hash(ip)) % 10000).zfill(4)

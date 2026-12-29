"""Discord sign-in for the remote.

Flow: the page sends people to /r/<token>/login -> Discord -> the bounce page
(a fixed address, since Discord only allows registered return addresses and the
tunnel link changes every session) -> back to https://<tunnel>/auth/callback.
The state carries the tunnel host (for the bounce page) plus a signature only
this app can make, so a forged or replayed callback is refused.

Only the "identify" scope is asked for: Discord ID, username, display name, avatar.
Nothing from Discord is stored except the IDs/names of people you block.
"""
import base64
import hashlib
import hmac
import json
import secrets
import threading
import time
import urllib.error
import urllib.parse
import urllib.request

API = "https://discord.com/api/v10"
AUTHORIZE = "https://discord.com/oauth2/authorize"
DISCORD_EPOCH_MS = 1420070400000
STATE_TTL = 600            # seconds a sign-in may take
UA = "Callbox (local tool)"


class AuthError(Exception):
    """Message is shown to the person signing in."""


def _b64(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).decode().rstrip("=")


def _unb64(s: str) -> bytes:
    return base64.urlsafe_b64decode(s + "=" * (-len(s) % 4))


def account_age_days(user_id) -> float:
    ms = (int(user_id) >> 22) + DISCORD_EPOCH_MS
    return (time.time() * 1000 - ms) / 86_400_000


def display_name(u) -> str:
    return u.get("global_name") or u.get("username") or str(u.get("id"))


class Auth:
    def __init__(self, cfg, log, save):
        self.cfg, self.log, self.save = cfg, log, save
        self.key = secrets.token_bytes(32)      # signs states; new every app run
        self.lock = threading.Lock()
        self.pending = {}                       # nonce -> created time
        self.sessions = {}                      # cookie token -> user dict
        self.seen = {}                          # discord id -> {"name", "presses", "last"}
        self.listeners = []                     # called when seen/blocked changes
        self.on_join = None                     # called with the user dict after each sign-in
        self.banned = None                      # Callbox's ban check: uid -> bool (set by the plugin)

    # ------------------------------------------------------------ settings
    @property
    def a(self):
        return self.cfg["auth"]

    def configured(self):
        a = self.a
        return bool(a.get("bounce_url") and a.get("client_id") and a.get("client_secret"))

    def active(self):
        """Sign-in is always on (1.2.0: Discord sign-in is mandatory). The remote won't go live without it."""
        return self.configured()

    def is_banned(self, uid):
        """Banned from Callbox (one ban for the strip, venues and the remote), or on the old remote list."""
        uid = str(uid)
        if uid in (self.a.get("blocked") or {}):
            return True
        return bool(self.banned and self.banned(uid))

    def _changed(self):
        for fn in list(self.listeners):
            try:
                fn()
            except Exception:
                pass

    # ------------------------------------------------------------ step 1: send to Discord
    def login_url(self, host, link_token):
        nonce = secrets.token_urlsafe(12)
        with self.lock:
            now = time.time()
            self.pending = {n: t for n, t in self.pending.items() if now - t < STATE_TTL}
            for n in list(self.pending)[:max(0, len(self.pending) - 499)]:    # oldest first
                self.pending.pop(n, None)
            self.pending[nonce] = now
        payload = _b64(json.dumps({"h": host, "n": nonce, "r": link_token},
                                  separators=(",", ":")).encode())
        sig = _b64(hmac.new(self.key, payload.encode(), hashlib.sha256).digest()[:18])
        q = {"client_id": self.a["client_id"], "redirect_uri": self.a["bounce_url"],
             "response_type": "code", "scope": "identify", "state": f"{payload}.{sig}",
             "prompt": "none"}
        return AUTHORIZE + "?" + urllib.parse.urlencode(q)

    # ------------------------------------------------------------ step 2: back from Discord
    def check_state(self, state, host, link_token):
        try:
            payload, sig = state.split(".", 1)
            good = _b64(hmac.new(self.key, payload.encode(), hashlib.sha256).digest()[:18])
            if not hmac.compare_digest(sig, good):
                raise ValueError
            data = json.loads(_unb64(payload))
        except Exception:
            raise AuthError("This sign-in link has expired. Scan the code on screen again.")
        with self.lock:
            created = self.pending.pop(data.get("n"), None)
        if created is None or time.time() - created > STATE_TTL:
            raise AuthError("This sign-in link has expired. Scan the code on screen again.")
        if data.get("r") != link_token:
            raise AuthError("That link is old. Scan the code on screen again.")
        if host and data.get("h") and host.split(":")[0] != data["h"]:
            raise AuthError("This sign-in link has expired. Scan the code on screen again.")
        return data

    def _http(self, url, data=None, token=None):
        headers = {"User-Agent": UA, "Accept": "application/json"}
        body = None
        if data is not None:
            body = urllib.parse.urlencode(data).encode()
            headers["Content-Type"] = "application/x-www-form-urlencoded"
        if token:
            headers["Authorization"] = f"Bearer {token}"
        req = urllib.request.Request(url, data=body, headers=headers)
        try:
            with urllib.request.urlopen(req, timeout=15) as r:
                return json.loads(r.read() or b"{}")
        except urllib.error.HTTPError as e:
            detail = e.read().decode(errors="replace")[:200]
            raise RuntimeError(f"Discord said {e.code}: {detail}")

    def fetch_user(self, code):
        """Swaps the one-time code for the person's Discord identity."""
        a = self.a
        tok = self._http(API + "/oauth2/token", {
            "grant_type": "authorization_code", "code": code, "redirect_uri": a["bounce_url"],
            "client_id": a["client_id"], "client_secret": a["client_secret"]})
        user = self._http(API + "/users/@me", token=tok["access_token"])
        # No revoke (Callbox 1.1.2): Discord treats revoking a token as un-authorizing the whole app for
        # that account, which also killed the call strip's RPC permission when the host logged in here.
        # The token is identify-only, never stored, and expires on its own.
        return user

    def admit(self, user):
        """Applies block / account age / allowlist. Returns a session token."""
        a = self.a
        uid = str(user["id"])
        name = display_name(user)
        if self.is_banned(uid):
            self.log(f"Banned sign-in refused: {name}")
            raise AuthError("You can't use this remote.")
        if a.get("allowlist_only") and uid not in (a.get("allowlist") or {}):
            self.log(f"Not on the allowlist: {name}")
            raise AuthError("This remote is invite-only right now.")
        min_days = float(a.get("min_account_age_days") or 0)
        if min_days and account_age_days(uid) < min_days:
            self.log(f"Account too new ({account_age_days(uid):.0f} days): {name}")
            raise AuthError("Your Discord account is too new to use this remote.")
        token = secrets.token_urlsafe(24)
        info = {"id": uid, "name": name, "username": user.get("username", ""),
                "avatar": user.get("avatar"), "at": time.time()}
        with self.lock:
            self.sessions[token] = info
            s = self.seen.setdefault(uid, {"name": name, "presses": 0, "last": 0})
            s["name"], s["last"] = name, time.time()
        self.log(f"Signed in: {name}")
        self._changed()
        if self.on_join:
            try:
                self.on_join(info)
            except Exception:
                pass
        return token, info

    # ------------------------------------------------------------ sessions
    def user_for(self, token):
        if not token:
            return None
        with self.lock:
            u = self.sessions.get(token)
        if u and self.is_banned(u["id"]):
            return None
        return u

    def note_press(self, uid):
        with self.lock:
            s = self.seen.get(uid)
            if s:
                s["presses"] += 1
                s["last"] = time.time()
        self._changed()

    def end_all(self):
        """New link / remote off: everyone signs in again next time."""
        with self.lock:
            self.sessions.clear()
            self.pending.clear()

    # ------------------------------------------------------------ blocking
    def block(self, uid, name=""):
        uid = str(uid)
        with self.lock:
            name = name or self.seen.get(uid, {}).get("name", uid)
            self.a.setdefault("blocked", {})[uid] = name
            self.sessions = {t: u for t, u in self.sessions.items() if u["id"] != uid}
        self.save()
        self.log(f"Blocked {name}")
        self._changed()

    def unblock(self, uid):
        name = (self.a.get("blocked") or {}).pop(str(uid), None)
        self.save()
        if name:
            self.log(f"Unblocked {name}")
        self._changed()

    def avatar_url(self, u):
        if u.get("avatar"):
            return f"https://cdn.discordapp.com/avatars/{u['id']}/{u['avatar']}.png?size=64"
        uid = str(u.get("id", "0"))
        n = (int(uid) >> 22) % 6 if uid.isdigit() else sum(map(ord, uid)) % 6
        return f"https://cdn.discordapp.com/embed/avatars/{n}.png"

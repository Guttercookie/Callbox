"""Talks to the Discord desktop app over its local RPC pipe and keeps the Roster in sync.

Everything happens on one thread on purpose: on Windows a pipe opened like this can
deadlock if one thread writes while another is blocked reading. Every write here is
made in reaction to something just read, so a single thread never needs two at once.
"""
import collections
import json
import os
import socket
import struct
import threading
import time
import urllib.parse
import urllib.request
import uuid

from .roster import Roster

OP_HANDSHAKE, OP_FRAME, OP_CLOSE, OP_PING, OP_PONG = 0, 1, 2, 3, 4
SCOPES = ["rpc", "rpc.voice.read"]
SPEAK_EVENTS = ("SPEAKING_START", "SPEAKING_STOP")
TOKEN_URL = "https://discord.com/api/v10/oauth2/token"


class RPCError(Exception):
    def __init__(self, msg, code=None):
        super().__init__(msg)
        self.code = code


class _Pipe:
    def __init__(self):
        self.f = None
        self.sock = None

    def open(self):
        if os.name == "nt":
            for i in range(10):
                try:
                    self.f = open(rf"\\?\pipe\discord-ipc-{i}", "r+b", buffering=0)
                    return
                except OSError:
                    continue
        else:
            base = (os.environ.get("XDG_RUNTIME_DIR") or os.environ.get("TMPDIR")
                    or os.environ.get("TMP") or "/tmp")
            for i in range(10):
                path = os.path.join(base, f"discord-ipc-{i}")
                try:
                    s = socket.socket(socket.AF_UNIX)
                    s.connect(path)
                    self.sock = s
                    return
                except OSError:
                    continue
        raise RPCError("Discord app not found (is the desktop app running?)")

    def _write(self, b):
        if self.f:
            self.f.write(b)
        else:
            self.sock.sendall(b)

    def _read(self, n):
        buf = b""
        while len(buf) < n:
            chunk = self.f.read(n - len(buf)) if self.f else self.sock.recv(n - len(buf))
            if not chunk:
                raise RPCError("Discord closed the connection")
            buf += chunk
        return buf

    def send(self, op, payload):
        data = json.dumps(payload).encode()
        self._write(struct.pack("<ii", op, len(data)) + data)

    def recv(self):
        op, ln = struct.unpack("<ii", self._read(8))
        return op, json.loads(self._read(ln) or b"{}")

    def interrupt(self, thread_id=None):
        """Wakes up a read that's blocked on another thread, without waiting for it (1.1.2).
        Closing a Windows pipe while another thread reads from it waits for that read, which can
        be forever, so other threads call this and the reading thread closes the pipe itself."""
        if self.f is not None and os.name == "nt":
            try:
                import ctypes
                import msvcrt
                k32 = ctypes.windll.kernel32
                k32.CancelIoEx.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
                k32.CancelIoEx(ctypes.c_void_p(msvcrt.get_osfhandle(self.f.fileno())), None)
                if thread_id:
                    k32.OpenThread.restype = ctypes.c_void_p
                    k32.CancelSynchronousIo.argtypes = [ctypes.c_void_p]
                    k32.CloseHandle.argtypes = [ctypes.c_void_p]
                    th = k32.OpenThread(0x0001, False, thread_id)     # THREAD_TERMINATE
                    if th:
                        k32.CancelSynchronousIo(th)
                        k32.CloseHandle(th)
            except Exception:
                pass
        elif self.sock is not None:
            try:
                self.sock.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass

    def close(self):
        for h in (self.f, self.sock):
            try:
                if h:
                    h.close()
            except Exception:
                pass
        self.f = self.sock = None


class DiscordWatcher(threading.Thread):
    def __init__(self, cfg, roster: Roster, log, status):
        super().__init__(daemon=True, name="discord")
        self.cfg, self.roster, self.log, self.status = cfg, roster, log, status
        self.pipe = None
        self.channel_id = None
        self._resync = False    # set when we see ourselves leave the watched channel
        # events that arrive while waiting on a reply wait here, tagged with the channel
        # we were watching, so handling one never nests requests (a nested request
        # could swallow the outer one's reply and hang the connection)
        self._queue = collections.deque()
        self._stop = threading.Event()
        self._restart = threading.Event()

    # ---- lifecycle -----------------------------------------------------------
    def stop(self):
        self._stop.set()
        self._wake()

    def restart(self):
        """Re-read settings and reconnect (used after editing Client ID etc.)."""
        self._restart.set()
        self._wake()

    def _wake(self):
        """Called from other threads: never closes the pipe (that can hang), only interrupts the read.
        The watcher thread then closes it itself in run()'s finally."""
        pipe = self.pipe
        if pipe:
            pipe.interrupt(getattr(self, "native_id", None))

    def _kill_pipe(self):
        """Only from the watcher thread."""
        if self.pipe:
            self.pipe.close()

    def run(self):
        backoff = 3
        while not self._stop.is_set():
            self._restart.clear()
            if not self.cfg.get("discord", "client_id"):
                self.status("off", "Add your Client ID in Settings → Discord")
                self._wait(2)
                continue
            try:
                self._session()
                backoff = 3
            except Exception as e:
                if self._stop.is_set():
                    break
                if not self._restart.is_set():
                    self.status("error", str(e))
                    self.log(f"Discord: {e}")
            finally:
                self._kill_pipe()
                self.pipe = None
                self._queue.clear()
                self._resync = False
                if self.channel_id is not None:
                    self.channel_id = None
                    self.roster.clear_channel()
            if not self._restart.is_set():
                self._wait(backoff)
                backoff = min(backoff * 2, 30)

    def _wait(self, secs):
        end = time.time() + secs
        while time.time() < end and not self._stop.is_set() and not self._restart.is_set():
            time.sleep(0.2)

    # ---- protocol --------------------------------------------------------------
    def _request(self, cmd, args=None, evt=None):
        nonce = str(uuid.uuid4())
        payload = {"cmd": cmd, "args": args or {}, "nonce": nonce}
        if evt:
            payload["evt"] = evt
        self.pipe.send(OP_FRAME, payload)
        while True:
            msg = self._read_one()
            if msg is None:
                continue
            if msg.get("nonce") == nonce:
                if msg.get("evt") == "ERROR":
                    d = msg.get("data") or {}
                    raise RPCError(f"{cmd} failed: {d.get('message')} ({d.get('code')})", d.get("code"))
                return msg.get("data") or {}
            self._queue.append((msg, self.channel_id))

    def _read_one(self):
        op, msg = self.pipe.recv()
        if op == OP_PING:
            self.pipe.send(OP_PONG, msg)
            return None
        if op == OP_CLOSE:
            raise RPCError(f"Discord closed RPC: {msg.get('message')} ({msg.get('code')})", msg.get("code"))
        return msg

    def _session(self):
        cid = self.cfg.get("discord", "client_id").strip()
        self.status("connecting", "Connecting to Discord…")
        self.pipe = _Pipe()
        self.pipe.open()
        self.pipe.send(OP_HANDSHAKE, {"v": 1, "client_id": cid})
        msg = self._read_one()
        if not msg or msg.get("evt") != "READY":
            raise RPCError(f"Unexpected handshake reply: {msg}")

        token = self._ensure_token(cid)
        try:
            auth = self._request("AUTHENTICATE", {"access_token": token})
        except RPCError:
            # token rejected: forget it, next loop refreshes or re-asks
            self.cfg.update("discord", access_token="", expires_at=0)
            raise
        user = auth.get("user") or {}
        self.roster.set_self(user.get("id"))
        name = user.get("global_name") or user.get("username")
        self.status("ok", f"Connected as {name}")
        self.log(f"Discord: connected as {name}")

        self._request("SUBSCRIBE", {}, "VOICE_CHANNEL_SELECT")
        sel = self._request("GET_SELECTED_VOICE_CHANNEL")
        if sel and sel.get("id"):
            self._enter_channel(sel["id"])
        else:
            self._leave_channel()

        while not self._stop.is_set():
            if self._queue:
                self._dispatch(*self._queue.popleft())
            else:
                msg = self._read_one()
                if msg:
                    self._dispatch(msg, self.channel_id)
            if self._resync:
                self._resync = False
                self._resync_channel()

    def _resync_channel(self):
        """We just left the channel we were watching, but Discord doesn't always send
        VOICE_CHANNEL_SELECT when someone else moves you (drags, join-to-create bots).
        Ask where we are now. Retries briefly because mid-move Discord can still report
        the old channel or none at all."""
        old = self.channel_id
        cid = None
        for attempt in range(5):
            sel = self._request("GET_SELECTED_VOICE_CHANNEL")
            cid = (sel or {}).get("id")
            if cid and cid != old:
                self.log("Discord: moved to another channel, following")
                self._enter_channel(cid)
                return
            if attempt < 4:
                time.sleep(0.4)
        if cid:
            # left and came back to the same channel: reload it so we're listed again
            self._enter_channel(cid, force=True)
        else:
            self._leave_channel()

    def _dispatch(self, msg, heard_in):
        if msg.get("cmd") != "DISPATCH":
            return
        evt, data = msg.get("evt"), msg.get("data") or {}
        if evt != "VOICE_CHANNEL_SELECT" and heard_in != self.channel_id:
            return  # left over from a channel we've since switched away from
        if evt == "VOICE_CHANNEL_SELECT":
            cid = data.get("channel_id")
            if cid:
                self._enter_channel(cid)
            else:
                self._leave_channel()
        elif evt == "VOICE_STATE_CREATE":
            m = Roster.member_from_voice_state(data)
            self.log(f"Joined: {m['name']}")
            self.roster.add(m)
        elif evt == "VOICE_STATE_UPDATE":
            # mute/deafen changes, nickname/avatar changes (v0.6.0)
            self.roster.update(Roster.member_from_voice_state(data))
        elif evt in ("SPEAKING_START", "SPEAKING_STOP"):
            uid = data.get("user_id") or (data.get("user") or {}).get("id")
            if uid:
                self.roster.set_speaking(uid, evt == "SPEAKING_START")
        elif evt == "VOICE_STATE_DELETE":
            uid = (data.get("user") or {}).get("id")
            if uid:
                if self.roster.self_id and str(uid) == self.roster.self_id:
                    # it's us leaving: dragged, moved by a bot, or disconnected.
                    # Handled after this message so we don't nest requests.
                    self._resync = True
                    return
                self.log(f"Left: {Roster.member_from_voice_state(data)['name']}")
                self.roster.remove(uid)

    def _enter_channel(self, cid, force=False):
        if cid == self.channel_id and not force:
            return
        self._resync = False    # we're settling on a channel now
        self._unsub_channel()
        self.channel_id = cid
        # subscribe first, then fetch the list, so nobody slips through the gap
        for evt in ("VOICE_STATE_CREATE", "VOICE_STATE_DELETE"):
            self._request("SUBSCRIBE", {"channel_id": cid}, evt)
        # talking (v0.5.0, for venue hops) and mute/deafen (v0.6.0). If Discord refuses
        # one, that feature just doesn't react.
        try:
            self._request("SUBSCRIBE", {"channel_id": cid}, "VOICE_STATE_UPDATE")
        except RPCError as e:
            self.log(f"Discord: couldn't watch mutes ({e})")
        for evt in SPEAK_EVENTS:
            try:
                self._request("SUBSCRIBE", {"channel_id": cid}, evt)
            except RPCError as e:
                self.log(f"Discord: couldn't watch who's talking ({e})")
                break
        # a brand-new channel (join-to-create) can briefly fail to load; one retry, and
        # a failure here no longer drops the whole Discord connection
        ch = None
        for attempt in range(2):
            try:
                ch = self._request("GET_CHANNEL", {"channel_id": cid})
                break
            except RPCError as e:
                if attempt:
                    self.log(f"Discord: couldn't load the new channel ({e})")
                    ch = {}
                else:
                    time.sleep(0.5)
        members = [Roster.member_from_voice_state(vs) for vs in ch.get("voice_states") or []]
        self.log(f"In voice: {ch.get('name')} ({len(members)} people)")
        self.roster.set_channel(cid, ch.get("name"), members)

    def _leave_channel(self):
        self._unsub_channel()
        if self.channel_id is not None or self.roster.channel_id is not None:
            self.log("Not in voice")
        self.channel_id = None
        self.roster.clear_channel()

    def _unsub_channel(self):
        if not self.channel_id:
            return
        for evt in ("VOICE_STATE_CREATE", "VOICE_STATE_DELETE", "VOICE_STATE_UPDATE") + SPEAK_EVENTS:
            try:
                self._request("UNSUBSCRIBE", {"channel_id": self.channel_id}, evt)
            except RPCError:
                pass

    # ---- OAuth -------------------------------------------------------------------
    def _ensure_token(self, cid):
        d = self.cfg.section("discord")
        if d.get("access_token") and d.get("expires_at", 0) > time.time() + 60:
            return d["access_token"]
        if d.get("refresh_token"):
            try:
                return self._token_call({"grant_type": "refresh_token", "refresh_token": d["refresh_token"]})
            except Exception as e:
                self.log(f"Discord: refresh failed ({e}), asking again")
        if not d.get("client_secret"):
            raise RPCError("Add your Client Secret in Settings → Discord")
        self.status("auth", "Click Authorize in the Discord popup")
        code = self._request("AUTHORIZE", {"client_id": cid, "scopes": SCOPES}).get("code")
        if not code:
            raise RPCError("Discord didn't return an authorization code")
        return self._token_call({"grant_type": "authorization_code", "code": code,
                                 "redirect_uri": d.get("redirect_uri") or "http://localhost"})

    def _token_call(self, fields):
        d = self.cfg.section("discord")
        body = urllib.parse.urlencode(dict(fields, client_id=d["client_id"].strip(),
                                           client_secret=d["client_secret"].strip())).encode()
        req = urllib.request.Request(TOKEN_URL, data=body, headers={
            "Content-Type": "application/x-www-form-urlencoded",
            "User-Agent": "Callbox (local tool)",
        })
        try:
            with urllib.request.urlopen(req, timeout=15) as r:
                tok = json.loads(r.read())
        except urllib.error.HTTPError as e:
            raise RPCError(f"Token request failed: {e.code} {e.read()[:200].decode(errors='replace')}")
        self.cfg.update("discord", access_token=tok["access_token"],
                        refresh_token=tok.get("refresh_token", d.get("refresh_token", "")),
                        expires_at=int(time.time()) + int(tok.get("expires_in", 3600)))
        return tok["access_token"]

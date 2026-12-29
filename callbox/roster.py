"""Who's in the call, in join order. You are always first."""
import threading


class Roster:
    def __init__(self):
        self.lock = threading.Lock()
        self.self_id = None
        self.channel_id = None
        self.channel_name = None
        self.members = {}   # id -> member dict
        self.seq = 0
        self.listeners = []
        self.speaking = set()       # ids talking right now (v0.5.0)
        self.speak_listeners = []

    # ---- listeners -------------------------------------------------------
    def subscribe(self, fn):
        self.listeners.append(fn)

    def subscribe_speaking(self, fn):
        """fn(set of ids) on every change. Kept apart from the roster so talking
        doesn't rebuild the lineup several times a second."""
        self.speak_listeners.append(fn)

    def _emit_speaking(self):
        with self.lock:
            snap = set(self.speaking)
        for fn in list(self.speak_listeners):
            try:
                fn(snap)
            except Exception as e:
                print("speaking listener error:", e)

    def set_speaking(self, uid, on):
        uid = str(uid)
        with self.lock:
            before = uid in self.speaking
            if on and uid in self.members:
                self.speaking.add(uid)
            else:
                self.speaking.discard(uid)
            changed = before != (uid in self.speaking)
        if changed:
            self._emit_speaking()

    def _drop_speaking_locked(self):
        """Forget talkers who aren't in the call any more. Returns True if any were dropped."""
        gone = {u for u in self.speaking if u not in self.members}
        self.speaking -= gone
        return bool(gone)

    def _emit(self):
        snap = self.snapshot()
        for fn in list(self.listeners):
            try:
                fn(snap)
            except Exception as e:  # a broken listener must not break the roster
                print("roster listener error:", e)

    # ---- helpers -----------------------------------------------------------
    @staticmethod
    def member_from_voice_state(vs):
        user = vs.get("user") or {}
        v = vs.get("voice_state") or {}
        return {
            "id": str(user.get("id")),
            "name": vs.get("nick") or user.get("global_name") or user.get("username") or "?",
            "avatar": user.get("avatar"),
            "demo": False,
            # server or self, either counts (v0.6.0)
            "muted": bool(v.get("mute") or v.get("self_mute") or vs.get("mute")),
            "deafened": bool(v.get("deaf") or v.get("self_deaf")),
        }

    def _add_locked(self, m):
        if m["id"] in self.members:
            self.members[m["id"]].update({k: v for k, v in m.items() if k != "seq"})
            return False
        self.seq += 1
        m = dict(m, seq=self.seq)
        self.members[m["id"]] = m
        return True

    # ---- mutations ---------------------------------------------------------
    def set_self(self, uid):
        with self.lock:
            self.self_id = str(uid) if uid else None
        self._emit()

    def set_channel(self, channel_id, name, members):
        """Entering a channel: everyone already there keeps Discord's listed order."""
        with self.lock:
            demos = {k: v for k, v in self.members.items() if v.get("demo")}
            self.channel_id, self.channel_name = channel_id, name
            self.members = {}
            for m in members:
                self._add_locked(m)
            for d in demos.values():
                self._add_locked(d)
            dropped = self._drop_speaking_locked()
        self._emit()
        if dropped:
            self._emit_speaking()

    def clear_channel(self):
        with self.lock:
            self.channel_id = self.channel_name = None
            self.members = {k: v for k, v in self.members.items() if v.get("demo")}
            dropped = self._drop_speaking_locked()
        self._emit()
        if dropped:
            self._emit_speaking()

    def add(self, m):
        with self.lock:
            changed = self._add_locked(m)
        if changed:
            self._emit()

    def update(self, m):
        """Someone already in the call changed (mute, deafen, name, avatar)."""
        uid = str(m.get("id"))
        with self.lock:
            cur = self.members.get(uid)
            if cur is None:
                return
            changed = any(cur.get(k) != v for k, v in m.items() if k not in ("seq", "demo"))
            if changed:
                cur.update({k: v for k, v in m.items() if k not in ("seq", "demo")})
        if changed:
            self._emit()

    def demo_set(self, uid, **vals):
        """Test people: flip mute/deafen etc. from the app."""
        with self.lock:
            cur = self.members.get(uid)
            if not cur or not cur.get("demo"):
                return
            cur.update(vals)
        self._emit()

    def remove(self, uid):
        with self.lock:
            changed = self.members.pop(str(uid), None) is not None
            dropped = self._drop_speaking_locked()
        if changed:
            self._emit()
        if dropped:
            self._emit_speaking()

    # ---- demo (test the animations without a call) -----------------------
    def demo_add(self):
        with self.lock:
            n = sum(1 for m in self.members.values() if m.get("demo")) + 1
            i = self.seq + 1
            # every other test person gets a long name, so the Long names setting has something to show
            name = f"Test {n}" if n % 2 else f"Test {n} has a really long name"
            self._add_locked({"id": f"demo-{i}", "name": name, "avatar": None, "demo": True})
        self._emit()

    def demo_remove(self, which="random"):
        import random
        with self.lock:
            demos = [m for m in self.members.values() if m.get("demo")]
            if not demos:
                return
            pick = random.choice(demos) if which == "random" else max(demos, key=lambda m: m["seq"])
            self.members.pop(pick["id"], None)
            dropped = self._drop_speaking_locked()
        self._emit()
        if dropped:
            self._emit_speaking()

    def demo_clear(self):
        with self.lock:
            self.members = {k: v for k, v in self.members.items() if not v.get("demo")}
            dropped = self._drop_speaking_locked()
        self._emit()
        if dropped:
            self._emit_speaking()

    # ---- reading -------------------------------------------------------------
    def snapshot(self):
        with self.lock:
            ordered = sorted(self.members.values(), key=lambda m: m["seq"])
            me = [m for m in ordered if m["id"] == self.self_id]
            rest = [m for m in ordered if m["id"] != self.self_id]
            in_call = self.channel_id is not None
            others = len(rest)
            # demo users count as "others" so the lane opens while testing
            return {
                "self_id": self.self_id,
                "in_call": in_call,
                "channel": self.channel_name,
                "members": [dict(m, is_self=(m["id"] == self.self_id)) for m in me + rest],
                "others": others,
                "has_demo": any(m.get("demo") for m in rest),
            }

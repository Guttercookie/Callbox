"""What phones can do through the remote (core part).

The Remote plugin serves the phone page and forwards its calls here as /api/remote/<what>. Core
handles the parts every setup has: who you are (/me), your pictures, the joystick, and Stage Manager
picture resets and bans. Anything else is offered to the plugins that are on (the remote_api hook),
so seats live in Venues and reactions/throws live in Fun.

Also here: the on-stream event log, sound cues for pages/phones, and the shared effects queue.
"""
import base64
import collections
import os
import tempfile
import threading
import time

from .users import Member
from .fun import CONTACT_MS, FLIGHT_MS, HIT_SOUND, ITEMS
from .pictures import clear_uploads, save_upload, uploads_for

STICK_HZ = 30
STICK_STALE = 1.5          # no joystick news for this long = let go
MIC_STALE = 2.0            # no mic levels for this long = back to the normal talking hop
UPLOAD_MAX = 5 * 1024 * 1024
SLOTS = ("idle", "talk", "mute", "deaf")


class RemoteAPI:
    def _remote_init(self):
        self.sticks = {}                                 # discord id -> (x, y, time)
        self.mics = {}                                   # discord id -> (level 0..1, time)
        self._mics_sent = {}
        self.events = collections.deque(maxlen=40)       # on-stream log
        self._event_n = 0
        self._sticks_sent = {}
        self.fxq = collections.deque(maxlen=20)          # effects for the pages (reactions, throws...)
        self.calm = False                                # calm mode: every fun feature paused
        self.spotlight = ""                              # id of whoever has the spotlight ("" = nobody)
        self.last_talk = {}                              # id -> last time they talked (AFK droop)
        self._afk_sent = None
        self._afk_at = 0.0
        self._fx_n = 0
        self._sfx_n = 0
        threading.Thread(target=self._stick_loop, daemon=True, name="sticks").start()

    # ---- event log (also drives the join/leave bubbles) -------------------------------------------
    def event(self, kind, text, pid=None):
        self._event_n += 1
        e = {"n": self._event_n, "t": time.time(), "kind": kind, "text": text, "id": pid or ""}
        if pid:
            m = next((m for m in self.last_snap.get("members", []) if m["id"] == pid), None)
            if m:
                e["pic"] = self._pic_of(m).get("pic", "")
        self.events.append(e)
        self.server.publish_part("events", list(self.events)[-12:])
        if kind in ("join", "leave"):
            self._sfx((kind, 0))
        self.log(text)

    def ban_person(self, pid, who):
        """Ban. If a plugin has an animation for it (Venues' ban hammer), it plays first and the ban
        lands after it. Safe from any thread."""
        wait = max([w for w in self.hooks("ban_wait", pid) if w] or [0])
        if wait:
            self.hooks("ban_swing", pid)
        self.event("ban", f"{who} banned {self._name(pid)}", pid)

        def apply():
            with self.cfg.lock:
                self.users.update_person(pid, blocked=True)
            self._publish()
            self.ui_q.put(("roster", self.last_snap, None))
        if wait:
            t = threading.Timer(wait, apply)
            t.daemon = True
            t.start()
        else:
            apply()

    def _name(self, pid):
        m = next((m for m in self.last_snap.get("members", []) if m["id"] == pid), None)
        rec = self.users.person(pid) or {}
        return self.users.display_name(pid, (m or {}).get("name") or rec.get("name") or "someone")

    # ---- joystick ---------------------------------------------------------------------------------------
    def _stick_loop(self):
        while True:
            time.sleep(1 / STICK_HZ)
            now = time.time()
            out = {}
            for pid, (x, y, t) in list(self.sticks.items()):
                if now - t > STICK_STALE:
                    self.sticks.pop(pid, None)
                    continue
                out[pid] = [round(x, 3), round(y, 3)]
            if out != self._sticks_sent:
                self._sticks_sent = out
                try:
                    self.server.publish_part("sticks", out)
                except Exception:
                    pass
            if now - self._afk_at > 2:
                self._afk_at = now
                self._afk_tick(now)
            # mic bounce: fresh levels for people who aren't muted/deafened in Discord
            quiet = {m["id"] for m in self.last_snap.get("members", []) if m.get("muted") or m.get("deafened")}
            mics = {}
            for pid, (lv, t) in list(self.mics.items()):
                if now - t > MIC_STALE:
                    self.mics.pop(pid, None)
                elif pid not in quiet:
                    mics[pid] = round(lv, 2) if now - t < 0.4 else 0.0   # gap in levels = quiet, not "off"
            if mics != self._mics_sent:
                self._mics_sent = mics
                try:
                    self.server.publish_part("mics", mics)
                except Exception:
                    pass

    # ---- the API ---------------------------------------------------------------------------------------------
    def _actor(self, uid):
        if uid and uid == self.last_snap.get("self_id"):
            return "admin"
        if self.users.is_sm(uid):
            return "sm"
        if self.users.is_friend(uid):
            return "friend"
        return "everyone"

    def _remote_api(self, method, path, query, body):
        uid = str(body.get("uid") or query.get("uid") or "")
        if not uid:
            return 400, {"error": "who?"}
        if self.users.is_blocked(uid):
            return 403, {"error": "banned"}
        what = path[len("/remote/"):]
        if what == "me":
            return 200, self._remote_me(uid, query)
        if what == "mic":
            now = time.time()
            levels = body.get("levels") if isinstance(body.get("levels"), dict) else {}
            for pid, lv in levels.items():
                pid = str(pid)
                if pid.isdigit() and not self.users.is_blocked(pid):
                    try:
                        self.mics[pid] = (max(0.0, min(1.0, float(lv))), now)
                    except (TypeError, ValueError):
                        pass
            return 200, {"ok": True}
        if what == "stick":
            try:
                x, y = float(body.get("x", 0)), float(body.get("y", 0))
            except (TypeError, ValueError):
                return 400, {"error": "bad"}
            self.sticks[uid] = (max(-1.0, min(1.0, x)), max(-1.0, min(1.0, y)), time.time())
            return 200, {"ok": True}
        if what == "picture":
            return self._remote_picture(uid, body)
        if what == "picture_reset":
            clear_uploads(uid)
            self.pictures.forget_person(uid)
            self._publish()
            self.event("picture", f"{self._name(uid)} went back to their profile picture", uid)
            return 200, {"ok": True}
        if what == "sm":
            return self._remote_sm(uid, body)
        if what == "fx":
            return self._remote_fx(uid, body)
        if what == "outfit":
            return self._remote_outfit(uid, body)
        if self.calm and what in ("fun", "touch_answer", "sign"):
            return 403, {"error": "Calm mode is on right now."}
        if what == "motion":
            from . import motion as mo
            with self.cfg.lock:
                self.users.update_person(uid, motion=mo.clean(body.get("motion")) if body.get("motion") else {})
            self._publish()
            return 200, {"ok": True, "motion": self._motion_menu(uid)}
        res = self.hook_first("remote_api", uid, what, body, query)
        if res is not None:
            return res
        return 404, {"error": "That's turned off right now."}

    # ---- effects for the pages, and their sounds ----------------------------------------------------
    def _fx(self, d):
        self._fx_n += 1
        d = dict(d, n=self._fx_n, t=time.time())
        self.fxq.append(d)
        self.server.publish_part("fx", list(self.fxq)[-8:])
        k = d["kind"]
        if k == "react":
            self._sfx(("react", 0))
        elif k in ("poke", "high5"):
            self._sfx((k, CONTACT_MS))
        elif k in ("hug", "kiss"):
            self._sfx((k, CONTACT_MS))
        elif k == "throw":
            it = ITEMS[d["item"]]
            self._sfx(("throw", 0), (HIT_SOUND[it["cam"] if d["to"] == "cam" else it["hit"]], FLIGHT_MS))
        elif k == "ovation":
            self._sfx(("ovation", 0))

    def _sfx(self, *pairs):
        """Sounds for phones (and the venue page if it's set to play them). Only slots with a file."""
        st = self.venues.settings()
        out = []
        for key, delay in pairs:
            url = self._media_url(f"sfx/{key}", st.get(f"sfx_{key}"))
            if url:
                out.append({"key": key, "url": url, "delay": delay})
        if out:
            self._sfx_n += 1
            self.server.publish_part("sfx", {"n": self._sfx_n, "t": time.time(), "list": out,
                                             "volume": float(st.get("sfx_volume", 0.8))})

    def _members(self):
        return [Member(m["id"], m.get("seq", 0), m["name"], bool(m.get("is_self")))
                for m in self.last_snap.get("members", [])]

    # ---- what a phone sees ---------------------------------------------------------------------------
    def _remote_me(self, uid, query):
        snap = self.last_snap
        here = {m["id"]: m for m in snap.get("members", [])}
        m = here.get(uid) or {"id": uid, "name": query.get("name", ""), "avatar": query.get("avatar") or None}
        actor = self._actor(uid)
        with self.cfg.lock:
            st = self.venues.settings()
            out = {"role": actor, "here": uid in here, "pics": self._pic_of(m),
                   "uploaded": sorted(uploads_for(uid)),
                   "plugins": [p.id for p in self.plugins_on],
                   # plugins fill these in when they're on (the phone hides what's missing)
                   "venue": None, "swaps_in": [], "swaps_out": [], "fun": {"on": False},
                   "stick": self._media_url("stick", st.get("stick_image")) or "/assets/stick.png",
                   "stick_len": st.get("stick_len", 0.75), "joystick_strip": bool(st.get("joystick_strip", True))}
            if actor in ("sm", "admin"):
                out["people"] = [{"id": p["id"], "name": self._name(p["id"]), "pic": self._pic_of(p)["pic"],
                                  "role": self.users.role_of(p["id"]), "banned": self.users.is_blocked(p["id"]),
                                  "seat": "", "motion_override": (self.users.person(p["id"]) or {}).get("motion_override") or {}}
                                 for p in snap.get("members", []) if not p.get("is_self")]
                out["venues"] = []
                out["motion_everyone"] = (self.cfg.data.get("motion") or {}).get("everyone") or {}
                sid = snap.get("self_id")
                out["host"] = {"id": sid, "name": self._name(sid)} if sid else None
            out["effects"] = self._fx_menu(uid)
            out["calm"] = self.calm
            out["spotlight"] = self.spotlight
            out["outfits"] = self._outfits_of(uid)
            out["motion"] = self._motion_menu(uid)
            self.hooks("remote_me", uid, here, out)
        self._count_remote_day(uid)
        return out

    def _motion_menu(self, uid):
        from . import motion as mo
        rec = self.users.person(uid) or {}
        vals, locked = self._motion_of(uid)
        return {"mine": mo.clean(rec.get("motion")), "showing": vals, "locked": locked}

    def promo_pick(self):
        """A random person in the call (not banned) to show off an effect on; you if nobody else."""
        import random
        snap = self.last_snap
        pool = [m for m in snap.get("members", []) if not self.users.is_blocked(m["id"])]
        others = [m for m in pool if not m.get("is_self")]
        if others or pool:
            return random.choice(others or pool)
        sid = snap.get("self_id")
        if sid:
            rec = self.users.person(sid) or {}
            return {"id": sid, "name": rec.get("name", ""), "avatar": rec.get("avatar")}
        return {"id": "demo-0", "name": "Callbox", "demo": True}

    def promo_example(self, fx, member=None):
        """Someone's puppet wearing an effect, for the remote's promo. None while it's still being baked
        (the promo waits, so it never pops in half-made)."""
        me = member or self.promo_pick()
        res = self.pictures.get(me, fx_override=fx)
        if not res or res.get("baking"):
            return None
        base = f"http://127.0.0.1:{self.cfg.get('strip', 'port')}"
        st = self.venues.settings()
        stick = self._media_url("stick", st.get("stick_image")) or "/assets/stick.png"
        pick = {k: res.get(k, "") for k in ("art", "edge", "glow")}
        return {**{k: (base + v if v else "") for k, v in pick.items()}, "fx": res.get("fx") or {},
                "stick": base + stick, "css": base + "/layers.css"}

    # ---- stage: calm mode, spotlight, AFK -----------------------------------------------------------
    def _stage_state(self):
        return {"calm": self.calm, "spotlight": self.spotlight, "afk": sorted(self._afk_sent or [])}

    def set_calm(self, on, who="Host"):
        if bool(on) == self.calm:
            return
        self.calm = bool(on)
        self.event("calm", f"{who} {'turned on calm mode' if on else 'turned off calm mode'}")
        self.server.publish_part("stage", self._stage_state())
        self.ui_q.put(("calm", None, None))

    def set_spotlight(self, pid, who="Host"):
        pid = str(pid or "")
        if pid == self.spotlight:
            pid = ""                         # spotlighting them again takes it away
        self.spotlight = pid
        if pid:
            self.event("spotlight", f"{who} put the spotlight on {self._name(pid)}", pid)
        self.server.publish_part("stage", self._stage_state())

    def _afk_tick(self, now):
        mins = float(self.venues.settings().get("afk_minutes", 10) or 0)
        afk = []
        if mins > 0:
            for m in self.last_snap.get("members", []):
                pid = m["id"]
                if m.get("is_self"):
                    continue
                last = self.last_talk.setdefault(pid, now)       # joining counts as "just here"
                if now - last >= mins * 60:
                    afk.append(pid)
        if afk != self._afk_sent:
            self._afk_sent = afk
            try:
                self.server.publish_part("stage", self._stage_state())
            except Exception:
                pass

    # ---- outfits: saved effect + motion combos ------------------------------------------------------
    OUTFIT_SLOTS = 4

    def _outfits_of(self, uid):
        rec = self.users.person(uid) or {}
        out = list(rec.get("outfits") or [])[:self.OUTFIT_SLOTS]
        return out + [None] * (self.OUTFIT_SLOTS - len(out))

    def _remote_outfit(self, uid, body):
        from . import effects as fxm, motion as mo
        try:
            slot = int(body.get("slot"))
        except (TypeError, ValueError):
            return 400, {"error": "Which slot?"}
        if not 0 <= slot < self.OUTFIT_SLOTS:
            return 400, {"error": "Which slot?"}
        act = body.get("action")
        with self.cfg.lock:
            rec = self.users.person(uid) or {}
            outfits = self._outfits_of(uid)
            if act == "save":
                name = str(body.get("name") or f"Outfit {slot + 1}").strip()[:24] or f"Outfit {slot + 1}"
                outfits[slot] = {"name": name, "fx": fxm.clean(rec.get("fx")), "motion": mo.clean(rec.get("motion"))}
            elif act == "delete":
                outfits[slot] = None
            elif act == "wear":
                o = outfits[slot]
                if not o:
                    return 404, {"error": "That slot is empty."}
                self.users.update_person(uid, fx=fxm.clean(o.get("fx")), motion=mo.clean(o.get("motion")))
            else:
                return 400, {"error": "bad"}
            self.users.update_person(uid, outfits=outfits)
        if act == "wear":
            self.pictures.forget_person(uid)
            self._publish()
        return 200, {"ok": True, "outfits": self._outfits_of(uid)}

    # ---- edge effects ---------------------------------------------------------------------------------
    def _fx_menu(self, uid):
        """What the phone's Effects section shows: every option, whether it's on, and what unlocks it."""
        from . import effects as fxm
        rec = self.users.person(uid) or {}
        allowed, locks = self._fx_settings()
        mine = fxm.unlocked_for(rec, locks, is_host=uid == self.last_snap.get("self_id"))
        opts = []
        for group, ids in (("motion", fxm.MOTIONS), ("shape", fxm.SHAPES), ("color", fxm.COLORS),
                           ("flair", fxm.FLAIRS)):
            for o in ids:
                base = o in fxm.OPEN
                if not base and not allowed.get(o, True):
                    continue                                   # host switched it off: not offered
                opts.append({"id": o, "group": group, "label": fxm.LABELS[o],
                             "open": base or o in mine,
                             "need": "" if base or o in mine else fxm.lock_text(o, locks, rec)})
        return {"pick": fxm.clean(rec.get("fx")), "showing": fxm.clean(rec.get("fx"), allowed, mine),
                "options": opts}

    def _remote_fx(self, uid, body):
        from . import effects as fxm
        want = body.get("fx")
        if not isinstance(want, dict):
            return 400, {"error": "bad"}
        with self.cfg.lock:
            self.users.update_person(uid, fx=fxm.clean(want))     # their pick (locked parts wait until unlocked)
        self.pictures.forget_person(uid)
        self._publish()
        return 200, {"ok": True, "effects": self._fx_menu(uid)}

    def _count_remote_day(self, uid):
        day = time.strftime("%Y-%m-%d")
        with self.cfg.lock:
            rec = self.users.person(uid)
            if rec is None:
                rec = self.users.data["people"].setdefault(str(uid), {})
            st = rec.setdefault("stats", {})
            days = st.setdefault("remote_days", [])
            if day not in days:
                days.append(day)
                del days[:-400]
                self.cfg.save()

    def _remote_picture(self, uid, body):
        slot = body.get("slot")
        if slot not in SLOTS:
            return 400, {"error": "Pick idle, talking, muted or deafened."}
        try:
            raw = base64.b64decode(body.get("data") or "", validate=True)
        except Exception:
            return 400, {"error": "That file didn't come through."}
        if not raw or len(raw) > UPLOAD_MAX:
            return 413, {"error": "Pictures can be up to 5 MB."}
        fd, tmp = tempfile.mkstemp(suffix=".img")
        try:
            with os.fdopen(fd, "wb") as f:
                f.write(raw)
            try:
                save_upload(uid, slot, tmp)
            except Exception:
                return 400, {"error": "That isn't a picture we can use (PNG, JPG, WebP or GIF)."}
        finally:
            try:
                os.remove(tmp)
            except OSError:
                pass
        self.pictures.forget_person(uid)
        self._publish()
        label = {"idle": "picture", "talk": "talking picture", "mute": "muted picture", "deaf": "deafened picture"}[slot]
        self.event("picture", f"{self._name(uid)} changed their {label}", uid)
        return 200, {"ok": True}

    def _remote_sm(self, uid, body):
        actor = self._actor(uid)
        if actor not in ("sm", "admin"):
            return 403, {"error": "Stage Managers only."}
        action, pid = body.get("action"), str(body.get("pid") or "")
        who = self._name(uid)
        if action == "reset" and pid:
            clear_uploads(pid)
            self.pictures.forget_person(pid)
            self._publish()
            self.event("picture", f"{who} reset {self._name(pid)}'s picture", pid)
            return 200, {"ok": True}
        if action == "ban" and pid:
            if pid == self.last_snap.get("self_id") or (actor == "sm" and self.users.is_friend(pid)):
                return 403, {"error": "Friends and Stage Managers can only be banned by the host."}
            self.ban_person(pid, who)
            self.notify("Banned from Callbox", f"{who} banned {self._name(pid)} from their phone.")
            return 200, {"ok": True}
        if action == "calm":
            self.set_calm(bool(body.get("on")), who)
            return 200, {"ok": True}
        if action == "spotlight":
            self.set_spotlight(pid, who)
            return 200, {"ok": True}
        if action == "motion":
            # pid "" = everyone; values {} = clear
            self.set_motion_override(pid, body.get("values") or {}, who)
            return 200, {"ok": True}
        res = self.hook_first("sm_action", uid, actor, action, pid, body)
        if res is not None:
            return res
        if not pid and action != "venue":
            return 400, {"error": "Who?"}
        return 400, {"error": "Unknown action."}

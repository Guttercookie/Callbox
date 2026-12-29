"""Stage → Fun (v0.10.0, a section since 1.2.0): what people can do from the phone's Fun tab, item pictures, sounds, tests."""
from __future__ import annotations

import os
import random
import tkinter as tk
from tkinter import filedialog, ttk

import math
import re
import secrets
import time

from callbox.fun import ITEMS, SOUNDS, reaction_list
from callbox.venues import SETTINGS

PIC_TYPES = [("Pictures", "*.png *.webp *.gif"), ("All files", "*.*")]
SFX_TYPES = [("Sounds", "*.wav *.mp3 *.ogg"), ("All files", "*.*")]
from callbox.theme import T
from callbox.ui_shell import S, H, Tip, shown
PANEL, FIELD, FG, DIM, HOVER = T["panel"], T["field"], T["fg"], T["dim"], T["hover"]
FONT, FONT_B = T["font"], T["font_bold"]

SEC = (lambda v: f"{v:g} s")
PCT = (lambda v: f"{v * 100:.0f}%")
FUN_FIELDS = (
    H("Phone Fun tab"),
    S("fun_on", "Fun tab on the remote", "bool"),
    S("reactions", "Reactions", "str", "Emoji people can pop over their puppet, separated by spaces", words="emoji"),
    S("sign_seconds", "How long a sign stays up", "float", rng=(2, 30), step=1, fmt=SEC),
    S("sign_block", "Words signs can't have", "str", "Comma-separated. Links are never allowed on signs.",
      words="filter blocked"),
    S("fun_log", "Throws and pokes show in the Call Log", "bool"),
    S("cd_react", "Wait between reactions", "float", rng=(0, 30), step=0.5, fmt=SEC, adv=True, words="cooldown"),
    S("cd_poke", "Wait between pokes / high-fives / hugs", "float", rng=(0, 60), step=1, fmt=SEC, adv=True,
      words="cooldown"),
    S("cd_sign", "Wait between signs", "float", rng=(0, 120), step=1, fmt=SEC, adv=True, words="cooldown"),
    S("cd_throw", "Wait between throws", "float", rng=(0, 60), step=1, fmt=SEC, adv=True, words="cooldown"),
    S("poke_limit", "Pokes before \"mute their pokes?\"", "int", rng=(1, 20), adv=True,
      tip="That many pokes from one person within the poke window asks the person being poked if they want to "
          "mute that person's pokes."),
    S("poke_window", "Poke window", "float", rng=(5, 120), step=5, fmt=SEC, adv=True),
    S("touch_wait", "Time to answer a high-five / hug", "float", rng=(2, 30), step=1, fmt=SEC, adv=True,
      tip="High-fives only happen if both press it within this time. Hugs are an offer the other person accepts."),
    H("Your cam"),
    S("cam_throws", "People can throw things at my cam", "bool", "Needs the Call Splats browser source: full canvas, "
      "on top of everything", words="splat"),
    S("cam_source", "Cam source", "custom", "Blank = the first source with \"cam\" or \"obsbot\" in its name",
      build=None, words="camera obsbot"),
    S("splat_seconds", "Splats stay on the cam", "float", "They slide down, then fade", rng=(1, 30), step=0.5,
      fmt=SEC),
    H("Standing ovation"),
    S("ovation", "Lots of 👏 at once makes everyone bounce", "bool", words="clap"),
    S("ovation_people", "At least this many people", "int", rng=(1, 20), adv=True, words="ovation"),
    S("ovation_share", "…and this share of the call", "float", rng=(0, 1), step=0.05, fmt=PCT, adv=True,
      words="ovation"),
    S("ovation_window", "Within", "float", rng=(1, 15), step=0.5, fmt=SEC, adv=True, words="ovation"),
    H("Sounds"),
    S("sfx_stream", "Also play sounds on stream (Call Venue source)", "bool",
      tip="Tick \"Control audio via OBS\" on the Call Venue source. Phones with the remote open always play them "
          "(each phone has its own mute)."),
    S("sfx_volume", "Volume", "float", rng=(0, 1), step=0.05, fmt=PCT),
)


class FunMixin:
    def _sec_fun(self, s):
        st = self.venues.settings()
        defs = []
        for d in FUN_FIELDS:
            if d.get("key") == "cam_source":
                d = dict(d, build=self._cam_source_box)
            defs.append(d)
        self.cards(s, self._puppet_store(), defs)
        self.root.after(1000, self._cam_status_tick)
        f = s.body

        def head(text):
            tk.Label(f, text=text, bg=PANEL, fg=T["accent"], font=(FONT_B, T["font_size"]), anchor="w"
                     ).pack(fill="x", pady=(12, 0))

        # ---- sound slots
        head("Sound files")
        self.note(f, "Silent until you pick a file (.wav, .mp3 or .ogg). Test plays it on phones with the remote "
                     "open (and on stream if that's on).")
        self.f_files = {}
        for key, label in SOUNDS:
            var = tk.StringVar()
            self.f_files[f"sfx_{key}"] = (var, "none")
            self.slot(f, label, var, lambda k=f"sfx_{key}", l=label: self._pick_fun_file(k, l, SFX_TYPES),
                      lambda k=f"sfx_{key}": self._set_fun_file(k, ""), test=lambda k=key: self._sfx((k, 0)),
                      tab="stage", section="Fun", words="sound sfx")

        # ---- throwables per venue
        head("What can be thrown where")
        self.f_throw_grid = ttk.Frame(f, style="Panel.TFrame")
        self.f_throw_grid.pack(anchor="w")
        self._fill_throw_grid()
        self.note(f, "New venues guess from their name (classroom: airplane + spitwad, theater: rose + tomato).")
        self.index_item("stage", "Fun", "What can be thrown where", "per venue", "throw items")

        # ---- item pictures
        head("Item pictures")
        self.note(f, "Optional transparent PNGs, about 256×256. Planes face right. Splats are what sticks to the cam.")
        for key, it in ITEMS.items():
            dflt = f"{it['emoji']} (default)" if it["emoji"] else "paper ball (default)"
            for k, label, d in ((f"item_{key}_image", it["label"], dflt),
                                (f"item_{key}_splat", f"{it['label']} splat", "blob (default)")):
                if k.endswith("_splat") and not it.get("blob"):
                    continue
                var = tk.StringVar()
                self.f_files[k] = (var, d)
                self.slot(f, label, var, lambda k=k, l=label: self._pick_fun_file(k, l, PIC_TYPES),
                          lambda k=k: self._set_fun_file(k, ""), tab="stage", section="Fun", words="item picture")

        # ---- tests
        head("Try it")
        t = self.flow(f)
        ttk.Button(t, text="Throw at someone", command=lambda: self._fun_test("person"))
        ttk.Button(t, text="Throw at my cam", command=lambda: self._fun_test("cam"))
        ttk.Button(t, text="Poke", command=lambda: self._fun_test("poke"))
        ttk.Button(t, text="High-five", command=lambda: self._fun_test("high5"))
        ttk.Button(t, text="React", command=lambda: self._fun_test("react"))
        ttk.Button(t, text="Ovation", command=lambda: self._fx({"kind": "ovation"}))
        ttk.Button(t, text="Hug", command=lambda: self._fun_test("hug"))
        ttk.Button(t, text="Kiss", command=lambda: self._fun_test("kiss"))
        self.note(f, "Uses test people (Home → Test people) in the venue that's showing in OBS.")
        self.index_item("stage", "Fun", "Try it (test throws, pokes, hugs)", "", "test")
        self.note(f, "Kisses are turned on per person, on their page (People).")
        self._show_fun_files()

    def _cam_source_box(self, parent):
        var = tk.StringVar(value=str(self.venues.settings().get("cam_source") or ""))
        box = tk.Frame(parent, bg=PANEL)
        cb = ttk.Combobox(box, textvariable=var, width=22,
                          postcommand=lambda: cb.configure(
                              values=[""] + list(getattr(getattr(self, "obs", None), "sources_here", []))))
        cb.pack(anchor="w")
        commit = lambda _e=None: self._set_puppet("cam_source", var.get().strip())
        cb.bind("<<ComboboxSelected>>", commit)
        cb.bind("<Return>", commit)
        cb.bind("<FocusOut>", commit)
        self.f_cam_status = getattr(self, "f_cam_status", None) or tk.StringVar()
        lbl = tk.Label(box, textvariable=self.f_cam_status, bg=PANEL, fg=DIM, font=(T["font"], T["font_size"] - 1),
                       justify="left", anchor="w")
        lbl.pack(anchor="w")
        box.bind("<Configure>", lambda e: shown(lbl) and lbl.configure(wraplength=max(150, e.width - 4)))
        return box

    def _fun_sources(self, base):
        return [("Call Splats", base + "/splat")]

    def _fun_obs_add(self, base):
        return [{"name": "Call Splats", "url": base + "/splat", "place": "full", "on": True,
                 "why": "Draws what people throw at your cam."}]

    def _person_kisses(self, s):
        """A person's page → Kisses: on/off and who they can kiss (no accept needed)."""
        self.note(s.body, "Off for everyone until you (or a Stage Manager, from the phone) turn them on. They can only "
                          "kiss the people ticked here, and those need no accept. Usually both people have each other.")
        self.k_on = tk.BooleanVar()
        ttk.Checkbutton(s.body, text="Kisses on", variable=self.k_on, command=self._kiss_save).pack(anchor="w", pady=(4, 0))
        self.k_list = tk.Listbox(s.body, selectmode="multiple", height=6, exportselection=False,
                                 bg=T["field"], fg=T["fg"], selectbackground=T["accent"], borderwidth=0,
                                 highlightthickness=0)
        self.k_list.pack(fill="x", pady=(6, 0))
        self.k_list.bind("<<ListboxSelect>>", lambda _e: self._kiss_save())
        self.index_item("person", "Kisses", "Kisses on / who they can kiss", "", "kiss")
        return self._kiss_load

    def _kiss_people(self, box):
        snap = self.last_snap
        here = {m["id"]: m["name"] for m in snap.get("members", []) if not m.get("demo")}
        ids = list(here) + [i for i in self.users.saved_ids() if i not in here]
        self.k_ids = {}
        for uid in ids:
            label = self.users.display_name(uid, here.get(uid) or (self.users.person(uid) or {}).get("name") or uid)
            self.k_ids[label + ("  (you)" if uid == snap.get("self_id") else "")] = uid
        if box is not None:
            box["values"] = list(self.k_ids)

    def _kiss_load(self):
        uid = self.person_uid
        if not uid:
            return
        self._kiss_people(None)
        rec = self.users.person(uid) or {}
        self.k_on.set(bool(rec.get("kiss")))
        self.k_list.delete(0, "end")
        self._k_list_ids = [i for i in self.k_ids.values() if i != uid]
        names = {v: k for k, v in self.k_ids.items()}
        for i, pid in enumerate(self._k_list_ids):
            self.k_list.insert("end", names[pid])
            if pid in (rec.get("kiss_list") or []):
                self.k_list.selection_set(i)

    def _kiss_save(self):
        uid = self.person_uid
        if not uid:
            return
        lst = [self._k_list_ids[i] for i in self.k_list.curselection()]
        with self.cfg.lock:
            self.users.update_person(uid, kiss=bool(self.k_on.get()), kiss_list=lst)

    def _cam_status_tick(self):
        if not getattr(self, "f_cam_status", None):
            return
        o = getattr(self, "obs", None)
        if o is None:
            self.root.after(1000, self._cam_status_tick)
            return
        if o.cam_rect:
            x, y, w, h = o.cam_rect
            txt = f"Found \"{o.cam_found}\" at {int(x * 100)}%, {int(y * 100)}% ({int(w * 100)}% wide)."
        elif not o.cam_name:
            txt = "Blank = the first source with \"cam\" or \"obsbot\" in its name. Not found in the scene OBS is showing."
        else:
            txt = f"\"{o.cam_name}\" isn't showing in the scene OBS is on, so the Cam target is hidden on phones."
        if self.f_cam_status.get() != txt:
            self.f_cam_status.set(txt)
        self.root.after(1000, self._cam_status_tick)

    def _pick_fun_file(self, key, title, types):
        p = filedialog.askopenfilename(parent=self.root, title=title, filetypes=types)
        if p:
            self._set_fun_file(key, os.path.normpath(p))

    def _set_fun_file(self, key, path):
        self._set_puppet(key, path)
        self._show_fun_files()

    def _show_fun_files(self):
        st = self.venues.settings()
        for key, (var, default) in getattr(self, "f_files", {}).items():
            p = st.get(key) or ""
            var.set(os.path.basename(p) + ("" if os.path.isfile(p) else "  (missing)") if p else default)

    def _fill_throw_grid(self):
        g = getattr(self, "f_throw_grid", None)
        if g is None:
            return
        for w in g.winfo_children():
            w.destroy()
        names = self.venues.names()
        if not names:
            ttk.Label(g, text="Add a venue in Stage → Venues first.", style="Dim.TLabel").grid(row=0, column=0)
            return
        for c, (key, it) in enumerate(ITEMS.items(), start=1):
            h = ttk.Label(g, text=it["emoji"] or it["label"].split()[0], style="Panel.TLabel")
            h.grid(row=0, column=c, padx=6)
            Tip(h, it["label"])
        self.f_throw_vars = {}
        for rr, name in enumerate(names, start=1):
            ttk.Label(g, text=name, style="Panel.TLabel").grid(row=rr, column=0, sticky="w", padx=(0, 8))
            have = self.venues.get(name).get("throwables", [])
            for c, key in enumerate(ITEMS, start=1):
                var = tk.BooleanVar(value=key in have)
                ttk.Checkbutton(g, variable=var, command=lambda n=name: self._save_throwables(n)
                                ).grid(row=rr, column=c)
                self.f_throw_vars[(name, key)] = var

    def _save_throwables(self, name):
        keep = [k for k in ITEMS if self.f_throw_vars[(name, k)].get()]
        with self.cfg.lock:
            self.venues.update(name, throwables=keep)
        self._publish()

    def _fun_test(self, what):
        name, v = self._active_venue()
        members = [m for m in self.last_snap.get("members", []) if not self.users.is_blocked(m["id"])]
        demo = [m for m in members if m.get("demo")] or [m for m in members if not m.get("is_self")]
        if not name or not demo:
            self.log("Fun test: switch to a venue scene with test people in it (Home → Test people → + Join).")
            return
        a = random.choice(demo)
        others = [m for m in members if m["id"] != a["id"]]
        b = random.choice(others) if others else None
        if what == "react":
            self._fx({"kind": "react", "from": a["id"], "emoji": random.choice(["👏", "😂", "😮", "🔥"])})
            return
        if what in ("poke", "high5", "hug", "kiss"):
            if b:
                self._fx({"kind": what, "from": a["id"], "to": b["id"]})
            return
        items = v.get("throwables") or []
        if not items:
            self.log(f"Fun test: nothing can be thrown in {name}. Tick some items under \"What can be thrown where\".")
            return
        to = "cam" if what == "cam" else (b["id"] if b else None)
        if to and not self.throw_fx(a["id"], to, random.choice(items)):
            self.log("Fun test: can't find your cam source in the scene OBS is showing (Stage → Fun → Cam source).")

    # ---- plugin hooks ------------------------------------------------------------------------------------
    def _fun_init(self):
        self._fun_last = {}                              # (discord id, kind) -> time
        self._touch_pending = {}                         # id -> {kind, from, to, until}
        self._pokes = {}                                 # (from, to) -> [times]
        self._poke_spam = {}                             # to -> {from: time} people who keep poking them
        self._claps = {}                                 # discord id -> time of their last clap
        self._last_ovation = 0.0

    def _fun_remote_api(self, uid, what, body, query):
        if what == "fun":
            return self._remote_fun(uid, body)
        if what == "touch_answer":
            return self._touch_answer(uid, str(body.get("id") or ""), bool(body.get("yes")))
        if what == "mute_pokes":
            pid = str(body.get("pid") or "")
            with self.cfg.lock:
                muted = set((self.users.person(uid) or {}).get("poke_muted") or [])
                muted.add(pid) if body.get("mute", True) else muted.discard(pid)
                self.users.update_person(uid, poke_muted=sorted(muted))
            self._poke_spam.get(uid, {}).pop(pid, None)
            return 200, {"ok": True}
        return None

    def _fun_stage(self):
        """Who can be poked/hugged/etc. right now: the puppets in the venue OBS is on, or (no venue
        showing) everyone on the strip."""
        name, v = self._active_venue()
        if v:
            return self._on_stage()
        return {m["id"] for m in self.last_snap.get("members", []) if not self.users.is_blocked(m["id"])}

    # ---- touch actions (poke, high-five, hug, kiss) -------------------------------------------------
    def _can_kiss(self, uid, to):
        rec = self.users.person(uid) or {}
        return bool(rec.get("kiss")) and to in (rec.get("kiss_list") or [])

    def _touch(self, uid, to, kind, now, st):
        """Returns a response to send instead of the usual ok, or None to carry on (it happened)."""
        me, them = self._name(uid), self._name(to)
        log = st.get("fun_log", True)
        wait = float(st.get("touch_wait", 6) or 6)
        if kind == "poke":
            if uid in ((self.users.person(to) or {}).get("poke_muted") or []):
                return 403, {"error": f"{them} muted your pokes."}
            times = [t for t in self._pokes.get((uid, to), []) if now - t <= float(st.get("poke_window", 30))]
            times.append(now)
            self._pokes[(uid, to)] = times
            if len(times) > int(st.get("poke_limit", 4) or 4):
                self._poke_spam.setdefault(to, {})[uid] = now
            self._fx({"kind": "poke", "from": uid, "to": to})
            if log:
                self.event("poke", f"{me} poked {them}", uid)
            return None
        if kind == "kiss":
            if not self._can_kiss(uid, to):
                return 403, {"error": "Kisses aren't turned on for you two."}
            self._fx({"kind": "kiss", "from": uid, "to": to})
            if log:
                self.event("kiss", f"{me} kissed {them}", uid)
            return None
        if kind == "high5":
            # both have to press it: if they already asked us, it happens now
            back = next((k for k, p in self._touch_pending.items() if p["kind"] == "high5" and p["from"] == to
                         and p["to"] == uid and p["until"] > now), None)
            if back:
                self._touch_pending.pop(back, None)
                self._fx({"kind": "high5", "from": to, "to": uid})
                if log:
                    self.event("high5", f"{them} and {me} high-fived", uid)
                return None
        # high-five (first press) or hug: an offer the other person answers on their phone
        tid = secrets.token_hex(4)
        self._touch_pending = {k: p for k, p in self._touch_pending.items() if p["until"] > now}
        self._touch_pending[tid] = {"kind": kind, "from": uid, "to": to, "until": now + wait}
        self._fun_last[(uid, "poke")] = now
        label = "high-five" if kind == "high5" else "hug"
        return 200, {"ok": True, "waiting": True, "msg": f"Waiting for {them} to {'high-five back' if kind == 'high5' else 'accept the hug'}…",
                     "wait": float(st.get("cd_poke", 0) or 0), "seconds": wait, "label": label}

    def _fun_sm_action(self, uid, actor, action, pid, body):
        """Stage Managers turn kisses on/off for someone and set who they can kiss without asking."""
        if action != "kiss" or not pid:
            return None
        here = {m["id"] for m in self.last_snap.get("members", [])}
        lst = [str(x) for x in (body.get("list") or []) if str(x).isdigit() and str(x) != pid]
        with self.cfg.lock:
            self.users.update_person(pid, kiss=bool(body.get("on")), kiss_list=lst)
        self.event("kiss", f"{self._name(uid)} {'turned on' if body.get('on') else 'turned off'} kisses for {self._name(pid)}",
                   pid if pid in here else None)
        return 200, {"ok": True}

    def _touch_answer(self, uid, tid, yes):
        p = self._touch_pending.get(tid)
        if not p or p["to"] != uid or p["until"] < time.time():
            return 404, {"error": "That's not waiting anymore."}
        self._touch_pending.pop(tid, None)
        if yes:
            self._fx({"kind": p["kind"], "from": p["from"], "to": uid})
            if self.venues.settings().get("fun_log", True):
                verb = "high-fived" if p["kind"] == "high5" else "hugged"
                self.event(p["kind"], f"{self._name(p['from'])} {verb} {self._name(uid)}", uid)
        return 200, {"ok": True}

    def _touch_info(self, uid):
        now = time.time()
        rec = self.users.person(uid) or {}
        return {
            "incoming": [{"id": k, "kind": p["kind"], "from": self._name(p["from"]), "from_id": p["from"],
                          "left": round(p["until"] - now, 1)}
                         for k, p in self._touch_pending.items() if p["to"] == uid and p["until"] > now],
            "spam": [{"id": f, "name": self._name(f)} for f, t in (self._poke_spam.get(uid) or {}).items()
                     if now - t < 120],
            "kiss": (rec.get("kiss_list") or []) if rec.get("kiss") else [],
            "muted": rec.get("poke_muted") or [],
        }

    def _fun_remote_me(self, uid, here, out):
        name, v = self._active_venue()
        out["fun"] = self._fun_info(uid, here, v, self.venues.settings())
        out["fun"]["touch"] = self._touch_info(uid)
        for p in out.get("people") or []:            # Stage Managers see who has kisses on
            rec = self.users.person(p["id"]) or {}
            p["kiss"] = bool(rec.get("kiss"))
            p["kiss_list"] = rec.get("kiss_list") or []

    # ---- what phones can do ------------------------------------------------------------------------------
    def _fun_info(self, uid, here, v, st):
        items = []
        for key in (v or {}).get("throwables", []):
            it = ITEMS[key]
            items.append({"key": key, "label": it["label"], "emoji": it["emoji"], "blob": it.get("blob", ""),
                          "pic": self._media_url(f"item/{key}", st.get(f"item_{key}_image"))})
        stage = self._fun_stage()
        people = [{"id": p["id"], "name": self._name(p["id"]), "pic": self._pic_of(p)["pic"]}
                  for p in here.values() if p["id"] != uid and p["id"] in stage]
        sfx = [u for u in (self._media_url(f"sfx/{k}", st.get(f"sfx_{k}")) for k, _l in SOUNDS) if u]
        return {"on": bool(st.get("fun_on", True)), "reactions": reaction_list(st), "items": items, "sfx": sfx,
                "cam": bool(st.get("cam_throws", True) and self.obs.cam_rect), "people": people,
                "cd": {k: float(st.get("cd_" + k, 0)) for k in ("react", "poke", "throw", "sign")}}

    def _remote_fun(self, uid, body):
        st = self.venues.settings()
        if not st.get("fun_on", True):
            return 403, {"error": "Fun stuff is turned off right now."}
        here = {m["id"]: m for m in self.last_snap.get("members", [])}
        if uid not in here:
            return 403, {"error": "Join the voice call first."}
        kind = body.get("type")
        group = {"react": "react", "poke": "poke", "high5": "poke", "hug": "poke", "kiss": "poke",
                 "throw": "throw", "sign": "sign"}.get(kind)
        if not group:
            return 400, {"error": "Unknown."}
        now = time.time()
        cd = float(st.get("cd_" + group, 0) or 0)
        wait = cd - (now - self._fun_last.get((uid, group), 0))
        if wait > 0.05:
            return 429, {"error": f"Wait {int(wait + 0.99)} s.", "wait": wait}
        to = str(body.get("to") or "")
        me = self._name(uid)
        stage = self._fun_stage()
        if kind == "sign":
            text = " ".join(str(body.get("text") or "").split())[:40]
            if not text:
                return 400, {"error": "Write something first."}
            low = text.lower()
            blocked = [w.strip().lower() for w in str(st.get("sign_block") or "").split(",") if w.strip()]
            if re.search(r"https?://|www\.|\.(com|net|org|gg|io|ly)\b|discord\.gg", low) or any(w in low for w in blocked):
                return 400, {"error": "That sign isn't allowed."}
            self._fx({"kind": "sign", "from": uid, "text": text, "ms": int(float(st.get("sign_seconds", 10)) * 1000)})
            if st.get("fun_log", True):
                self.event("sign", f"{me} held up a sign: “{text}”", uid)
        elif kind == "react":
            emoji = body.get("emoji")
            if emoji not in reaction_list(st):
                return 400, {"error": "Unknown reaction."}
            self._fx({"kind": "react", "from": uid, "emoji": emoji})
            if emoji == "👏":
                self._clap(uid, now, here, st)
        elif kind in ("poke", "high5", "hug", "kiss"):
            if to not in stage or to == uid:
                return 400, {"error": "Pick someone on stage."}
            res = self._touch(uid, to, kind, now, st)
            if res is not None:
                return res
        else:
            name, v = self._active_venue()
            item = body.get("item")
            if not v or item not in v["throwables"]:
                return 400, {"error": "That can't be thrown here."}
            if to == "cam":
                if not st.get("cam_throws", True):
                    return 403, {"error": "Throwing at the cam is off."}
                if not self.obs.cam_rect:
                    return 400, {"error": "The cam isn't on screen right now."}
            elif to not in stage or to == uid:
                return 400, {"error": "Pick someone on stage."}
            self.throw_fx(uid, to, item)
            if st.get("fun_log", True):
                label = ITEMS[item]["label"].lower()
                target = "the cam" if to == "cam" else self._name(to)
                self.event("throw", f"{me} threw a{'n' if label[0] in 'aeiou' else ''} {label} at {target}", uid)
        self._fun_last[(uid, group)] = now
        return 200, {"ok": True, "wait": cd}

    def throw_fx(self, uid, to, item):
        """A throw. At the cam: include where the cam is and where the thrower stands, for Call Splats."""
        d = {"kind": "throw", "from": uid, "to": to, "item": item}
        if to == "cam":
            if not self.obs.cam_rect:
                return False
            d["cam"] = list(self.obs.cam_rect)
            name, v = self._active_venue()
            if v:
                seat = next((s for s in self.venues.seat(name, self._stage_order()) if s["id"] == uid), None)
                if seat:
                    d["start"] = [seat["x"], seat["y"], seat.get("s", 1) * v.get("size", 240)]
        self._fx(d)
        return True

    def _clap(self, uid, now, here, st):
        if not st.get("ovation", True):
            return
        window = float(st.get("ovation_window", 4) or 4)
        self._claps[uid] = now
        clappers = [k for k, t in self._claps.items() if now - t <= window and k in here]
        present = sum(1 for k in here if not self.users.is_blocked(k))
        need = max(int(st.get("ovation_people", 3) or 1), math.ceil(present * float(st.get("ovation_share", 0.5))))
        if len(clappers) >= need and now - self._last_ovation > 15:
            self._last_ovation = now
            self._claps.clear()
            self._fx({"kind": "ovation"})
            self.event("ovation", "Standing ovation! 👏", None)


"""Venues + Puppets tabs (v0.5.0), mixed into the main App window.

Venues: seat arrangements tied to OBS scenes, with optional backdrop/foreground pictures.
Puppets: how the popsicle-stick puppets look and move (shared by every venue).
The page OBS loads is /venue; see strip/venue.js.
"""
import os
import secrets
import time
import random
import shutil
import subprocess
import tkinter as tk
import urllib.parse
import webbrowser
from tkinter import filedialog, messagebox, ttk

from callbox.users import Member
from callbox.fun import CONTACT_MS, FLIGHT_MS, ITEMS
from callbox.venues import SETTINGS, media_kind

from callbox.theme import T
from callbox.ui_shell import S, H, Store, Flow, TILE
PCT = (lambda v: f"{v * 100:.0f}%")
X = (lambda v: f"{v:.2f}×")
MS = (lambda v: f"{v:g} ms")
PXF = (lambda v: f"{v:g} px")
DEG = (lambda v: f"{v:g}°")
SEC = (lambda v: f"{v:g} s")
MIN = (lambda v: f"{v:g} min")
PANEL, FIELD, FG, DIM, ACCENT, HOVER = T["panel"], T["field"], T["fg"], T["dim"], T["accent"], T["hover"]
FONT, FONT_B = T["font"], T["font_bold"]
PICTURE_TYPES = [("Pictures or videos", "*.png *.jpg *.jpeg *.webp *.gif *.webm *.mp4 *.mov"),
                 ("All files", "*.*")]
HAMMER_TYPES = [("PNG (transparent)", "*.png"), ("Pictures", "*.png *.webp *.gif"), ("All files", "*.*")]
SOUND_TYPES = [("Sounds", "*.wav *.mp3 *.ogg"), ("All files", "*.*")]
STICK_TYPES = [("PNG (transparent)", "*.png"), ("Pictures", "*.png *.webp *.gif"), ("All files", "*.*")]
SWAP_SECONDS = 30


class VenuesMixin:
    # ---- data for the page ------------------------------------------------------------
    def _venue_payload(self, snap, members, byid, pics):
        """venues, venue_active, venue_cfg and speaking for the /venue page. Call under cfg.lock."""
        active = snap["in_call"] or snap["has_demo"]
        order = self.users.venue_order(members) if active else []
        out = {}
        for name in self.venues.names():
            v = self.venues.get(name)
            pup = []
            for seat in self.venues.seat(name, order):
                m = byid[seat["id"]]
                pup.append(dict(seat, name=self.users.display_name(seat["id"], m["name"]),
                                demo=bool(m.get("demo")), is_self=bool(m.get("is_self")),
                                muted=bool(m.get("muted")), deafened=bool(m.get("deafened")), **pics[seat["id"]]))
            out[name] = {"size": v["size"], "puppets": pup, "joystick": bool(v.get("joystick", True)),
                         "throwables": v.get("throwables", []),
                         "bg": self._media_url(f"v/{name}/bg", v["background"]), "bg_kind": media_kind(v["background"]),
                         "fg": self._media_url(f"v/{name}/fg", v["foreground"]), "fg_kind": media_kind(v["foreground"]),
                         "layers": [{"url": self._media_url(f"v/{name}/L{i}", l["path"]),
                                     "kind": media_kind(l["path"]), "depth": l["depth"]}
                                    for i, l in enumerate(v["layers"])]}
        vcfg = self.venues.settings()
        vcfg["stick_image"] = self._media_url("stick", vcfg.get("stick_image"))
        vcfg["hammer_image"] = self._media_url("hammer", vcfg.get("hammer_image"))
        vcfg["items"] = {k: dict(it, pic=self._media_url(f"item/{k}", vcfg.get(f"item_{k}_image")),
                                 splat=self._media_url(f"splat/{k}", vcfg.get(f"item_{k}_splat")))
                         for k, it in ITEMS.items()}
        vcfg["flight_ms"], vcfg["contact_ms"] = FLIGHT_MS, CONTACT_MS
        vcfg["canvas"] = list(getattr(getattr(self, "obs", None), "canvas", (1920, 1080)))
        return {"venues": out, "venue_active": self.venues.for_scene(self.program_scene),
                "venue_cfg": vcfg, "speaking": self._speaking_list()}

    # ---- designer API (v0.6.0), called from the web server's thread --------------------------------
    def _designer_venue(self, name):
        v = self.venues.get(name)
        if not v:
            return None
        return {"name": name, "rows": v["rows"], "seats": v["seats"], "seats_all": v["seats_all"],
                "fill": v["fill"], "seating": v["seating"], "spill": v["spill"], "size": v["size"],
                "prompt": v.get("prompt", ""), "joystick": bool(v.get("joystick", True)),
                "assign": v["assign"],
                "bg": self._media_url(f"v/{name}/bg", v["background"]), "bg_kind": media_kind(v["background"]),
                "fg": self._media_url(f"v/{name}/fg", v["foreground"]), "fg_kind": media_kind(v["foreground"]),
                "layers": [{"url": self._media_url(f"v/{name}/L{i}", l["path"]), "kind": media_kind(l["path"]),
                            "depth": l["depth"], "name": os.path.basename(l["path"])}
                           for i, l in enumerate(v["layers"])]}

    def _designer_data(self, name):
        with self.cfg.lock:
            names = self.venues.names()
            if name not in names:
                name = self.venues.for_scene(self.program_scene) or (names[0] if names else None)
            snap = self.last_snap
            people = []
            for m in snap["members"]:
                if self.users.is_blocked(m["id"]):
                    continue
                people.append(dict(id=m["id"], name=self.users.display_name(m["id"], m["name"]),
                                   demo=bool(m.get("demo")), is_self=bool(m.get("is_self")),
                                   role=self.users.role_of(m["id"]), here=True, **self._pic_of(m)))
            here = {p["id"] for p in people}
            v = self._designer_venue(name) if name else None
            # people who own a seat here but aren't in the call (shown as "away")
            for pid in (v or {}).get("assign", {}):
                if pid not in here:
                    rec = self.users.person(pid) or {}
                    people.append({"id": pid, "name": self.users.display_name(pid, rec.get("name", pid)),
                                   "role": self.users.role_of(pid), "here": False, "pic": ""})
            members = [Member(m["id"], m.get("seq", 0), m["name"], bool(m.get("is_self"))) for m in snap["members"]]
            order = self.users.venue_order(members)
            st = self.venues.settings()
        return {"venues": names, "venue": v, "people": people, "order": order,
                "canvas": list(getattr(self.obs, "canvas", (1920, 1080))),
                "stick": self._media_url("stick", st.get("stick_image")) or "assets/stick.png",
                "stick_len": st.get("stick_len", 0.75), "overflow_y": st.get("overflow_y"),
                "overflow_scale": st.get("overflow_scale")}

    # ---- events -----------------------------------------------------------------------------
    # ---- Venues section (Stage tab) --------------------------------------------------------------------
    def _sec_venues(self, s):
        """1.2.0: the venue list on top, the picked venue under it (fits a narrow window)."""
        self.v_now = tk.StringVar()
        self.note(s.body, "", var=self.v_now)
        left = tk.Frame(s.body, bg=PANEL)
        left.pack(fill="x", pady=(6, 0))
        self.v_list = tk.Listbox(left, bg=FIELD, fg=FG, selectbackground=HOVER, highlightthickness=0,
                                 borderwidth=0, activestyle="none", font=(FONT, 10), height=4,
                                 exportselection=False)
        self.v_list.pack(fill="x")
        self.v_list.bind("<<ListboxSelect>>", lambda _e: self._load_venue())
        self.v_newname = tk.StringVar()
        ttk.Entry(left, textvariable=self.v_newname).pack(fill="x", pady=(6, 2))
        lb = self.flow(left)
        for txt, cmd in (("Add", self._add_venue), ("Rename", self._rename_venue), ("Delete", self._delete_venue)):
            ttk.Button(lb, text=txt, command=cmd, style="Small.TButton")
        self.note(left, "Type a name (e.g. Classroom), then Add or Rename.")

        self.v_title = tk.StringVar(value="Add a venue above")
        top = ttk.Frame(s.body, style="Panel.TFrame")
        top.pack(fill="x", pady=(12, 0))
        ttk.Label(top, textvariable=self.v_title, style="Panel.TLabel", font=(FONT_B, 11)).pack(side="left")
        self.v_seatcount = tk.StringVar()
        ttk.Label(top, textvariable=self.v_seatcount, style="Dim.TLabel").pack(side="left", padx=10)
        bt = self.flow(s.body)

        right = ttk.Frame(s.body, style="Panel.TFrame")
        right.pack(fill="x", pady=(6, 0))
        right.columnconfigure(1, weight=1)

        def hint(row, text):
            self.wrap(ttk.Label(right, text=text, style="Dim.TLabel", justify="left"), 110
                      ).grid(row=row, column=1, sticky="w")

        ttk.Button(bt, text="Open designer…", style="Accent.TButton", command=self._edit_seats)
        ttk.Button(bt, text="Preview", style="Small.TButton", command=self._preview_venue)
        ttk.Label(right, text="OBS scenes", style="Panel.TLabel").grid(row=1, column=0, sticky="nw", padx=(0, 12))
        self.v_scenes = tk.Listbox(right, bg=FIELD, fg=FG, selectbackground=HOVER, highlightthickness=0,
                                   borderwidth=0, activestyle="none", font=(FONT, 10), height=4,
                                   selectmode="multiple", exportselection=False)
        self.v_scenes.grid(row=1, column=1, sticky="ew")
        self.v_scenes.bind("<<ListboxSelect>>", lambda _e: self._save_scenes())
        hint(2, "Click to pick. A scene belongs to one venue.")

        self.v_files = {}
        for r, (key, label, text) in enumerate((
                ("background", "Backdrop", "Behind everyone. PNG/JPG at canvas size (1920×1080), or a WebM/MP4 loop."),
                ("foreground", "Foreground", "In front of everyone. Transparent PNG at canvas size (1920×1080)."))):
            row = 3 + r * 2
            ttk.Label(right, text=label, style="Panel.TLabel").grid(row=row, column=0, sticky="nw", pady=(10, 0), padx=(0, 12))
            line = Flow(right, bg=PANEL)
            line.grid(row=row, column=1, sticky="ew", pady=(10, 0))
            var = tk.StringVar(value="none")
            ttk.Label(line, textvariable=var, style="Panel.TLabel")
            ttk.Button(line, text="Browse…", style="Small.TButton", command=lambda k=key: self._pick_venue_file(k))
            ttk.Button(line, text="Clear", style="Small.TButton", command=lambda k=key: self._set_venue(**{k: ""}))
            hint(row + 1, text)
            self.v_files[key] = var

        ttk.Label(right, text="Row layers", style="Panel.TLabel").grid(row=7, column=0, sticky="nw", pady=(10, 0), padx=(0, 12))
        lf = ttk.Frame(right, style="Panel.TFrame")
        lf.grid(row=7, column=1, sticky="ew", pady=(10, 0))
        self.v_layers = tk.Listbox(lf, bg=FIELD, fg=FG, selectbackground=HOVER, highlightthickness=0,
                                   borderwidth=0, activestyle="none", font=(FONT, 10), height=3,
                                   exportselection=False)
        self.v_layers.pack(fill="x")
        lb2 = Flow(lf, bg=PANEL)
        lb2.pack(fill="x", pady=(3, 0))
        ttk.Button(lb2, text="Add…", style="Small.TButton", command=self._add_layer)
        ttk.Button(lb2, text="Remove", style="Small.TButton", command=self._remove_layer)
        hint(8, "Transparent PNGs at canvas size, between rows (like a front row of chairs). In the designer, "
                "set a row's Draw to \"Behind <picture>\" to tuck it behind. Listed back to front.")
        ttk.Label(right, text="Puppet size", style="Panel.TLabel").grid(row=9, column=0, sticky="w", pady=(10, 0), padx=(0, 12))
        self.v_size = tk.StringVar()
        e = ttk.Entry(right, textvariable=self.v_size, width=8)
        e.grid(row=9, column=1, sticky="w", pady=(10, 0))
        e.bind("<Return>", lambda _e: self._save_venue_size())
        e.bind("<FocusOut>", lambda _e: self._save_venue_size())
        hint(10, "px for a 1× seat at 1080p. Seat sizes and framing multiply this.")
        self.v_spill = tk.BooleanVar(value=True)   # set in the designer now; kept for older code paths
        self.v_sel = None
        for t, w in (("Venues: add, rename, delete", "classroom theater"), ("Open designer", "seats dock"),
                     ("Venue OBS scenes", "scene"), ("Backdrop / foreground", "background picture video"),
                     ("Row layers", "chairs layer"), ("Venue puppet size", "px")):
            self.index_item("stage", "Venues", t, "", w)
        self._reload_venues()

    def _tile_stage(self, body):
        """Home tile: which venue is showing, Open designer."""
        line = tk.StringVar()
        self.tile_text(body, var=line)
        fl = self.flow(body, bg=TILE)
        ttk.Button(fl, text="Open designer", style="Small.TButton",
                   command=lambda: self._edit_seats(self.venues.for_scene(self.program_scene)))
        ttk.Button(fl, text="Preview", style="Small.TButton",
                   command=lambda: self._preview_venue(self.venues.for_scene(self.program_scene)))

        def refresh():
            scene = self.program_scene
            v = self.venues.for_scene(scene)
            line.set("OBS not connected yet" if scene is None else
                     (f"Showing {v} (scene \"{scene}\")" if v else f"No venue on \"{scene}\""))
        refresh()
        return refresh

    def _venues_sources(self, base):
        return [("Call Venue", base + "/venue"), ("Venue designer (OBS dock)", base + "/designer")]

    def _venues_obs_add(self, base):
        return [{"name": "Call Venue", "url": base + "/venue", "place": "full", "on": False,
                 "why": "The puppets. Only for a scene you turn into a venue (Stage tab), so skip it for now if you're "
                        "not sure."}]

    def _reload_venues(self):
        names = self.venues.names()
        self.v_list.delete(0, "end")
        for n in names:
            self.v_list.insert("end", n)
        if self.v_sel not in names:
            self.v_sel = names[0] if names else None
        if self.v_sel:
            i = names.index(self.v_sel)
            self.v_list.selection_clear(0, "end")
            self.v_list.selection_set(i)
        self._load_venue(from_list=False)
        self._show_scene_line()
        if hasattr(self, "_fill_throw_grid"):
            self._fill_throw_grid()

    def _show_scene_line(self):
        scene = self.program_scene
        v = self.venues.for_scene(scene)
        if scene is None:
            self.v_now.set("OBS not connected yet")
        else:
            self.v_now.set(f"Now on \"{scene}\": " + (f"venue {v}" if v else "no venue (puppets hidden)"))

    def _load_venue(self, from_list=True):
        if from_list:
            sel = self.v_list.curselection()
            if sel:
                self.v_sel = self.v_list.get(sel[0])
        name = self.v_sel
        v = self.venues.get(name) if name else {}
        self.v_title.set(name or "Add a venue above")
        known = list(getattr(getattr(self, "obs", None), "scenes", []) or [])
        mine = list(v.get("scenes") or [])
        allsc = known + [s for s in mine if s not in known]
        self.v_scenes.delete(0, "end")
        for sc in allsc:
            owner = self.venues.for_scene(sc)
            tag = "" if owner in (None, name) else f"   (in {owner})"
            self.v_scenes.insert("end", sc + tag)
            if sc in mine:
                self.v_scenes.selection_set("end")
        self._v_scene_names = allsc
        for key, var in self.v_files.items():
            p = v.get(key) or ""
            var.set(os.path.basename(p) + ("" if not p or os.path.isfile(p) else "  (missing)") if p else "none")
        self.v_size.set(str(v.get("size", 240)) if name else "")
        self._show_layers(v)
        self.v_spill.set(bool(v.get("spill", True)) if name else True)
        n = len(v.get("seats_all") or [])
        self.v_seatcount.set(f"{n} seat{'s' * (n != 1)}" if name else "")

    def _add_layer(self):
        if not self.v_sel:
            return
        p = filedialog.askopenfilename(parent=self.root, title=f"Row layer for {self.v_sel}",
                                       filetypes=PICTURE_TYPES)
        if p:
            layers = self.venues.get(self.v_sel)["layers"] + [{"path": os.path.normpath(p), "depth": 0.8}]
            self._set_venue(layers=layers)

    def _remove_layer(self):
        sel = self.v_layers.curselection()
        if not self.v_sel or not sel:
            return
        i = sel[0]
        v = self.venues.get(self.v_sel)
        layers = v["layers"]
        layers.pop(i)

        def shift(items):
            out = []
            for it in items:
                b = it.get("behind")
                it = dict(it, behind=None if b == i else (b - 1 if b is not None and b > i else b))
                out.append(it)
            return out
        self._set_venue(layers=layers, rows=shift(v["rows"]), seats=shift(v["seats"]))

    def _show_layers(self, v):
        self.v_layers.delete(0, "end")
        for i, l in enumerate(v.get("layers") or []):
            miss = "" if os.path.isfile(l["path"]) else "  (missing)"
            self.v_layers.insert("end", f"{i + 1}. {os.path.basename(l['path'])}{miss}")

    def _set_venue(self, **vals):
        if not self.v_sel:
            return
        with self.cfg.lock:
            self.venues.update(self.v_sel, **vals)
        self._publish()
        self._load_venue(from_list=False)

    def _save_scenes(self):
        if not self.v_sel:
            return
        picked = [self._v_scene_names[i] for i in self.v_scenes.curselection()]
        self._set_venue(scenes=picked)
        self._show_scene_line()

    def _save_venue_size(self):
        try:
            size = int(float(self.v_size.get()))
        except ValueError:
            return
        if self.v_sel and size != self.venues.get(self.v_sel).get("size"):
            self._set_venue(size=size)

    def _pick_venue_file(self, key):
        if not self.v_sel:
            return
        p = filedialog.askopenfilename(parent=self.root, title=f"{key.title()} for {self.v_sel}",
                                       filetypes=PICTURE_TYPES)
        if p:
            self._set_venue(**{key: os.path.normpath(p)})

    def _add_venue(self):
        name = self.v_newname.get().strip()
        try:
            with self.cfg.lock:
                self.venues.add(name)
        except ValueError:
            self.status_var.set("Type a new venue name first (names must be different)")
            return
        self.v_newname.set("")
        self.v_sel = name
        self._reload_venues()
        self._publish()

    def _rename_venue(self):
        new = self.v_newname.get().strip()
        if not self.v_sel:
            return
        try:
            with self.cfg.lock:
                self.venues.rename(self.v_sel, new)
        except ValueError:
            self.status_var.set("Type the new name in the box first")
            return
        self.v_newname.set("")
        self.v_sel = new
        self._reload_venues()
        self._publish()

    def _delete_venue(self):
        if not self.v_sel:
            return
        if not messagebox.askyesno("Delete venue", f"Delete {self.v_sel} and its seats?", parent=self.root):
            return
        with self.cfg.lock:
            self.venues.delete(self.v_sel)
        self.v_sel = None
        self._reload_venues()
        self._publish()

    def _designer_url(self, venue=None):
        url = f"http://127.0.0.1:{self.cfg.get('strip', 'port')}/designer"
        return url + ("?venue=" + urllib.parse.quote(venue) if venue else "")

    def _edit_seats(self, venue=None):
        """Open the web designer in its own app-style window (Edge or Chrome, no tabs/address bar)."""
        url = self._designer_url(venue or self.v_sel)
        candidates = [shutil.which("msedge"), shutil.which("chrome"),
                      r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
                      r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
                      r"C:\Program Files\Google\Chrome\Application\chrome.exe",
                      r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe"]
        for exe in candidates:
            if exe and os.path.isfile(exe):
                try:
                    subprocess.Popen([exe, f"--app={url}", "--window-size=1320,880"])
                    return
                except OSError:
                    pass
        webbrowser.open(url)

    def _venue_seats_changed(self, name):
        if name == self.v_sel:
            self._show_layers(self.venues.get(name))
            n = len(self.venues.get(name).get("seats_all") or [])
            self.v_seatcount.set(f"{n} seat{'s' * (n != 1)}")

    def _preview_venue(self, venue=None):
        venue = venue or self.v_sel
        if venue:
            webbrowser.open(f"http://127.0.0.1:{self.cfg.get('strip', 'port')}/venue?venue="
                            + urllib.parse.quote(venue))

    # ---- Puppets section (Stage tab) -------------------------------------------------------------------
    PUPPET_FIELDS = (
        H("Talking"),
        S("hop_mode", "Hop when talking", "choice", "bounce = keeps hopping, once = one hop each time they start",
          choices=["bounce", "once", "off"]),
        S("hop_height", "Hop height", "float", "Share of their size", rng=(0, 0.5), step=0.01, fmt=PCT),
        S("turn_mode", "Turn toward", "choice", "Who heads turn toward",
          tip="seated = only people talking in numbered seats (not the spill lane). all = anyone talking",
          choices=["seated", "all", "off"]),
        S("turn_deg", "Most they turn", "float", rng=(0, 90), step=1, fmt=DEG),
        S("hop_ms", "Hop time", "int", rng=(100, 1200), step=10, fmt=MS, adv=True),
        S("turn_min_ms", "Talk this long first", "int", "Coughs and quick \"yeah\"s don't turn heads",
          rng=(0, 3000), step=50, fmt=MS, adv=True),
        S("turn_near", "Only nearby talkers", "float", "0 = off. 0.3 = talkers within 30% of the screen width",
          rng=(0, 1), step=0.05, fmt=PCT, adv=True),
        S("turn_linger_ms", "Keep facing them after", "int", rng=(0, 6000), step=100, fmt=MS, adv=True),
        H("Floating"),
        S("float_px", "Bob", "float", "How far they drift up and down, like a hand holding the stick",
          rng=(0, 30), step=0.5, fmt=PXF),
        S("afk_minutes", "AFK droop after", "float", "Quiet this long and they slump with a Zzz. 0 = never",
          rng=(0, 60), step=1, fmt=MIN, words="away sleep zzz"),
        S("sway_deg", "Tilt", "float", rng=(0, 15), step=0.5, fmt=DEG),
        S("float_s", "Seconds per bob", "float", rng=(0.5, 10), step=0.1, fmt=SEC, adv=True),
        H("Moving"),
        S("enter_from", "Join / leave from", "choice", choices=["below", "right", "left"]),
        S("move_ms", "Seat change time", "int", rng=(100, 3000), step=50, fmt=MS, adv=True),
        S("carry_lift", "Carry arc", "float", "How high they lift while moving seats (share of size)",
          rng=(0, 1), step=0.05, fmt=PCT, adv=True),
        H("Look"),
        S("outline_px", "Paper edge", "float", "Baked into each picture once, so it costs no frame rate. 0 = none",
          rng=(0, 20), step=0.5, fmt=PXF, words="outline border"),
        S("outline_color", "Paper edge color", "color", words="outline border"),
        S("shadow", "Drop shadow", "bool"),
        S("stick_len", "Stick length", "float", "Share of their size", rng=(0.2, 1.5), step=0.05, fmt=PCT),
        S("stick_thick", "Stick thickness", "float", "1× = the stick picture's own proportions", rng=(0.3, 3),
          step=0.1, fmt=X),
        S("name_mode", "Names", "choice", choices=["off", "below", "above"]),
        S("name_size", "Name size", "int", rng=(8, 48), fmt=PXF),
        S("show_self", "Show me", "bool", "Your own puppet in venues"),
        S("show_fps", "Show frame counter in OBS", "bool", adv=True, words="fps"),
        H("Joystick"),
        S("joystick_range", "Joystick reach", "float", "How far people can wave their puppet (share of its size)",
          rng=(0, 2), step=0.05, fmt=X),
        S("joystick_strip", "Joystick works in the bottom strip too", "bool"),
        S("joystick_up", "Joystick up/down", "float", "Up/down reach vs side to side (1 = same)",
          rng=(0.5, 3), step=0.1, fmt=X, adv=True),
        H("Join bubbles"),
        S("join_bubbles", "\"X joined / left\" bubbles in venues", "bool"),
        H("Ban hammer"),
        S("ban_hammer", "Smash a puppet with a hammer when they're banned", "bool"),
        S("hammer_size", "Hammer size", "float", rng=(0.3, 3), step=0.1, fmt=X),
        S("overflow_y", "Overflow row height", "float", "Where people past the last seat stand. 0.97 = bottom edge",
          rng=(0.5, 1.0), step=0.01, fmt=PCT, adv=True),
        S("overflow_scale", "Overflow row size", "float", rng=(0.2, 1.5), step=0.05, fmt=X, adv=True),
    )

    def _puppet_store(self):
        return Store("venues", lambda k: self.venues.settings().get(k, SETTINGS.get(k)),
                     lambda k, v, final: self._set_puppet(k, v), lambda k: SETTINGS.get(k))

    def _sec_puppets(self, s):
        self.p_vars = {}
        self.cards(s, self._puppet_store(), self.PUPPET_FIELDS)
        self.p_stick = tk.StringVar()
        self.slot(s.body, "Stick picture", self.p_stick, self._pick_stick, lambda: self._set_puppet("stick_image", ""),
                  line="Optional. Tall transparent PNG (about 64×512). It keeps its own proportions.",
                  tab="stage", section="Puppets", words="popsicle")
        self.p_files = {}
        var = tk.StringVar()
        self.p_files["hammer_image"] = (var, "🔨 emoji (default)")
        self.slot(s.body, "Hammer picture", var,
                  lambda: self._pick_file("hammer_image", "Hammer picture", HAMMER_TYPES),
                  lambda: self._set_puppet("hammer_image", ""),
                  line="Optional. Transparent PNG of an upright hammer, about 512×512: head at the top, handle end at "
                       "the bottom middle. It swings from the handle end.", tab="stage", section="Puppets", words="ban")
        fl = self.flow(s.body)
        ttk.Button(fl, text="Test the hammer on someone", command=self._test_hammer)
        self._show_stick()

    def _show_stick(self):
        st = self.venues.settings()
        p = st.get("stick_image") or ""
        self.p_stick.set(os.path.basename(p) if p else "popsicle stick (default)")
        for key, (var, default) in getattr(self, "p_files", {}).items():
            v = st.get(key) or ""
            var.set(os.path.basename(v) if v else default)

    def _pick_file(self, key, title, types):
        p = filedialog.askopenfilename(parent=self.root, title=title, filetypes=types)
        if p:
            self._set_puppet(key, os.path.normpath(p))

    def _test_hammer(self):
        """Swing the hammer at someone in the current venue without banning them."""
        name, _v = self._active_venue()
        others = [m for m in self.last_snap.get("members", []) if not m.get("is_self")]
        if not name or not others:
            self.log("Hammer test: switch to a venue scene with someone (or a test person) in it.")
            return
        pick = next((m for m in others if m.get("demo")), others[0])
        self._hammer(pick["id"])

    def _set_puppet(self, key, val):
        with self.cfg.lock:
            self.venues.set_setting(key, val)
        if key == "cam_source":
            self.obs.cam_name = val
        self._publish()
        if key in ("stick_image", "hammer_image"):
            self._show_stick()

    def _commit_puppet(self, key, var, kind):
        raw = var.get().strip()
        try:
            val = kind(raw)
        except ValueError:
            var.set(str(self.venues.settings().get(key)))
            return
        if val != self.venues.settings().get(key):
            self._set_puppet(key, val)

    def _pick_stick(self):
        p = filedialog.askopenfilename(parent=self.root, title="Stick picture", filetypes=STICK_TYPES)
        if p:
            self._set_puppet("stick_image", os.path.normpath(p))

    # ---- plugin hooks ------------------------------------------------------------------------------------
    def _venues_init(self):
        self.swaps = {}                  # swap requests: id -> {from, to, seat_id, venue, until}
        self._last_venue = None

    def _venues_publish(self, snap, members, byid, pics):
        return self._venue_payload(snap, members, byid, pics)

    def _venues_media(self, key):
        """Venue pictures, the stick and the hammer (only files picked in the app)."""
        st = self.venues.settings()
        if key == "stick":
            return st.get("stick_image") or None
        if key == "hammer":
            return st.get("hammer_image") or None
        if key.startswith("v/"):
            name, _, which = key[2:].rpartition("/")
            v = self.venues.get(name)
            if not v:
                return None
            if which.startswith("L") and which[1:].isdigit():
                layers = v.get("layers") or []
                i = int(which[1:])
                return layers[i]["path"] if i < len(layers) and layers[i]["path"] else None
            return v.get({"bg": "background", "fg": "foreground"}.get(which, ""), "") or None
        return None

    def _venues_local_api(self, method, path, query, body):
        """The venue designer's calls (this PC only)."""
        if method == "GET" and path == "/designer":
            return 200, self._designer_data(query.get("venue"))
        if method == "POST" and path == "/venue":
            name = body.get("venue")
            with self.cfg.lock:
                v = self.venues.get(name)
                if not v:
                    return 404, {"error": "no such venue"}
                vals = {}
                for k in ("rows", "seats", "fill", "seating", "spill", "size", "prompt", "joystick"):
                    if k in body:
                        vals[k] = body[k]
                if "layers" in body:
                    # the designer only moves lines; pictures are picked in the app
                    depths = [l.get("depth") for l in body["layers"]]
                    vals["layers"] = [dict(l, depth=d if d is not None else l["depth"])
                                      for l, d in zip(v["layers"], depths + [None] * len(v["layers"]))]
                self.venues.update(name, **vals)
            self._publish()
            self.ui_q.put(("venues", None, None))
            return 200, {"ok": True, "venue": self._designer_venue(name)}
        if method == "POST" and path == "/assign":
            name, pid, sid = body.get("venue"), str(body.get("pid") or ""), body.get("seat_id") or None
            with self.cfg.lock:
                if not self.venues.get(name) or not pid:
                    return 404, {"error": "no such venue or person"}
                self.venues.assign(name, pid, sid)
            self._publish()
            return 200, {"ok": True, "assign": self.venues.get(name)["assign"]}
        return None


    def _venues_scene(self, scene):
        with self.cfg.lock:
            v = self.venues.for_scene(scene)
        if v:
            self.log(f"Venue: {v}")
        if v and v != self._last_venue and self._last_venue is not None:
            self.event("venue", f"Now at the {v}")
            self._venue_prompt(v)
        self._last_venue = v or ""
        self.ui_q.put(("scene", None, None))

    def _venues_pump(self, kind, a, b):
        if kind == "venues":
            self._reload_venues()
        elif kind == "scene":
            self._show_scene_line()
            self._load_venue(from_list=False)

    def _venues_call_menu(self, m, uid):
        """Seat… submenus for every picked-seats venue (the current one first)."""
        names = [n for n in self.venues.names() if self.venues.get(n).get("seating") == "picked"]
        cur = self.venues.for_scene(self.program_scene)
        names.sort(key=lambda n: n != cur)
        for name in names:
            v = self.venues.get(name)
            sm = tk.Menu(m, tearoff=0, bg=PANEL, fg=FG, activebackground=HOVER, activeforeground=FG)
            mine = v["assign"].get(uid)
            owners = {sid: pid for pid, sid in v["assign"].items()}
            for x in v["seats_all"]:
                who = owners.get(x["id"])
                label = f"Seat {x['num']}"
                if who == uid:
                    label += "  ✓"
                elif who:
                    label += f"  ({self.users.display_name(who, self._discord_name(who) or (self.users.person(who) or {}).get('name', '?'))})"
                sm.add_command(label=label, command=lambda sid=x["id"], name=name: self._seat(name, uid, sid))
            if mine:
                sm.add_separator()
                sm.add_command(label="No seat", command=lambda name=name: self._seat(name, uid, None))
            m.add_cascade(label=f"Seat in {name}" if len(names) > 1 or name != cur else "Seat…", menu=sm)

    def _seat(self, venue, uid, seat_id):
        with self.cfg.lock:
            self.venues.assign(venue, uid, seat_id)
        self._publish()

    def _venues_ban_wait(self, pid):
        return self._hammer_wait(pid)

    def _venues_ban_swing(self, pid):
        from callbox.fun import HAMMER_MS
        self._hammer(pid)
        self._sfx(("hammer", HAMMER_MS))

    def _venues_remote_api(self, uid, what, body, query):
        if what == "seat":
            return self._remote_seat(uid, body.get("seat_id"))
        if what == "swap":
            return self._remote_swap(uid, body.get("seat_id"))
        if what == "swap_answer":
            return self._remote_swap_answer(uid, str(body.get("id") or ""), bool(body.get("yes")))
        return None

    def _venues_remote_me(self, uid, here, out):
        name, v = self._active_venue()
        venue = None
        if v:
            owners = {sid: pid for pid, sid in v["assign"].items()}
            seats = []
            for x in v["seats_all"]:
                o = owners.get(x["id"])
                seats.append({"id": x["id"], "num": x["num"], "x": x["x"], "y": x["y"], "s": x["s"],
                              "owner": o or "", "owner_name": self._name(o) if o else "",
                              "owner_here": bool(o and o in here),
                              "owner_pic": self._pic_of(here[o])["pic"] if o and o in here else ""})
            venue = {"name": name, "seating": v["seating"], "seats": seats, "mine": v["assign"].get(uid, ""),
                     "bg": self._media_url(f"v/{name}/bg", v["background"]) if v.get("background") else "",
                     "joystick": bool(v.get("joystick", True))}
        now = time.time()
        out["venue"] = venue
        out["swaps_in"] = [{"id": k, "from": self._name(s["from"]), "num": s["num"]}
                           for k, s in self.swaps.items() if s["to"] == uid and s["until"] > now]
        out["swaps_out"] = [{"id": k, "to": self._name(s["to"]), "num": s["num"]}
                            for k, s in self.swaps.items() if s["from"] == uid and s["until"] > now]
        if "people" in out:
            for p in out["people"]:
                p["seat"] = (v or {}).get("assign", {}).get(p["id"], "") if v else ""
            out["venues"] = [{"name": n, "active": n == name} for n in self.venues.names()
                             if self.venues.get(n).get("scenes")]

    def _venues_sm_action(self, uid, actor, action, pid, body):
        who = self._name(uid)
        if action == "venue":
            target = body.get("venue")
            v = self.venues.get(target) if target else None
            if not v or not v.get("scenes"):
                return 404, {"error": "That venue has no OBS scene."}
            self.obs.set_scene(v["scenes"][0])
            self.event("venue", f"{who} switched to {target}", uid)
            return 200, {"ok": True}
        if action == "seat":
            if not pid:
                return 400, {"error": "Who?"}
            name, v = self._active_venue()
            if not v:
                return 409, {"error": "No venue on right now."}
            seat_id = body.get("seat_id") or None
            with self.cfg.lock:
                self.venues.assign(name, pid, seat_id)
                num = next((x["num"] for x in self.venues.get(name)["seats_all"] if x["id"] == seat_id), None)
            self._publish()
            self.event("seat", f"{who} moved {self._name(pid)} to seat {num}" if num else f"{who} unseated {self._name(pid)}", pid)
            return 200, {"ok": True}
        return None

    # ---- shared venue helpers (Fun uses these too) -------------------------------------------------
    def _hammer(self, pid):
        """Tell the venue page to swing the ban hammer at this person's puppet."""
        self._hammer_n = getattr(self, "_hammer_n", 0) + 1
        self.server.publish_part("hammer", {"n": self._hammer_n, "id": pid, "t": time.time()})

    def _hammer_wait(self, pid):
        """Seconds to keep a banned puppet on stage so the hammer lands before it leaves."""
        if not self.venues.settings().get("ban_hammer", True):
            return 0
        name, _v = self._active_venue()
        return 1.4 if name and any(m["id"] == pid for m in self.last_snap.get("members", [])) else 0

    def _stage_order(self):
        return self.users.venue_order(self._members())

    def _on_stage(self):
        """Who's showing in the venue OBS is on right now (seated, or in the spill lane)."""
        name, v = self._active_venue()
        if not v:
            return set()
        members = self._members()
        shown = {s["id"] for s in self.venues.seat(name, self.users.venue_order(members))}
        if not self.venues.settings().get("show_self", True):
            shown -= {m.id for m in members if m.is_self}
        return shown

    def _active_venue(self):
        name = self.venues.for_scene(self.program_scene)
        return name, (self.venues.get(name) if name else None)

    def _remote_seat(self, uid, seat_id):
        actor = self._actor(uid)
        if actor == "everyone":
            return 403, {"error": "Only friends can pick seats."}
        name, v = self._active_venue()
        if not v or v["seating"] != "picked":
            return 409, {"error": "Seats can't be picked in this venue."}
        here = {m["id"] for m in self.last_snap.get("members", [])}
        if not seat_id:
            with self.cfg.lock:
                self.venues.assign(name, uid, None)
            self._publish()
            return 200, {"ok": True}
        with self.cfg.lock:
            ok, why = self.venues.can_take(name, seat_id, uid, actor if actor != "admin" else "admin", here,
                                           self.users.friend_ids(), self.left_at, time.time())
            if not ok:
                owner = self.venues.owner_of(name, seat_id)
                return 409, {"error": why, "owner": self._name(owner) if owner else "", "can_swap": why == "taken"}
            self.venues.assign(name, uid, seat_id)
            num = next((x["num"] for x in self.venues.get(name)["seats_all"] if x["id"] == seat_id), "?")
        self._publish()
        self.event("seat", f"{self._name(uid)} sat in seat {num}", uid)
        return 200, {"ok": True}

    def _remote_swap(self, uid, seat_id):
        if self._actor(uid) == "everyone":
            return 403, {"error": "Only friends can pick seats."}
        name, v = self._active_venue()
        if not v or v["seating"] != "picked":
            return 409, {"error": "Seats can't be picked in this venue."}
        owner = self.venues.owner_of(name, seat_id)
        here = {m["id"] for m in self.last_snap.get("members", [])}
        if not owner or owner not in here or owner == uid:
            return self._remote_seat(uid, seat_id)
        now = time.time()
        self.swaps = {k: s for k, s in self.swaps.items() if s["until"] > now and s["from"] != uid}
        num = next((x["num"] for x in v["seats_all"] if x["id"] == seat_id), "?")
        sid = secrets.token_hex(4)
        self.swaps[sid] = {"from": uid, "to": owner, "seat_id": seat_id, "venue": name, "num": num,
                           "until": now + SWAP_SECONDS}
        self.event("swap", f"{self._name(uid)} asked {self._name(owner)} to swap seats", uid)
        return 200, {"ok": True, "asked": self._name(owner), "seconds": SWAP_SECONDS}

    def _remote_swap_answer(self, uid, sid, yes):
        s = self.swaps.pop(sid, None)
        if not s or s["to"] != uid or s["until"] < time.time():
            return 404, {"error": "That request ran out."}
        if not yes:
            self.event("swap", f"{self._name(uid)} kept their seat", uid)
            return 200, {"ok": True}
        with self.cfg.lock:
            v = self.venues.get(s["venue"])
            if self.venues.owner_of(s["venue"], s["seat_id"]) != uid:
                return 409, {"error": "Seats changed in the meantime."}
            theirs = v["assign"].get(s["from"])
            self.venues.assign(s["venue"], s["from"], s["seat_id"])
            if theirs:
                self.venues.assign(s["venue"], uid, theirs)
        self._publish()
        self.event("swap", f"{self._name(s['from'])} and {self._name(uid)} swapped seats", s["from"])
        return 200, {"ok": True}

    def _venue_prompt(self, venue_name):
        v = self.venues.get(venue_name)
        if not v or v.get("seating") != "picked":
            return
        text = v.get("prompt") or "Scan here to pick your seat in the remote"
        self.hook_first("show_prompt", text)

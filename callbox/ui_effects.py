"""Effects tab: which edge effects people can pick on the remote, what unlocks them, and gifts."""
import tkinter as tk
from tkinter import ttk

from . import effects as fxm
from .theme import T

FIELD, FG, DIM = T["field"], T["fg"], T["dim"]
FONT, FS = T["font"], T["font_size"]
GROUPS = (("Motion", fxm.MOTIONS[1:]), ("Edge shape", fxm.SHAPES[1:]), ("Color", fxm.COLORS[1:]),
          ("Extras", fxm.FLAIRS))


class EffectsUI:
    def _sec_effects(self, s):
        """Look → Edge effects: which effects people can pick on the remote and what unlocks each."""
        f = s.body
        self.note(f, "People pick these for their edge on the remote. Off = nobody can use it. Locks: hours in "
                     "VC with you and/or days on the remote before it unlocks (0 = open). You always have everything.")
        grid = ttk.Frame(f, style="Panel.TFrame")
        grid.pack(anchor="w", pady=(8, 0))
        for c, h in enumerate(("", "On", "Hours", "Days")):
            ttk.Label(grid, text=h, style="Dim.TLabel").grid(row=0, column=c, sticky="w", padx=(0, 10))
        self._fx_vars = {}
        r = 1
        allowed, locks = self._fx_settings()
        for title, opts in GROUPS:
            ttk.Label(grid, text=title, style="Panel.TLabel", font=(T["font_bold"], FS)).grid(
                row=r, column=0, sticky="w", pady=(8, 2))
            r += 1
            for o in opts:
                lk = fxm.lock_of(o, locks)
                on = tk.BooleanVar(value=allowed.get(o, True))
                hrs = tk.StringVar(value=str(lk.get("hours", 0)))
                days = tk.StringVar(value=str(lk.get("days", 0)))
                self._fx_vars[o] = (on, hrs, days)
                ttk.Label(grid, text="  " + fxm.LABELS[o], style="Panel.TLabel").grid(row=r, column=0, sticky="w")
                ttk.Checkbutton(grid, variable=on, command=self._fx_save).grid(row=r, column=1, sticky="w")
                for c, var in ((2, hrs), (3, days)):
                    sp = ttk.Spinbox(grid, from_=0, to=500, width=4, textvariable=var, command=self._fx_save)
                    sp.grid(row=r, column=c, sticky="w", padx=(0, 10))
                    sp.bind("<FocusOut>", lambda e: self._fx_save())
                    sp.bind("<Return>", lambda e: self._fx_save())
                r += 1
                self.index_item("look", "Edge effects", f"Edge effect: {fxm.LABELS[o]}", title, "unlock lock")
        self.note(f, "Gift an effect to one person on their page (People).")

    def _person_gifts(self, s):
        """A person's page → Moderation: Ban from Callbox, then gifts (effects no matter the locks) + unlock stats."""
        self._person_ban_ui(s.body)
        tk.Label(s.body, text="Gifts", bg=T["panel"], fg=T["accent"], font=(T["font_bold"], FS),
                 anchor="w").pack(fill="x", pady=(10, 0))
        self._gift_stats = ttk.Label(s.body, text="", style="Dim.TLabel")
        self._gift_stats.pack(anchor="w")
        fl = self.flow(s.body)
        self._gift_vars = {}
        for o in fxm.ALL_OPTIONS:
            v = tk.BooleanVar()
            self._gift_vars[o] = v
            ttk.Checkbutton(fl, text=fxm.LABELS[o], variable=v, command=self._gift_save)
        self.index_item("person", "Gifts", "Gift edge effects", "Hours in VC, days on the remote", "unlock stats")
        return lambda: (self._gift_show(), self._load_user())

    def _sec_motion(self, s):
        """Look → Motion: an override for everyone (beats everyone's own picks on the remote)."""
        self.note(s.body, "People set their own puppet motion on the remote. Ticked rows here beat their picks. "
                          "One person's override is on their page.")
        self._motion_panel(s.body, lambda: "")()
        self.index_item("look", "Motion", "Motion override for everyone", "float sway hop turn", "puppet")

    def _person_motion(self, s):
        self.note(s.body, "Ticked rows beat their own picks on the remote.")
        self.index_item("person", "Motion", "Motion override for one person", "", "float sway hop turn")
        return self._motion_panel(s.body, lambda: self.person_uid)

    # ---- motion overrides --------------------------------------------------------------------------
    def _motion_panel(self, parent, uidfn):
        """Set or clear a motion override for one person (uidfn() -> id) or everyone ("").
        1.2.0: inline instead of a popup. Returns load()."""
        from . import motion as mo
        f = tk.Frame(parent, bg=T["panel"])
        f.pack(fill="x", pady=(4, 0))
        f.columnconfigure(2, weight=1)
        rows = {}
        specs = [("float", "Float (bob/drift)"), ("sway", "Sway"), ("hop", "Talk hop"), ("hop_h", "Hop height"),
                 ("turn", "Turn toward talkers")]
        for r, (k, label) in enumerate(specs):
            use = tk.BooleanVar()
            ttk.Checkbutton(f, variable=use).grid(row=r, column=0, padx=(0, 4), sticky="w")
            ttk.Label(f, text=label, style="Panel.TLabel").grid(row=r, column=1, sticky="w", padx=(0, 8))
            if k in ("float", "sway", "hop_h"):
                v = tk.DoubleVar(value=1.0)
                ttk.Scale(f, from_=0, to=2, variable=v).grid(row=r, column=2, sticky="ew", pady=3)
            elif k == "hop":
                v = tk.StringVar(value="default")
                ttk.Combobox(f, textvariable=v, values=mo.HOPS, state="readonly", width=10).grid(
                    row=r, column=2, sticky="w", pady=3)
            else:
                v = tk.BooleanVar(value=True)
                ttk.Checkbutton(f, variable=v, text="on").grid(row=r, column=2, sticky="w", pady=3)
            rows[k] = (use, v)

        def load():
            uid = uidfn()
            if uid is None:
                return
            cur = ((self.users.person(uid) or {}).get("motion_override") if uid
                   else (self.cfg.data.get("motion") or {}).get("everyone")) or {}
            for k, (use, v) in rows.items():
                use.set(k in cur)
                if k in ("float", "sway", "hop_h"):
                    v.set(float(cur.get(k, 1.0)))
                elif k == "hop":
                    v.set(cur.get("hop", "default"))
                else:
                    v.set(bool(cur.get("turn", True)))

        def save():
            uid = uidfn()
            if uid is None:
                return
            self.set_motion_override(uid, {k: v.get() for k, (use, v) in rows.items() if use.get()})

        def clear():
            uid = uidfn()
            if uid is None:
                return
            self.set_motion_override(uid, {})
            load()
        fl = self.flow(parent)
        ttk.Button(fl, text="Save override", style="Accent.TButton", command=save)
        ttk.Button(fl, text="Clear override", command=clear)
        return load

    def _fx_save(self):
        allowed, locks = {}, {}
        for o, (on, hrs, days) in self._fx_vars.items():
            allowed[o] = bool(on.get())
            try:
                locks[o] = {"hours": max(0.0, float(hrs.get() or 0)), "days": max(0, int(float(days.get() or 0)))}
            except ValueError:
                continue
        with self.cfg.lock:
            sec = self.cfg.data.setdefault("effects", {})
            if sec.get("allowed") == allowed and sec.get("locks") == locks:
                return
            sec["allowed"], sec["locks"] = allowed, locks
            self.cfg.save()
        self._publish()            # pictures rebuild for anyone whose effects changed

    def _gift_show(self):
        uid = self.person_uid
        rec = (self.users.person(uid) or {}) if uid else {}
        gifts = set(rec.get("gifts") or [])
        for o, v in self._gift_vars.items():
            v.set(o in gifts)
        st = rec.get("stats") or {}
        hrs = float(st.get("vc_seconds", 0)) / 3600
        self._gift_stats.configure(text=f"{hrs:.1f} h in VC with you · {len(st.get('remote_days') or [])} days on the remote")

    def _gift_save(self):
        uid = self.person_uid
        if not uid:
            return
        gifts = [o for o, v in self._gift_vars.items() if v.get()]
        with self.cfg.lock:
            before = set((self.users.person(uid) or {}).get("gifts") or [])
            self.users.update_person(uid, gifts=gifts)
        new = set(gifts) - before
        if new:
            self.event("gift", f"{self._name(uid)} got {', '.join(fxm.LABELS[o] for o in sorted(new))}", uid)
        self._publish()

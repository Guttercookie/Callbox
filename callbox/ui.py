"""The Callbox window. Wires Discord -> roster -> (pages, OBS visibility), and puts the app together
from core plus whichever plugins are on (see plugins.py)."""
import os
import queue
import sys
import time
import threading
import tkinter as tk
import urllib.parse
import webbrowser
from tkinter import ttk

from .config import Config
from .discord_rpc import DiscordWatcher
from .obs_link import OBSLink
from .roster import Roster
from .server import StripServer
from .users import MAIN, Member, UserStore
from .remote_api import RemoteAPI
from .ui_app import AppUI
from .ui_plugins import PluginsUI
from .ui_setup import SetupUI
from .ui_updates import UpdatesUI
from .ui_effects import EffectsUI
from .ui_shell import ShellUI, S, H, Store, Flow, Tip, TILE, on_surface
from . import bridge
from . import plugins as pluginmod
from .venues import VenueStore
from .pictures import PictureStore
from . import tray as traymod
from . import shell
from .theme import T, mix

from .paths import version as _version
APP_VERSION = _version()

ROLE_LABELS = {"": "Everyone", "friend": "Friend", "sm": "Stage Manager"}
BG, PANEL, FIELD, FG, DIM = T["bg"], T["panel"], T["field"], T["fg"], T["dim"]
ACCENT, ACCENT2, HOVER = T["accent"], T["accent2"], T["hover"]
FONT, FONT_B, FONT_M, FS = T["font"], T["font_bold"], T["font_mono"], T["font_size"]
PRIORITIES = ["1", "2", "3", "4", "5"]
NAME_FITS = ["cut", "shrink", "widen", "spill"]
PX = (lambda v: f"{v:g} px")
MS = (lambda v: f"{v:g} ms")
DOT = {"ok": "#4cd47a", "connecting": "#e8c547", "auth": "#e8c547", "warn": "#e8a047",
       "error": "#e2504c", "off": "#5d5868"}


class Core(ShellUI, RemoteAPI, AppUI, PluginsUI, UpdatesUI, SetupUI, EffectsUI, pluginmod.HookMixin):
    """Everything that's always there. make_app() adds the plugins' mixins on top."""

    def __init__(self):
        self.cfg = Config()
        self.roster = Roster()
        self.ui_q = queue.Queue()
        self.last_snap = self.roster.snapshot()
        self.users = UserStore(self.cfg.data.setdefault("users", {}), on_change=self.cfg.save)
        self.venues = VenueStore(self.cfg.data.setdefault("venues", {}), on_change=self.cfg.save)
        self.pictures = PictureStore(self.venues.settings, self.log, self._pics_ready, fx_of=self._fx_of)
        self._migrate_v060()
        self._pics_timer = None
        self.hooks("init")
        self.program_scene = None     # OBS program scene (venues follow it)
        self.left_at = {}             # discord id -> when they last left the call
        self.speaking_raw = set()     # who Discord says is talking
        self.setting_vars = {}
        self.hidden_sources = set()
        self.lineup = None
        self.list_ids = []
        self.conn_state, self.conn_code = {}, {}     # what Discord / OBS last said: text, and ok / error / ...
        self._migrate_v030()
        self._updates_init()

        shell.set_app_id()
        self.root = tk.Tk(className="Callbox")
        self.root.title("Callbox")
        self.root.configure(bg=BG)
        # 1.2.0: a narrow window that sits beside Discord (it reflows down to 340 px)
        self.root.geometry(f"480x{max(600, self.root.winfo_screenheight() - 90)}")
        self.root.minsize(340, 420)
        self._restore_window()
        self._style()
        self._build()
        shell.dress_window(self.root, self.log)

        self.server = StripServer(self.cfg.get("strip", "port"), self.log)
        self.server.media = self._media_path
        for p in self.plugins_on:
            self.server.add_web(p.web_dir, p.pages)
        self._remote_init()
        threading.Thread(target=self._stats_loop, daemon=True, name="stats").start()
        self.server.api = self._api
        self.obs = OBSLink(self.cfg, self.log, lambda s, t: self.ui_q.put(("obs", s, t)),
                           on_watch=self._on_watch, on_scene=self._on_scene)
        self.obs.cam_name = self.venues.settings().get("cam_source", "")
        self.discord = DiscordWatcher(self.cfg, self.roster, self.log,
                                      lambda s, t: self.ui_q.put(("discord", s, t)))
        self.roster.subscribe(self._on_roster)
        self.roster.subscribe_speaking(self._on_speaking)

        self.port_busy = False
        try:
            self._start_server()
            bridge.set_core(self.cfg.get("strip", "port"), self.server.key)
        except OSError as e:
            # almost always another copy of Callbox (or the old Call Strip) still running in the tray
            self.port_busy = True
            self.log(f"Pages couldn't start on port {self.cfg.get('strip', 'port')}: {e}")
            self.log("Something else is using that port: another Callbox, or the old Call Strip. Quit it from "
                     "its tray icon (or end pythonw.exe in Task Manager), then open Callbox again.")
        self._publish()
        self.obs.start()
        self.discord.start()
        self.hooks("started")

        # tray: closing the window hides it; Quit lives in the tray menu
        self.tray = traymod.Tray(on_open=lambda: self.ui_q.put(("show", None, None)),
                                 on_quit=lambda: self.ui_q.put(("quit", None, None)),
                                 on_restart=lambda: self.ui_q.put(("restart", None, None)),
                                 log=self.log,
                                 extra=[it for part in self.hooks("tray_items") for it in (part or [])])
        self.tray.start()
        self.start_hidden = "--tray" in sys.argv
        if self.start_hidden:
            self.root.iconify()   # hidden fully once the tray icon exists
        if traymod.startup_enabled():
            traymod.set_startup(True)   # keep the startup entry pointing at this copy
        self.root.protocol("WM_DELETE_WINDOW", self._hide)
        self.root.bind("<Configure>", self._on_window_moved, add="+")
        self.root.after(100, self._pump)
        self._updates_started()
        self._setup_started()

    # ---- window position (1.1.2) ------------------------------------------------------
    # Callbox comes back where you left it (size, spot, maximized), on start and after a restart.
    # Saved in config.json → app.window. A spot that's no longer on any screen is ignored.
    def _restore_window(self):
        w = self.cfg.get("app", "window")
        w = w if isinstance(w, dict) else {}
        geo = w.get("geo") or ""
        import re
        m = re.fullmatch(r"(\d+)x(\d+)([+-]-?\d+)([+-]-?\d+)", geo)
        if not m:
            return
        wd, ht, x, y = int(m[1]), int(m[2]), int(m[3].lstrip("+")), int(m[4].lstrip("+"))   # Tk writes +-8 for left of 0
        if self._on_a_screen(x, y, wd):
            self.root.geometry(f"{wd}x{ht}{m[3]}{m[4]}")
        else:
            self.root.geometry(f"{wd}x{ht}")
        if w.get("zoomed"):
            try:
                self.root.state("zoomed")
            except tk.TclError:
                pass

    def _on_a_screen(self, x, y, wd):
        """Is the title bar (or most of it) on a monitor that's plugged in right now?"""
        pts = [(x + wd // 2, y + 15), (x + 40, y + 15), (x + wd - 40, y + 15)]
        if os.name == "nt":
            try:
                import ctypes
                from ctypes import wintypes
                u32 = ctypes.windll.user32
                u32.MonitorFromPoint.restype = ctypes.c_void_p
                u32.MonitorFromPoint.argtypes = [wintypes.POINT, wintypes.DWORD]
                return any(u32.MonitorFromPoint(wintypes.POINT(px, py), 0) for px, py in pts)  # 0 = DEFAULTTONULL
            except Exception:
                pass
        sw, sh = self.root.winfo_screenwidth(), self.root.winfo_screenheight()
        return any(0 <= px < sw and 0 <= py < sh for px, py in pts)

    def _on_window_moved(self, e=None):
        if e is not None and e.widget is not self.root:
            return
        if getattr(self, "_win_job", None):
            self.root.after_cancel(self._win_job)
        self._win_job = self.root.after(800, self._remember_window)

    def _remember_window(self, save=True):
        self._win_job = None
        try:
            st = self.root.state()
            if st not in ("normal", "zoomed"):
                return
            old = self.cfg.get("app", "window") or {}
            new = dict(old) if isinstance(old, dict) else {}
            new["zoomed"] = st == "zoomed"
            if st == "normal":
                new["geo"] = self.root.geometry()
            if new != old:
                self.cfg.put("app", "window", new, save=save)
        except Exception:
            pass

    # ---- styling --------------------------------------------------------------
    def _style(self):
        """Every ttk widget in the theme's colors (core/theme.py). Raw tk widgets (lists, menus,
        text boxes) get theirs where they're made, plus the option-database defaults below."""
        s = ttk.Style(self.root)
        s.theme_use("clam")
        border = T["border"]
        f, fb = (FONT, FS), (FONT_B, FS)
        s.configure(".", background=BG, foreground=FG, fieldbackground=FIELD, troughcolor=FIELD,
                    bordercolor=border, lightcolor=PANEL, darkcolor=PANEL, focuscolor=ACCENT,
                    selectbackground=HOVER, selectforeground=FG, insertcolor=FG, font=f)
        s.configure("TFrame", background=BG)
        s.configure("Panel.TFrame", background=PANEL)
        s.configure("Head.TFrame", background=BG)
        s.configure("TLabel", background=BG, foreground=FG)
        s.configure("Panel.TLabel", background=PANEL, foreground=FG)
        s.configure("Dim.TLabel", background=PANEL, foreground=DIM, font=(FONT, FS - 1))
        s.configure("Head.TLabel", background=BG, foreground=FG, font=(FONT_B, FS + 6))
        s.configure("Ver.TLabel", background=BG, foreground=DIM, font=(FONT, FS - 1))
        s.configure("Status.TLabel", background=BG, foreground=DIM, font=(FONT, FS - 1))
        s.configure("Pill.TLabel", background=PANEL, foreground=FG, padding=(8, 2), font=(FONT, FS - 1))
        s.configure("TNotebook", background=BG, borderwidth=0, tabmargins=(0, 4, 0, 0))
        s.configure("TNotebook.Tab", background=BG, foreground=DIM, padding=(9, 6), borderwidth=0,
                    bordercolor=BG, lightcolor=BG, darkcolor=BG, font=f, focuscolor=BG)
        s.map("TNotebook.Tab", background=[("selected", PANEL), ("active", mix(BG, PANEL, 0.6))],
              foreground=[("selected", ACCENT), ("active", FG)],
              bordercolor=[("selected", PANEL)], lightcolor=[("selected", PANEL)],
              padding=[("selected", (9, 6))], expand=[("selected", (0, 0, 0, 0))])
        s.configure("TNotebook", bordercolor=BG, lightcolor=BG, darkcolor=BG)
        s.configure("TEntry", foreground=FG, fieldbackground=FIELD, bordercolor=border,
                    lightcolor=FIELD, darkcolor=FIELD, insertcolor=FG, padding=5)
        s.map("TEntry", bordercolor=[("focus", ACCENT)], lightcolor=[("focus", ACCENT)])
        s.configure("TButton", background=FIELD, foreground=FG, padding=(12, 6), borderwidth=1,
                    bordercolor=border, lightcolor=FIELD, darkcolor=FIELD, focuscolor=FIELD)
        s.map("TButton", background=[("pressed", mix(HOVER, BG, 0.3)), ("active", HOVER)],
              bordercolor=[("active", mix(border, ACCENT, 0.35))])
        s.configure("Small.TButton", padding=(8, 3))
        s.configure("Ban.TButton", padding=(8, 3), foreground=T["danger"])
        s.configure("Accent.TButton", background=ACCENT, foreground=T["accent_fg"], bordercolor=ACCENT,
                    lightcolor=ACCENT, darkcolor=ACCENT, font=fb)
        s.map("Accent.TButton", background=[("pressed", mix(ACCENT, BG, 0.2)), ("active", mix(ACCENT, "#ffffff", 0.15))],
              bordercolor=[("active", mix(ACCENT, "#ffffff", 0.15))])
        s.configure("TCombobox", foreground=FG, fieldbackground=FIELD, background=FIELD, arrowcolor=FG,
                    bordercolor=border, lightcolor=FIELD, darkcolor=FIELD, padding=4)
        s.map("TCombobox", fieldbackground=[("readonly", FIELD)], foreground=[("readonly", FG)],
              background=[("active", HOVER)], bordercolor=[("focus", ACCENT)],
              selectbackground=[("readonly", FIELD)], selectforeground=[("readonly", FG)])
        s.configure("TSpinbox", foreground=FG, fieldbackground=FIELD, background=FIELD, arrowcolor=FG,
                    bordercolor=border, lightcolor=FIELD, darkcolor=FIELD)
        for w in ("TCheckbutton", "TRadiobutton"):
            s.configure(w, background=PANEL, foreground=FG, indicatorbackground=FIELD,
                        indicatorforeground=ACCENT, focuscolor=PANEL)
            s.map(w, background=[("active", PANEL)],
                  indicatorbackground=[("selected", ACCENT), ("active", HOVER)],
                  indicatorforeground=[("selected", T["accent_fg"])])
        s.configure("Vertical.TScrollbar", background=FIELD, troughcolor=PANEL, bordercolor=PANEL,
                    lightcolor=FIELD, darkcolor=FIELD, arrowcolor=DIM, gripcount=0)
        s.map("Vertical.TScrollbar", background=[("active", HOVER)])
        s.configure("Horizontal.TScrollbar", background=FIELD, troughcolor=PANEL, bordercolor=PANEL,
                    lightcolor=FIELD, darkcolor=FIELD, arrowcolor=DIM, gripcount=0)
        s.configure("Horizontal.TScale", background=ACCENT, troughcolor=FIELD, bordercolor=border,
                    lightcolor=ACCENT, darkcolor=ACCENT)
        s.configure("Treeview", background=FIELD, fieldbackground=FIELD, foreground=FG, bordercolor=border)
        s.configure("Treeview.Heading", background=PANEL, foreground=DIM, bordercolor=border)
        s.configure("TSeparator", background=border)
        s.configure("TLabelframe", background=PANEL, bordercolor=border)
        s.configure("TLabelframe.Label", background=PANEL, foreground=DIM)
        # raw tk widgets and the combobox dropdown list
        r = self.root
        for k, v in (("*Listbox.background", FIELD), ("*Listbox.foreground", FG),
                     ("*Listbox.selectBackground", HOVER), ("*Listbox.selectForeground", FG),
                     ("*Listbox.font", f), ("*Menu.background", PANEL), ("*Menu.foreground", FG),
                     ("*Menu.activeBackground", HOVER), ("*Menu.activeForeground", FG),
                     ("*Menu.relief", "flat"), ("*Text.background", FIELD), ("*Text.foreground", FG),
                     ("*Text.insertBackground", FG), ("*TCombobox*Listbox.background", FIELD),
                     ("*TCombobox*Listbox.foreground", FG), ("*TCombobox*Listbox.selectBackground", HOVER),
                     ("*TCombobox*Listbox.selectForeground", FG)):
            r.option_add(k, v)
        from .ui_shell import round_styles
        round_styles(self.root, s)            # 1.2.1: rounded buttons, boxes and chips

    def _build(self):
        top = ttk.Frame(self.root, padding=(12, 10, 12, 4), style="Head.TFrame")
        top.pack(fill="x")
        try:
            from PIL import ImageTk
            self._head_icon = ImageTk.PhotoImage(shell.icon_image(30))
            self._head_icon_lbl = tk.Label(top, image=self._head_icon, bg=BG, bd=0)
            self._head_icon_lbl.pack(side="left", padx=(0, 10))
        except Exception:
            pass
        ttk.Label(top, text="Callbox", style="Head.TLabel").pack(side="left")
        ttk.Label(top, text=f"v{APP_VERSION}", style="Ver.TLabel").pack(side="left", padx=(8, 0), pady=(8, 0))
        self.dots = {}
        for key, label in (("discord", "Discord"), ("obs", "OBS")):
            f = tk.Frame(top, bg=PANEL, padx=7, pady=3)
            f.pack(side="right", padx=(6, 0))
            c = tk.Canvas(f, width=10, height=10, bg=PANEL, highlightthickness=0)
            c.create_oval(1, 1, 9, 9, fill=DOT["off"], outline="", tags="d")
            c.pack(side="left", padx=(0, 6))
            tk.Label(f, text=label, bg=PANEL, fg=FG, font=(FONT, FS - 1)).pack(side="left")
            self.dots[key] = c
        # thin accent line under the header (the border gradient, flattened)
        line = tk.Canvas(self.root, height=2, bg=BG, highlightthickness=0)
        line.pack(fill="x", padx=12)
        line.bind("<Configure>", lambda e: self._head_line(line, e.width))

        self.status_var = tk.StringVar(value="Starting…")
        st = ttk.Label(self.root, textvariable=self.status_var, style="Status.TLabel", padding=(12, 5, 12, 6))
        st.pack(fill="x")
        st.bind("<Configure>", lambda e: st.configure(wraplength=max(200, e.width - 24)))

        self._build_update_bar(st)
        self._build_shell()

    def _head_line(self, cv, w):
        cv.delete("all")
        steps = 48
        for i in range(steps):
            cv.create_rectangle(w * i / steps, 0, w * (i + 1) / steps + 1, 2, width=0,
                                fill=mix(ACCENT2, ACCENT, i / (steps - 1)))

    def _panel(self, nb):
        f = ttk.Frame(nb, style="Panel.TFrame", padding=16)
        f.columnconfigure(1, weight=1)
        return f

    def _field(self, parent, row, label, sec, key, show=None, kind=str, hint=None):
        ttk.Label(parent, text=label, style="Panel.TLabel").grid(row=row, column=0, sticky="w", pady=4, padx=(0, 12))
        var = tk.StringVar(value=str(self.cfg.get(sec, key)))
        self.setting_vars[(sec, key)] = var
        e = ttk.Entry(parent, textvariable=var, show=show or "")
        e.grid(row=row, column=1, sticky="ew", pady=4)

        def commit(_=None):
            raw = var.get().strip()
            try:
                val = kind(raw) if raw != "" or kind is str else self.cfg.get(sec, key)
            except ValueError:
                var.set(str(self.cfg.get(sec, key)))
                return
            if val != self.cfg.get(sec, key):
                self.cfg.update(sec, **{key: val})
                self._on_setting(sec, key)
        e.bind("<FocusOut>", commit)
        e.bind("<Return>", commit)
        if hint:
            ttk.Label(parent, text=hint, style="Dim.TLabel").grid(row=row + 1, column=1, sticky="w")
        return var

    def _choice(self, parent, row, label, sec, key, values):
        ttk.Label(parent, text=label, style="Panel.TLabel").grid(row=row, column=0, sticky="w", pady=4, padx=(0, 12))
        var = tk.StringVar(value=self.cfg.get(sec, key))
        self.setting_vars[(sec, key)] = var
        cb = ttk.Combobox(parent, textvariable=var, values=values, state="readonly", width=12)
        cb.grid(row=row, column=1, sticky="w", pady=4)

        def pick(_=None):
            self.cfg.update(sec, **{key: var.get()})
            self._on_setting(sec, key)
        cb.bind("<<ComboboxSelected>>", pick)
        return var

    # ---- tabs ---------------------------------------------------------------------
    # ---- Home (1.2.0: the old Call tab folded into Home) -------------------------------------------------
    def _tile_call(self, body):
        """Home tile: who's in the call, who's talking, Calm mode, spotlight, strip visibility."""
        who = tk.StringVar()
        talk = tk.StringVar()
        self.tile_text(body, var=who)
        self.tile_text(body, var=talk, dim=True)
        calm_line = tk.StringVar()
        self.tile_text(body, var=calm_line, dim=True)
        vis = tk.Frame(body, bg=TILE)
        vis.pack(fill="x", pady=(6, 0))
        tk.Label(vis, text="Strip", bg=TILE, fg=FG, font=(FONT, FS)).pack(side="left")
        mv = tk.StringVar(value=self.cfg.get("strip", "mode"))
        cb = ttk.Combobox(vis, textvariable=mv, values=["auto", "show", "hide"], state="readonly", width=7)
        cb.pack(side="left", padx=8)
        cb.bind("<<ComboboxSelected>>", lambda _e: (self.cfg.update("strip", mode=mv.get()),
                                                    self._on_setting("strip", "mode")))
        Tip(cb, "auto = only when you're in a call with someone else")
        self.index_item("home", None, "Strip visibility", "auto / show / hide", "mode hide show")

        def refresh():
            snap = self.last_snap
            ppl = [m for m in snap.get("members", []) if not m.get("is_self")]
            who.set(f"In voice: {snap['channel']}  ·  {len(ppl)} other{'s' * (len(ppl) != 1)}"
                    if snap.get("in_call") else "Not in voice")
            names = [self.users.display_name(i, self._discord_name(i)) for i in self._speaking_list()]
            names = [n for n in names if n]
            talk.set(("Talking: " + ", ".join(names)) if names else "Nobody's talking")
            bits = (["Calm mode is ON"] if getattr(self, "calm", False) else []) + \
                ([f"Spotlight: {self._name(self.spotlight)}"] if getattr(self, "spotlight", None) else [])
            calm_line.set("  ·  ".join(bits))
            if hasattr(self, "_calm_refresh"):
                self._calm_refresh()
            if mv.get() != self.cfg.get("strip", "mode"):
                mv.set(self.cfg.get("strip", "mode"))
        refresh()
        return refresh

    def _sec_calm(self, s):
        """Stage Manager-style controls for the whole call: Calm mode and the spotlight."""
        fl = self.flow(s.body)
        self.calm_btn = ttk.Button(fl, text="Calm mode", command=lambda: self.set_calm(not self.calm))
        Tip(self.calm_btn, "Pauses every fun thing (reactions, throws, touches, signs, effect buttons) when a "
                           "call gets serious.")
        spot = ttk.Button(fl, text="Clear spotlight", command=lambda: self.set_spotlight(self.spotlight))
        self.note(s.body, "Calm mode pauses every fun thing. Spotlight dims everyone else: right-click someone in "
                          "the call list.")
        self.index_item("home", "Calm + spotlight", "Calm mode", "Pauses every fun thing", "serious pause")
        self.index_item("home", "Calm + spotlight", "Spotlight", "Right-click someone in the call", "dim")

        def refresh():
            sp = getattr(self, "spotlight", None)
            fl.hide(spot, not sp)
            if sp:
                spot.configure(text=f"Clear spotlight ({self._name(sp)})")
        self._calm_refresh = refresh
        self.ui_q.put(("calm", None, None))

    def _tile_people(self, body):
        """Home tile: the last few joins and leaves."""
        lines = tk.StringVar()
        self.tile_text(body, var=lines)

        def refresh():
            ev = [e for e in list(getattr(self, "events", []))[-60:] if e["kind"] in ("join", "leave", "ban")][-4:]
            lines.set("\n".join(time.strftime("%H:%M  ", time.localtime(e["t"])) + e["text"]
                                for e in reversed(ev)) or "No joins yet")
        refresh()
        return refresh

    def _tile_connections(self, body):
        """Home tile: Discord + OBS status and Reconnect."""
        dv, ov = tk.StringVar(), tk.StringVar()
        self.tile_text(body, var=dv)
        self.tile_text(body, var=ov)
        fl = self.flow(body, bg=TILE)
        ttk.Button(fl, text="Reconnect Discord", style="Small.TButton", command=self.discord_restart)
        ttk.Button(fl, text="Reconnect OBS", style="Small.TButton", command=lambda: self.obs.restart())
        self.index_item("home", None, "Reconnect", "Discord / OBS", "connection")

        def refresh():
            st = getattr(self, "conn_state", {})
            dv.set("Discord: " + st.get("discord", "starting…"))
            ov.set("OBS: " + st.get("obs", "starting…"))
        refresh()
        return refresh

    def _sec_call(self, s):
        """The people in the call: Friend / Ban from Callbox buttons, right-click for more."""
        self.call_var = tk.StringVar(value="Not in voice")
        tk.Label(s.body, textvariable=self.call_var, bg=PANEL, fg=DIM, font=(FONT, FS - 1),
                 anchor="w").pack(fill="x")
        self.call_rows = tk.Frame(s.body, bg=FIELD)
        self.call_rows.pack(fill="x", pady=(4, 0))
        self.note(s.body, "Double-click a name for their page. Right-click for Spotlight, priority, group, role "
                          "and more.")
        self._mode_hooks.append(lambda _m: self._show_roster(self.last_snap))

    def _sec_test_people(self, s):
        """Test people (they show on the strip and in venues): join, leave, talk, mute, deafen."""
        fl = self.flow(s.body)
        ttk.Button(fl, text="+ Join", command=self.roster.demo_add)
        ttk.Button(fl, text="− Leave", command=self.roster.demo_remove)
        ttk.Button(fl, text="Clear", command=self.roster.demo_clear)
        ttk.Button(fl, text="Mute one", command=lambda: self._fake_status("muted"))
        ttk.Button(fl, text="Deafen one", command=lambda: self._fake_status("deafened"))
        self.fake_talk = tk.BooleanVar(value=False)
        ttk.Checkbutton(s.body, text="Test people talk at random", variable=self.fake_talk,
                        command=self._fake_talk_toggled).pack(anchor="w", pady=(6, 0))
        self.note(s.body, "Switch to a venue scene in OBS to watch them there too.")
        self.index_item("home", "Test people", "+ Join a test person", "demo", "test demo join fake")

    def _sec_log(self, s):
        self.logbox = tk.Text(s.body, bg=FIELD, fg=DIM, borderwidth=0, highlightthickness=0, height=16,
                              font=(FONT_M, 9), state="disabled", wrap="word")
        self.logbox.pack(fill="x")

    # ---- fake talking for test people (moved here from the Puppets tab) ----------------------------------
    def _fake_talk_toggled(self):
        if self.fake_talk.get():
            self._fake_talk_tick()
        else:
            for m in self.last_snap["members"]:
                if m.get("demo"):
                    self.roster.set_speaking(m["id"], False)

    def _fake_status(self, key):
        """Flip mute/deafen on a random test person, to see the muted/deafened pictures."""
        import random
        demos = [m for m in self.last_snap["members"] if m.get("demo")]
        if demos:
            m = random.choice(demos)
            self.roster.demo_set(m["id"], **{key: not m.get(key)})

    def _fake_talk_tick(self):
        import random
        if not self.fake_talk.get():
            return
        demos = [m["id"] for m in self.last_snap["members"] if m.get("demo")]
        talk = set(random.sample(demos, k=min(len(demos), random.choice((0, 1, 1, 1, 2))))) if demos else set()
        for d in demos:
            self.roster.set_speaking(d, d in talk)
        self.root.after(random.randint(900, 2200), self._fake_talk_tick)

    # ---- Look tab -------------------------------------------------------------------------------------------
    STRIP_LAYOUT = (
        S("max_size", "Max reactive size", "int", "Biggest a reactive gets", rng=(60, 480), step=5, fmt=PX),
        S("gap", "Gap", "int", "Space between reactives", rng=(0, 80), fmt=PX),
        S("padding", "Edge padding", "int", "Space at the ends of the strip", rng=(0, 120), fmt=PX),
        S("align", "Line up", "choice", "Where the row sits", choices=["left", "center", "even"]),
        S("show_self", "Show my own reactive", "bool"),
        S("min_others", "Others needed to open", "int", "People besides you before the strip shows",
          rng=(1, 10), tip="With Strip on auto (Home), the strip only opens once this many other people are in "
                           "the call. This is the main group's number; other groups set their own.",
          words="threshold main group"),
        S("duration_ms", "Slide time", "int", "How long a reactive takes to slide over", rng=(100, 2000), step=10,
          fmt=MS, adv=True),
        S("overshoot", "Overshoot", "float", "1.0 = none, 1.25 = a little bounce", rng=(1.0, 2.0), step=0.05,
          adv=True, words="bounce"),
    )
    STRIP_NAMES = (
        S("name_mode", "Show names", "choice", choices=["off", "below", "over", "above"]),
        S("name_size", "Name size", "int", "Shrinks along with the reactives in crowded calls", rng=(8, 48), fmt=PX),
        S("name_fit", "Long names", "choice", "When a name doesn't fit", choices=NAME_FITS,
          tip="cut = …   shrink = smaller text   widen = more room   spill = overlap neighbors"),
    )

    def _sec_layout(self, s):
        self.cards(s, self.cfg_store("strip"), self.STRIP_LAYOUT)

    def _sec_names(self, s):
        self.cards(s, self.cfg_store("strip"), self.STRIP_NAMES)

    def _sec_framing(self, s):
        """Me / Everyone else framing. Each person's own framing is on their page."""
        self.look_target = tk.StringVar(value="Me")
        self.look_ids = {"Me": "self", "Everyone else": "default"}
        pick = tk.Frame(s.body, bg=PANEL)
        pick.pack(fill="x", pady=(4, 0))
        for label in ("Me", "Everyone else"):
            ttk.Radiobutton(pick, text=label, value=label, variable=self.look_target,
                            command=lambda: self._load_look()).pack(side="left", padx=(0, 12))
        self.look_reset = ttk.Button(pick, text="Reset", style="Small.TButton", command=self._reset_look)
        self.look_reset.pack(side="right")
        self.look_hint = tk.StringVar()
        self.note(s.body, "", var=self.look_hint)
        self._look_load_fn = self._framing(s.body, self._look_key)
        self.note(s.body, "Size is relative to everyone else. Zoom + focus crop the picture, e.g. zoom 2× with "
                          "focus up top to frame just head and shoulders. Each person's own framing is on their "
                          "page (People).")
        self._load_look()

    FRAMING = (("scale", "Size", 0.5, 2.5, lambda v: f"{v:.2f}×"),
               ("zoom", "Zoom", 1.0, 4.0, lambda v: f"{v:.2f}×"),
               ("fx", "Focus left ↔ right", 0.0, 1.0, lambda v: f"{v * 100:.0f}%"),
               ("fy", "Focus top ↕ bottom", 0.0, 1.0, lambda v: f"{v * 100:.0f}%"))

    def _framing(self, parent, keyfn):
        """Size / zoom / focus sliders for whoever keyfn() names ("self", "default" or a person id).
        Returns load(): call it when the person changes."""
        rows = {}
        for k, label, lo, hi, fmt in self.FRAMING:
            r = tk.Frame(parent, bg=PANEL)
            r.pack(fill="x", pady=2)
            tk.Label(r, text=label, bg=PANEL, fg=FG, font=(FONT, FS), anchor="w").pack(fill="x")
            line = tk.Frame(r, bg=PANEL)
            line.pack(fill="x")
            var = tk.DoubleVar()
            txt = tk.Label(line, bg=PANEL, fg=ACCENT, font=(FONT, FS - 1), width=6, anchor="e")
            txt.pack(side="right")
            sc = ttk.Scale(line, from_=lo, to=hi, variable=var,
                           command=lambda _v, k=k, v=var, t=txt, f=fmt: self._look_drag(k, v, t, f, keyfn()))
            sc.pack(side="left", fill="x", expand=True)
            sc.bind("<ButtonRelease-1>", lambda _e: self.cfg.save())
            rows[k] = (var, txt, fmt)
        self.index_item("look", "Framing", "Framing: size, zoom, focus", "Me / Everyone else, or on a person's page",
                        "crop look scale")

        def load():
            key = keyfn()
            if not key:
                return
            look = self._look_get(key)
            self._loading_look = True
            for k, (var, txt, fmt) in rows.items():
                v = float(look.get(k, 1.0 if k in ("scale", "zoom") else 0.5))
                var.set(v)
                txt.configure(text=fmt(v))
            self._loading_look = False
        return load

    # ---- looks helpers ----------------------------------------------------------------
    def _look_key(self):
        return self.look_ids.get(self.look_target.get(), "self")

    def _person_look_key(self):
        uid = self.person_uid
        return "self" if uid and uid == self.last_snap.get("self_id") else uid

    def _look_get(self, key):
        looks = self.cfg.section("looks")
        base = dict(looks.get("default") or {})
        if key == "default":
            return base
        if key == "self":
            return {**base, **(looks.get("self") or {})}
        return {**base, **(self.users.looks_of(key) or {})}

    def _load_look(self):
        if not hasattr(self, "_look_load_fn"):
            return
        self._look_load_fn()
        key = self._look_key()
        self.look_hint.set({"self": "Your own reactive", "default": "Anyone without their own framing"}[key])
        self.look_reset.state(["disabled"] if key == "default" else ["!disabled"])

    def _look_drag(self, k, var, txt, fmt, key=None):
        if getattr(self, "_loading_look", False):
            return
        v = round(float(var.get()), 3)
        txt.configure(text=fmt(v))
        key = key or self._look_key()
        looks = self.cfg.section("looks")
        if key in ("self", "default"):
            cur = dict(looks.get(key) or {})
            cur[k] = v
            self.cfg.put("looks", key, cur, save=False)
        else:
            with self.cfg.lock:   # saved when the slider is released
                rec = self.users.data["people"].setdefault(key, {})
                rec["looks"] = {**self._look_get(key), k: v}
                nm = next((m["name"] for m in self.last_snap.get("members", []) if m["id"] == key), "")
                if nm:
                    rec["name"] = nm
        self._publish()

    def _reset_look(self, key=None):
        key = key or self._look_key()
        looks = self.cfg.section("looks")
        if key == "self":
            self.cfg.put("looks", "self", dict(looks.get("default") or {}))
        elif key != "default":
            with self.cfg.lock:
                rec = self.users.person(key)
                if rec is not None:
                    rec.pop("looks", None)
                    if set(rec) <= {"name"}:
                        self.users.forget_person(key)
                    self.cfg.save()
        self._load_look()
        if getattr(self, "_person_look_fn", None) and self.person_uid:
            self._person_look_fn()
        self._publish()

    def _refresh_look_targets(self, snap):
        """1.2.0: the Look tab only frames Me / Everyone else; people are framed on their own page."""
        self._load_look()

    # ---- People tab (v0.4.0 Users, 1.2.0 a list + one page per person) --------------------------------
    @property
    def u_sel(self):
        """The person whose page is open (older code calls it u_sel)."""
        return self.person_uid

    def _sec_people(self, s):
        """You, people in the call, then saved people. Click someone for their page."""
        st = ttk.Style(self.root)
        st.configure("Treeview", background=FIELD, fieldbackground=FIELD, foreground=FG,
                     borderwidth=0, rowheight=24)
        st.map("Treeview", background=[("selected", HOVER)], foreground=[("selected", FG)])
        st.configure("Treeview.Heading", background=PANEL, foreground=DIM, borderwidth=0)
        cols = ("name", "prio", "status")
        self.utree = ttk.Treeview(s.body, columns=cols, show="headings", selectmode="browse", height=6)
        for c, t, w in (("name", "Name", 150), ("prio", "P", 30), ("status", "", 110)):
            self.utree.heading(c, text=t, anchor="w")
            self.utree.column(c, width=w, minwidth=w if c != "name" else 80, anchor="w", stretch=(c == "name"))
        self.utree.pack(fill="x")
        self.utree.bind("<Double-1>", lambda e: self._tree_open(e))
        self.utree.bind("<Return>", lambda e: self._tree_open())
        self.utree.bind("<Button-3>", self._tree_menu)
        self.note(s.body, "P = priority (1 = far left, 5 = far right). Double-click someone for their page; "
                          "right-click for more.")
        a = s.adv_body()
        d = tk.Frame(a, bg=PANEL)
        d.pack(fill="x", pady=(4, 0))
        tk.Label(d, text="New people start at priority", bg=PANEL, fg=FG, font=(FONT, FS)).pack(side="left")
        self.u_default = tk.StringVar(value=str(self.users.default_priority))
        dcb = ttk.Combobox(d, textvariable=self.u_default, values=PRIORITIES, state="readonly", width=4)
        dcb.pack(side="left", padx=8)
        dcb.bind("<<ComboboxSelected>>", lambda _e: self._set_default_priority())
        self.index_item("people", "People", "New people start at priority", "Advanced", "default priority")
        self._reload_users()

    def _tree_open(self, e=None):
        uid = self.utree.identify_row(e.y) if e is not None else (self.utree.selection() or [None])[0]
        if uid:
            self.open_person(uid)

    def _tree_menu(self, e):
        uid = self.utree.identify_row(e.y)
        if uid:
            self.utree.selection_set(uid)
            self._call_menu(e, uid)

    def _person_basics(self, s):
        f = tk.Frame(s.body, bg=PANEL)
        f.pack(fill="x")
        f.columnconfigure(1, weight=1)

        def lbl(r, text):
            tk.Label(f, text=text, bg=PANEL, fg=FG, font=(FONT, FS), anchor="w").grid(
                row=r, column=0, sticky="w", pady=3, padx=(0, 10))
        lbl(0, "Nickname")
        self.u_nick = tk.StringVar()
        e = ttk.Entry(f, textvariable=self.u_nick)
        e.grid(row=0, column=1, sticky="ew", pady=3)
        e.bind("<Return>", lambda _e: self._save_user("nickname"))
        e.bind("<FocusOut>", lambda _e: self._save_user("nickname"))
        Tip(e, "Blank = their Discord name")
        lbl(1, "Role")
        self.u_role = tk.StringVar()
        rcb = ttk.Combobox(f, textvariable=self.u_role, state="readonly", width=14, values=list(ROLE_LABELS.values()))
        rcb.grid(row=1, column=1, sticky="w", pady=3)
        rcb.bind("<<ComboboxSelected>>", lambda _e: self._save_user("role"))
        lbl(2, "Group")
        self.u_group = tk.StringVar()
        self.u_group_cb = ttk.Combobox(f, textvariable=self.u_group, state="readonly", width=14)
        self.u_group_cb.grid(row=2, column=1, sticky="w", pady=3)
        self.u_group_cb.bind("<<ComboboxSelected>>", lambda _e: self._save_user("group"))
        lbl(3, "Priority")
        self.u_prio = tk.StringVar()
        cb = ttk.Combobox(f, textvariable=self.u_prio, values=PRIORITIES, state="readonly", width=6)
        cb.grid(row=3, column=1, sticky="w", pady=3)
        cb.bind("<<ComboboxSelected>>", lambda _e: self._save_user("priority"))
        Tip(cb, "1 = far left, 5 = far right. Ties go to whoever joined first.")
        self.u_mic = tk.BooleanVar()
        ttk.Checkbutton(s.body, text="Ignore their mic (always reads as talking: no hops, nobody turns to them)",
                        variable=self.u_mic, command=lambda: self._save_user("mic_ignore")).pack(anchor="w", pady=(6, 0))
        fl = self.flow(s.body)
        ttk.Button(fl, text="Forget", command=self._forget_user)
        Tip(fl.winfo_children()[-1], "Drops everything saved about them (nickname, pictures, framing, …)")
        for t, w in (("Nickname", "nick"), ("Role", "friend stage manager sm"), ("Group", ""), ("Priority", ""),
                     ("Ignore their mic", "talking"), ("Ban from Callbox", "block unban"), ("Forget", "delete")):
            self.index_item("person", "Basics", t, "On a person's page", w)
        return self._load_user

    def _person_ban_ui(self, parent):
        """The person's ban line + Ban from Callbox / Unban (top of the Moderation section)."""
        self.u_ban_line = tk.StringVar()
        self.note(parent, "", var=self.u_ban_line)
        fl = self.flow(parent)
        self.u_ban_btn = ttk.Button(fl, text="Ban from Callbox", style="Ban.TButton", command=self._toggle_ban)
        Tip(self.u_ban_btn, "Off the strip and venues (after the ban hammer), and locked out of the phone remote. "
                            "Not a Discord or server ban.")

    def _toggle_ban(self):
        uid = self.person_uid
        if not uid or uid == self.last_snap.get("self_id"):
            return
        if self.users.is_blocked(uid):
            self._edit_user(uid, blocked=False)
            self.log("Unbanned " + self._name(uid))
        else:
            self._ban(uid)
        self.root.after(50, self._load_user)

    def _person_pictures(self, s):
        fl = self.flow(s.body)
        for slot, label in (("idle", "Idle…"), ("talk", "Talking…"), ("mute", "Muted…"), ("deaf", "Deafened…")):
            ttk.Button(fl, text=label, style="Small.TButton", command=lambda slot=slot: self._user_picture(slot))
        ttk.Button(fl, text="Reset", style="Small.TButton", command=self._reset_picture)
        self.u_pic = tk.StringVar(value="")
        self.note(s.body, "", var=self.u_pic)
        self.u_prev = tk.Canvas(s.body, width=132, height=196, bg=PANEL, highlightthickness=0)
        self.u_prev.pack(anchor="w", pady=(6, 0))
        self._u_prev_imgs = []
        self.note(s.body, "PNG, WebP, JPG or GIF, any size (square works best). No talking picture = they hop.")
        self.index_item("person", "Pictures", "Pictures (idle / talking / muted / deafened)", "", "upload avatar reset")
        return lambda: self.person_uid and self._show_user_picture(self.person_uid)

    def _person_framing(self, s):
        self._person_look_fn = self._framing(s.body, self._person_look_key)
        fl = self.flow(s.body)
        ttk.Button(fl, text="Reset to Everyone else", style="Small.TButton",
                   command=lambda: self._reset_look(self._person_look_key()))
        self.index_item("person", "Framing", "Framing for one person", "", "size zoom focus crop")
        return self._person_look_fn

    def _user_rows(self):
        """(id, discord name, status) for you, people in the call, then saved people."""
        snap = self.last_snap
        rows, seen = [], set()
        for m in snap["members"]:
            if m.get("demo"):
                continue
            rows.append((m["id"], m["name"], "you" if m.get("is_self") else "in call"))
            seen.add(m["id"])
        me = snap.get("self_id")
        if me and me not in seen:
            rows.insert(0, (me, self.users.display_name(me), "you"))
            seen.add(me)
        for pid in self.users.saved_ids():
            if pid not in seen:
                rows.append((pid, "", "saved"))
        return rows

    def _reload_users(self):
        if not hasattr(self, "utree"):
            return
        self.utree.delete(*self.utree.get_children())
        me = self.last_snap.get("self_id")
        rows = self._user_rows()
        for uid, dname, status in rows:
            name = self.users.display_name(uid, dname) or uid
            g = self.users.group_of(uid)
            if g != MAIN:
                status += f" · {g}"
            if self.users.is_blocked(uid):
                status += " · banned"
            self.utree.insert("", "end", iid=uid, values=(name, self.users.priority_of(uid, uid == me), status))
        self.utree.configure(height=max(3, min(len(rows), 14)))
        if self.person_uid and self._tab == "people":
            self._load_user()

    def _load_user(self):
        uid = self.person_uid
        if not uid or not hasattr(self, "u_nick"):
            return
        me = self.last_snap.get("self_id")
        rec = self.users.person(uid) or {}
        self.u_group_cb["values"] = self.users.groups()
        self.u_nick.set(rec.get("nickname", ""))
        self.u_prio.set(str(self.users.priority_of(uid, uid == me)))
        self.u_group.set(self.users.group_of(uid))
        self.u_mic.set(self.users.mic_ignored(uid))
        self.u_role.set(ROLE_LABELS.get(self.users.role_of(uid), ROLE_LABELS[""]))
        banned = self.users.is_blocked(uid)
        if hasattr(self, "u_ban_btn"):          # in the Moderation section
            if uid == me:
                self.u_ban_btn.state(["disabled"])
                self.u_ban_line.set("")
            else:
                self.u_ban_btn.state(["!disabled"])
                self.u_ban_btn.configure(text="Unban" if banned else "Ban from Callbox")
                self.u_ban_line.set("Banned from Callbox: off the strip and venues, and locked out of the remote."
                                    if banned else "")
        self.person_title.set((self.users.display_name(uid, self._discord_name(uid) or rec.get("name", "")) or uid)
                              + ("  (you)" if uid == me else ""))

    # ---- pictures (v0.6.0): own picture overrides the Discord profile picture ----
    def _show_user_picture(self, uid):
        if not hasattr(self, "u_pic"):
            return
        from .pictures import uploads_for
        ups = uploads_for(uid)
        names = {"idle": "idle", "talk": "talking", "mute": "muted", "deaf": "deafened"}
        self.u_pic.set(("Own pictures: " + ", ".join(names[k] for k in ("idle", "talk", "mute", "deaf") if k in ups))
                       if ups else "Using their Discord profile picture")
        self._draw_user_preview(uid)

    def _user_member(self, uid):
        """The person as the picture maker needs them: from the call if they're here, else saved."""
        m = next((m for m in self.last_snap["members"] if m["id"] == uid), None)
        if m:
            return m
        rec = self.users.person(uid) or {}
        return {"id": uid, "name": rec.get("name", ""), "avatar": rec.get("avatar") or None, "demo": False}

    def _draw_user_preview(self, uid):
        cv = self.u_prev
        cv.delete("all")
        self._u_prev_imgs = []
        res = self.pictures.get(self._user_member(uid))
        if not res:
            cv.create_text(75, 70, text="making picture…", fill=DIM, font=(FONT, 9))
            return
        try:
            from PIL import Image, ImageTk
        except ImportError:
            return
        spots = (("pic", 4, 0, 120, ""), ("talk", 0, 128, 40, "talk"), ("mute", 44, 128, 40, "muted"),
                 ("deaf", 88, 128, 40, "deaf"))
        for key, x, y, size, label in spots:
            url = res.get(key) or ""
            path = self.pictures.path_for(url.rsplit("/", 1)[-1]) if url else None
            if not path:
                if label:   # no talking picture: they just hop
                    cv.create_oval(x + 4, y + 4, x + size - 4, y + size - 4, outline=DIM, dash=(3, 3))
                    cv.create_text(x + size / 2, y + size / 2, text="hop", fill=DIM, font=(FONT, 8))
                    cv.create_text(x + size / 2, y + size + 10, text=label, fill=DIM, font=(FONT, 8))
                continue
            with Image.open(path) as im:
                pv = im.convert("RGBA").resize((size, size), Image.LANCZOS)
            if key in ("mute", "deaf") and res.get("badge_" + key):
                from .pictures import badge_image
                bd = badge_image(key).resize((max(8, int(size * 0.34)),) * 2, Image.LANCZOS)
                pv.alpha_composite(bd, (size - bd.width, size - bd.height))
            ph = ImageTk.PhotoImage(pv)
            self._u_prev_imgs.append(ph)
            cv.create_image(x, y, image=ph, anchor="nw")
            if label:
                cv.create_text(x + size / 2, y + size + 10, text=label, fill=DIM, font=(FONT, 8))

    def _user_picture(self, which):
        uid = self.u_sel
        if not uid:
            return
        from tkinter import filedialog
        from .pictures import save_upload
        p = filedialog.askopenfilename(parent=self.root, title="Talking picture" if which == "talk" else "Picture",
                                       filetypes=[("Pictures", "*.png *.webp *.jpg *.jpeg *.gif"), ("All files", "*.*")])
        if not p:
            return
        try:
            save_upload(uid, which, p)
        except Exception as e:
            self.status_var.set(f"Couldn't use that picture: {e}")
            return
        self.pictures.forget_person(uid)
        self._show_user_picture(uid)
        self._publish()

    def _reset_picture(self, uid=None):
        uid = uid or self.u_sel
        if not uid:
            return
        from .pictures import clear_uploads
        clear_uploads(uid)
        self.pictures.forget_person(uid)
        self._show_user_picture(uid)
        self._publish()

    def _discord_name(self, uid):
        return next((m["name"] for m in self.last_snap["members"] if m["id"] == uid), "")

    def _edit_user(self, uid, **vals):
        with self.cfg.lock:
            nm = self._discord_name(uid)
            if nm:
                vals.setdefault("name", nm)
            self.users.update_person(uid, **vals)
        self._publish()
        self._reload_users()
        self._show_roster(self.last_snap)

    def _save_user(self, field):
        uid = self.u_sel
        if not uid:
            return
        val = {"nickname": lambda: self.u_nick.get(), "priority": lambda: int(self.u_prio.get()),
               "group": lambda: self.u_group.get(), "blocked": lambda: self.u_block.get(),
               "mic_ignore": lambda: self.u_mic.get(),
               "role": lambda: {v: k for k, v in ROLE_LABELS.items()}.get(self.u_role.get(), "")}[field]()
        cur = (self.users.person(uid) or {}).get(field)
        if field == "nickname" and (cur or "") == val.strip():
            return
        self._edit_user(uid, **{field: val})
        if field == "blocked":
            self.log(("Blocked " if val else "Unblocked ") + self.users.display_name(uid, self._discord_name(uid)))

    def _set_default_priority(self):
        with self.cfg.lock:
            self.users.set_setting("default_priority", int(self.u_default.get()))
        self._publish()
        self._reload_users()

    def _forget_user(self):
        uid = self.u_sel
        if uid and self.users.person(uid) is not None:
            from tkinter import messagebox
            if not messagebox.askyesno("Forget", f"Forget everything saved about {self._name(uid)}?",
                                       parent=self.root):
                return
            with self.cfg.lock:
                self.users.forget_person(uid)
            self._publish()
            self._reload_users()
            self.goto("people")

    def _call_menu(self, event, uid):
        if not uid:
            return
        me = self.last_snap.get("self_id")
        m = tk.Menu(self.root, tearoff=0, bg=PANEL, fg=FG, activebackground=HOVER, activeforeground=FG)
        m.add_command(label=self.users.display_name(uid, self._discord_name(uid)), state="disabled")
        m.add_separator()
        m.add_command(label="Take the spotlight away" if self.spotlight == uid else "Spotlight",
                      command=lambda: self.set_spotlight(uid))
        if uid != me:
            blocked = self.users.is_blocked(uid)
            m.add_command(label="Unban" if blocked else "Ban from Callbox",
                          command=lambda: self._edit_user(uid, blocked=False) if blocked else self._ban(uid))
        pm = tk.Menu(m, tearoff=0, bg=PANEL, fg=FG, activebackground=HOVER, activeforeground=FG)
        cur = self.users.priority_of(uid, uid == me)
        for p in range(1, 6):
            pm.add_command(label=f"{p}{'  ✓' if p == cur else ''}",
                           command=lambda p=p: self._edit_user(uid, priority=p))
        m.add_cascade(label="Priority", menu=pm)
        gm = tk.Menu(m, tearoff=0, bg=PANEL, fg=FG, activebackground=HOVER, activeforeground=FG)
        curg = self.users.group_of(uid)
        for g in self.users.groups():
            gm.add_command(label=f"{g}{'  ✓' if g == curg else ''}",
                           command=lambda g=g: self._edit_user(uid, group=g))
        m.add_cascade(label="Group", menu=gm)
        rm = tk.Menu(m, tearoff=0, bg=PANEL, fg=FG, activebackground=HOVER, activeforeground=FG)
        curr = self.users.role_of(uid)
        for val, lbl in (("", "Everyone"), ("friend", "Friend"), ("sm", "Stage Manager")):
            rm.add_command(label=f"{lbl}{'  ✓' if val == curr else ''}",
                           command=lambda val=val: self._edit_user(uid, role=val))
        if uid != me:
            m.add_cascade(label="Role", menu=rm)
        self.hooks("call_menu", m, uid)
        m.add_command(label="Reset picture", command=lambda: self._reset_picture(uid))
        ign = self.users.mic_ignored(uid)
        m.add_command(label=("✓ " if ign else "") + "Ignore their mic",
                      command=lambda: self._edit_user(uid, mic_ignore=not ign))
        m.add_command(label="Open their page", command=lambda: self._goto_user(uid))
        m.tk_popup(event.x_root, event.y_root)

    def _goto_user(self, uid):
        self.open_person(uid)

    # ---- groups (v0.4.0) ---------------------------------------------------------------
    GROUP_STRIP_KEYS = (("max_size", "Max reactive size (px)", int), ("gap", "Gap (px)", int),
                        ("align", "Line up", ["left", "center", "even"]),
                        ("name_mode", "Show names", ["off", "below", "over", "above"]),
                        ("name_size", "Name size (px)", int), ("name_fit", "Long names", NAME_FITS))

    def _sec_groups(self, s):
        """1.2.0: the group list on top, the picked group's settings under it (fits a narrow window)."""
        f = s.body
        left = tk.Frame(f, bg=PANEL)
        left.pack(fill="x")
        self.glist = tk.Listbox(left, bg=FIELD, fg=FG, selectbackground=HOVER, highlightthickness=0,
                                borderwidth=0, activestyle="none", font=(FONT, 10), height=4,
                                exportselection=False)
        self.glist.pack(fill="x")
        self.glist.bind("<<ListboxSelect>>", lambda _e: self._load_group())
        self.g_name = tk.StringVar()
        ttk.Entry(left, textvariable=self.g_name).pack(fill="x", pady=(6, 2))
        fl = self.flow(left)
        ttk.Button(fl, text="Add", style="Small.TButton", command=self._add_group)
        ttk.Button(fl, text="Rename", style="Small.TButton", command=self._rename_group)
        ttk.Button(fl, text="Delete", style="Small.TButton", command=self._delete_group)
        self.note(left, "Type a name, then Add or Rename. Deleting sends its people to main.")
        self.index_item("people", "Groups", "Groups: add, rename, delete", "", "group source rides members")

        r = ttk.Frame(f, style="Panel.TFrame")
        r.pack(fill="x", pady=(10, 0))
        r.columnconfigure(1, weight=1)
        self.g_detail = r
        self.g_main = tk.Frame(f, bg=PANEL)
        self.note(self.g_main, "main is everyone who isn't in another group. Its OBS source is Settings → OBS → "
                               "Strip source name, and its strip settings are on the Look tab.")
        gm = self.flow(self.g_main)
        ttk.Button(gm, text="Look → Layout", style="Small.TButton", command=lambda: self.goto("look", "Layout"))
        ttk.Button(gm, text="Settings → OBS", style="Small.TButton", command=lambda: self.goto("settings", "OBS"))
        self.g_title = tk.StringVar()
        ttk.Label(r, textvariable=self.g_title, style="Panel.TLabel", font=(FONT_B, 11)
                  ).grid(row=0, column=0, columnspan=2, sticky="w", pady=(0, 4))
        self.g_url = tk.StringVar()
        uf = ttk.Frame(r, style="Panel.TFrame")
        uf.grid(row=1, column=0, columnspan=2, sticky="w")
        ttk.Label(uf, textvariable=self.g_url, style="Panel.TLabel", foreground=ACCENT).pack(side="left")
        ttk.Button(uf, text="Copy", command=lambda: self._copy(self.g_url.get())).pack(side="left", padx=8)
        self.g_vars, self.g_widgets = {}, {}
        rows = (("source_name", "OBS source", "Browser source it shows/hides"),
                ("follow_source", "Rides on", "Source it's attached to. Hidden → back to main"),
                ("min_members", "Members needed", "Fewer in the call → back to main"),
                ("others_needed", "Others needed", "Besides you, to open its source"))
        row = 2
        for key, label, hint in rows:
            ttk.Label(r, text=label, style="Panel.TLabel").grid(row=row, column=0, sticky="w", pady=3, padx=(0, 10))
            v = tk.StringVar()
            e = ttk.Entry(r, textvariable=v)
            e.grid(row=row, column=1, sticky="ew", pady=3)
            e.bind("<Return>", lambda _e, k=key: self._save_group(k))
            e.bind("<FocusOut>", lambda _e, k=key: self._save_group(k))
            self.wrap(ttk.Label(r, text=hint, style="Dim.TLabel"), 120).grid(row=row + 1, column=1, sticky="w")
            self.g_vars[key], self.g_widgets[key] = v, e
            row += 2
        self.g_strip_head = tk.StringVar()
        ttk.Label(r, textvariable=self.g_strip_head, style="Panel.TLabel",
                  font=(FONT_B, 10)).grid(row=row, column=0, columnspan=2, sticky="w", pady=(10, 2))
        row += 1
        for key, label, kind in self.GROUP_STRIP_KEYS:
            ttk.Label(r, text=label, style="Panel.TLabel").grid(row=row, column=0, sticky="w", pady=2, padx=(0, 10))
            v = tk.StringVar()
            if isinstance(kind, list):
                w = ttk.Combobox(r, textvariable=v, values=[""] + kind, state="readonly", width=12)
                w.bind("<<ComboboxSelected>>", lambda _e, k=key: self._save_group_strip(k))
            else:
                w = ttk.Entry(r, textvariable=v, width=10)
                w.bind("<Return>", lambda _e, k=key: self._save_group_strip(k))
                w.bind("<FocusOut>", lambda _e, k=key: self._save_group_strip(k))
            w.grid(row=row, column=1, sticky="w", pady=2)
            self.g_vars["strip." + key] = v
            row += 1
        self.g_sel = MAIN
        self._reload_groups()

    def _reload_groups(self):
        groups = self.users.groups()
        self.glist.delete(0, "end")
        for g in groups:
            self.glist.insert("end", f"  {g}")
        if self.g_sel not in groups:
            self.g_sel = MAIN
        self.glist.selection_clear(0, "end")
        self.glist.selection_set(groups.index(self.g_sel))
        self._load_group()
        if hasattr(self, "u_group_cb"):
            self._reload_users()

    def _load_group(self):
        sel = self.glist.curselection()
        if sel:
            self.g_sel = self.users.groups()[sel[0]]
        g = self.g_sel
        cfg = self.users.group_cfg(g)
        port = self.cfg.get("strip", "port")
        self.g_url.set(f"http://127.0.0.1:{port}/" + ("" if g == MAIN else f"?group={g}"))
        is_main = g == MAIN
        if is_main:            # 1.2.0: main's settings live in one place each (OBS + Look); just link there
            self.g_detail.pack_forget()
            self.g_main.pack(fill="x", pady=(10, 0))
        else:
            self.g_main.pack_forget()
            self.g_detail.pack(fill="x", pady=(10, 0))
        self.g_title.set("main  (everyone not in another group)" if is_main else g)
        self.g_name.set("" if is_main else g)
        # main's source, threshold and strip settings are the OBS/Strip/Looks tab values,
        # edited here too; "rides on" and "members needed" don't apply to main
        for key in ("source_name", "follow_source", "min_members", "others_needed"):
            if is_main:
                val = {"source_name": self.cfg.get("obs", "source_name"),
                       "others_needed": self.cfg.get("strip", "min_others")}.get(key, "")
                self.g_vars[key].set("" if val == "" else str(val))
                self.g_widgets[key].state(["disabled"] if key in ("follow_source", "min_members") else ["!disabled"])
            else:
                self.g_vars[key].set(str(cfg.get(key, "")))
                self.g_widgets[key].state(["!disabled"])
        self.g_strip_head.set("Strip settings (same as the Strip and Looks tabs)" if is_main
                              else "Own strip settings (blank = same as main)")
        own = cfg.get("strip") or {}
        for key, _l, _k in self.GROUP_STRIP_KEYS:
            val = self.cfg.get("strip", key) if is_main else own.get(key, "")
            self.g_vars["strip." + key].set(str(val))

    def _save_group(self, key):
        g = self.g_sel
        raw = self.g_vars[key].get().strip()
        if g == MAIN:
            if key == "source_name" and raw and raw != self.cfg.get("obs", "source_name"):
                self.cfg.update("obs", source_name=raw)
                self._on_setting("obs", "source_name")
            elif key == "others_needed":
                try:
                    val = max(1, int(raw))
                except ValueError:
                    val = None
                if val and val != self.cfg.get("strip", "min_others"):
                    self.cfg.update("strip", min_others=val)
                    self._on_setting("strip", "min_others")
            self._sync_main_fields()
            return
        if key in ("min_members", "others_needed"):
            try:
                val = max(1, int(raw))
            except ValueError:
                self.g_vars[key].set(str(self.users.group_cfg(g)[key]))
                return
        else:
            val = raw
        if self.users.group_cfg(g).get(key) == val:
            return
        with self.cfg.lock:
            self.users.update_group(g, **{key: val})
        self._publish()

    def _save_group_strip(self, key):
        g = self.g_sel
        kind = dict((k, t) for k, _l, t in self.GROUP_STRIP_KEYS)[key]
        raw = self.g_vars["strip." + key].get().strip()
        if g == MAIN:
            if raw != "":
                try:
                    val = int(raw) if kind is int else raw
                except ValueError:
                    val = None
                if val is not None and val != self.cfg.get("strip", key):
                    self.cfg.update("strip", **{key: val})
                    self._on_setting("strip", key)
            self._sync_main_fields()
            return
        own = dict(self.users.group_cfg(g).get("strip") or {})
        if raw == "":
            own.pop(key, None)
        elif kind is int:
            try:
                own[key] = int(raw)
            except ValueError:
                self.g_vars["strip." + key].set(str(own.get(key, "")))
                return
        else:
            own[key] = raw
        with self.cfg.lock:
            self.users.update_group(g, strip=own)
        self._publish()

    def _sync_main_fields(self):
        """Main's values also show on the OBS/Strip/Looks tabs; keep both in step."""
        for (sec, key), var in self.setting_vars.items():
            var.set(str(self.cfg.get(sec, key)))
        if self.g_sel == MAIN:
            self._load_group()

    def _add_group(self):
        name = self.g_name.get().strip()
        try:
            with self.cfg.lock:
                self.users.add_group(name, source_name=f"Call Strip ({name})")
        except ValueError:
            self.status_var.set("Type a new, unused group name first")
            return
        self.g_sel = name
        self.log(f'Group "{name}" added. Add a browser source named "Call Strip ({name})" '
                 f"with URL http://127.0.0.1:{self.cfg.get('strip', 'port')}/?group={name}")
        self._reload_groups()
        self._publish()

    def _rename_group(self):
        old, new = self.g_sel, self.g_name.get().strip()
        if new == old:
            return
        try:
            with self.cfg.lock:
                self.users.rename_group(old, new)
        except ValueError as e:
            self.status_var.set(str(e))
            return
        self.g_sel = new
        self.log(f'Group "{old}" is now "{new}". Update its browser source URL to ?group={new}')
        self._reload_groups()
        self._publish()

    def _delete_group(self):
        g = self.g_sel
        if g == MAIN:
            self.status_var.set("main can't be deleted")
            return
        src = self.users.group_cfg(g).get("source_name")
        if src:
            self.obs.set_wants({src: False})
        with self.cfg.lock:
            self.users.delete_group(g)
        self.g_sel = MAIN
        self._reload_groups()
        self._publish()

    # ---- Settings tab: Discord + OBS ------------------------------------------------------------------
    DISCORD_FIELDS = (
        S("client_id", "Client ID", "str", "Your Discord app (Developer Portal)", words="application app id"),
        S("client_secret", "Client secret", "secret", "Developer Portal → OAuth2", words="password"),
        S("redirect_uri", "Redirect URI", "str", "Must match a redirect in the Developer Portal → OAuth2",
          adv=True),
    )
    OBS_FIELDS = (
        S("host", "Host", "str", "Where OBS runs (this PC = 127.0.0.1)"),
        S("port", "Port", "int", "OBS → Tools → WebSocket Server Settings", words="websocket"),
        S("password", "Password", "secret", "OBS → Tools → WebSocket Server Settings", words="websocket"),
        S("source_name", "Strip source name", "str", "The browser source Callbox shows and hides",
          tip="The main group's strip. Other groups name their own source in People → Groups.",
          words="call strip main group"),
    )

    def _sec_discord(self, s):
        """One Discord app does both: the call (RPC) and the remote's sign-in, so one set of fields."""
        from .config import DEFAULTS

        def put(key, val, final):
            self.cfg.update("discord", **{key: val})
            auth = (self.cfg.data.get("remote") or {}).get("auth")
            if isinstance(auth, dict) and key in ("client_id", "client_secret"):
                with self.cfg.lock:
                    auth[key] = val
                    self.cfg.save()
                self.hooks("discord_app_changed")
        store = Store("cfg:discord", lambda k: self.cfg.get("discord", k), put,
                      lambda k: DEFAULTS["discord"].get(k))
        self.cards(s, store, self.DISCORD_FIELDS)
        fl = self.flow(s.body)
        ttk.Button(fl, text="Reconnect", style="Accent.TButton", command=self.discord_restart)
        ttk.Button(fl, text="Re-authorize", command=self._reauth)
        ttk.Button(fl, text="Developer Portal",
                   command=lambda: webbrowser.open("https://discord.com/developers/applications"))
        self.note(s.body, "Used for the call and for sign-in on the phone remote (it's one app).")
        self.index_item("settings", "Discord", "Reconnect / Re-authorize Discord", "", "rpc login")

    def _sec_obs(self, s):
        self.cards(s, self.cfg_store("obs", live=False), self.OBS_FIELDS)
        fl = self.flow(s.body)
        ttk.Button(fl, text="Reconnect", style="Accent.TButton", command=lambda: self.obs.restart())
        self.row_label(s.body, "Browser sources")
        self.note(s.body, "Every address Callbox serves to OBS. Keep \"Shutdown source when not visible\" off.")
        box = tk.Frame(s.body, bg=PANEL)
        box.pack(fill="x", pady=(4, 0))
        self.index_item("settings", "OBS", "Browser source addresses", "strip, groups, venue, designer, splats, "
                        "ticker, popups, promo", "url link copy")

        def draw():
            for w in box.winfo_children():
                w.destroy()
            for name, url in self._browser_sources():
                r = tk.Frame(box, bg=PANEL, pady=3)
                r.pack(fill="x")
                r.columnconfigure(0, weight=1)
                tk.Label(r, text=name, bg=PANEL, fg=FG, font=(FONT, FS), anchor="w").grid(row=0, column=0, sticky="w")
                u = tk.Label(r, text=url, bg=PANEL, fg=ACCENT, font=(FONT, FS - 1), anchor="w", justify="left")
                u.grid(row=1, column=0, sticky="w")
                self.wrap(u, 80)
                ttk.Button(r, text="Copy", style="Small.TButton",
                           command=lambda url=url: self._copy(url)).grid(row=0, column=1, rowspan=2, sticky="e")
        draw()
        return draw

    def _browser_sources(self):
        """(name, address) for every OBS browser source Callbox and its plugins serve."""
        base = f"http://127.0.0.1:{self.cfg.get('strip', 'port')}"
        out = [(self.cfg.get("obs", "source_name") or "Call Strip", base + "/")]
        for g in self.users.groups():
            if g != MAIN:
                out.append((self.users.group_cfg(g).get("source_name") or f"Call Strip ({g})", f"{base}/?group={g}"))
        for part in self.hooks("browser_sources", base):
            out += list(part or [])
        return out

    # ---- actions --------------------------------------------------------------------
    def set_discord_app(self, client_id, client_secret):
        """The setup window's client ID + secret: for the call, and for the remote's sign-in."""
        if (client_id, client_secret) != (self.cfg.get("discord", "client_id"), self.cfg.get("discord", "client_secret")):
            self.cfg.update("discord", client_id=client_id, client_secret=client_secret,
                            access_token="", refresh_token="", expires_at=0,
                            remote_redirect="needed")     # the remote asks for its address at the first Go Live
            auth = (self.cfg.data.get("remote") or {}).get("auth")
            if isinstance(auth, dict):
                with self.cfg.lock:
                    auth.update(client_id=client_id, client_secret=client_secret)
                    self.cfg.save()
            self.hooks("discord_app_changed")
        for (sec, key), var in self.setting_vars.items():
            if sec == "discord" and key in ("client_id", "client_secret"):
                var.set(self.cfg.get("discord", key))
        for key in ("client_id", "client_secret"):
            for fn in self._syncs.get(("cfg:discord", key), []):
                fn()

    def discord_restart(self):
        self.root.focus_set()  # commit any field being edited
        self.root.after(50, self.discord.restart)

    def _reauth(self):
        self.cfg.update("discord", access_token="", refresh_token="", expires_at=0)
        self.discord_restart()

    def _toggle_startup(self):
        try:
            traymod.set_startup(self.startup_var.get())
            self.log("Start with Windows: " + ("on" if self.startup_var.get() else "off"))
        except OSError as e:
            self.log(f"Couldn't change startup setting: {e}")
            self.startup_var.set(traymod.startup_enabled())

    def _hide(self):
        self._remember_window()
        if self.tray.available:
            self.root.withdraw()
        else:
            self.root.iconify()

    def _show(self):
        self.root.deiconify()
        self.root.lift()
        self.root.focus_force()

    def _copy(self, text):
        self.root.clipboard_clear()
        self.root.clipboard_append(text)
        self.status_var.set("Copied")

    def _on_setting(self, sec, key):
        if getattr(self, "g_sel", None) == MAIN and hasattr(self, "g_strip_head"):
            self._load_group()
        if sec == "strip":
            self._publish()
        elif sec == "obs":
            self.obs.restart()
            self.hooks("obs_changed")
            self._publish()

    # ---- data flow ----------------------------------------------------------------------
    def _on_roster(self, snap):
        # remember when people leave (a friend's picked seat is held 5 minutes for them)
        before = {m["id"] for m in self.last_snap.get("members", [])}
        now_ids = {m["id"] for m in snap["members"]}
        t = time.time()
        for gone in before - now_ids:
            self.left_at[gone] = t
        same_call = snap.get("channel") == self.last_snap.get("channel") and before
        prev = {m["id"]: m for m in self.last_snap.get("members", [])}
        self.last_snap = snap
        if same_call:
            byid = {m["id"]: m for m in snap["members"]}
            for pid in now_ids - before:
                if not self.users.is_blocked(pid):
                    self.event("join", f"{self.users.display_name(pid, byid[pid]['name'])} joined", pid)
            for pid in before - now_ids:
                if not self.users.is_blocked(pid):
                    self.event("leave", f"{self.users.display_name(pid, prev[pid]['name'])} left", pid)
        with self.cfg.lock:
            for m in snap["members"]:
                if not m.get("demo"):
                    self.users.remember_name(m["id"], m["name"], m.get("avatar") or "")
        self._publish()
        self.ui_q.put(("roster", snap, None))

    def _on_watch(self, hidden):
        """OBS says which followed sources (like the cam) are hidden right now."""
        self.hidden_sources = set(hidden)
        if hidden:
            self.log("Hidden in OBS: " + ", ".join(sorted(hidden)))
        self._publish()
        self.ui_q.put(("lineup", None, None))

    def _pic_of(self, m):
        """Baked picture URLs for one person ('' until ready; the page shows nothing until then).
        pic/pic_talk/... are flat (edge + art); art*/edge*/glow* are the layers the strip and venue pages
        stack so edge effects never touch the art."""
        res = self.pictures.get(m) or {}
        b = self.pictures.badges
        return {"pic": res.get("pic", ""), "pic_talk": res.get("talk", ""),
                "pic_mute": res.get("mute", ""), "pic_deaf": res.get("deaf", ""),
                "art": res.get("art", ""), "art_talk": res.get("art_talk", ""),
                "art_mute": res.get("art_mute", ""), "art_deaf": res.get("art_deaf", ""),
                "edge": res.get("edge", ""), "edge_talk": res.get("edge_talk", ""),
                "glow": res.get("glow", ""), "glow_talk": res.get("glow_talk", ""),
                "fx": res.get("fx") or {}, "baking": bool(res.get("baking")),
                # v0.11.0: badge drawn by the page on top of the picture, outside the zoom/focus crop
                "badge_mute": b["mute"] if res.get("badge_mute") else "",
                "badge_deaf": b["deaf"] if res.get("badge_deaf") else ""}

    # ---- edge effects (Callbox 1.1) -------------------------------------------------------------------
    def _fx_settings(self):
        sec = self.cfg.data.setdefault("effects", {})
        return sec.setdefault("allowed", {}), sec.setdefault("locks", {})

    def _fx_of(self, uid):
        """This person's edge effects as they'll actually show: their picks, minus anything the host
        switched off or they haven't unlocked yet."""
        from . import effects as fxm
        with self.cfg.lock:
            rec = self.users.person(uid) or {}
            allowed, locks = self._fx_settings()
            mine = fxm.unlocked_for(rec, locks, is_host=uid == self.last_snap.get("self_id"))
            return fxm.clean(rec.get("fx"), allowed, mine)

    def _motion_of(self, uid):
        """(values, locked fields) for one person's puppet motion."""
        from . import motion as mo
        rec = self.users.person(uid) or {}
        return mo.effective(rec.get("motion"), rec.get("motion_override"),
                            (self.cfg.data.get("motion") or {}).get("everyone"))

    def set_motion_override(self, uid, values, who="Host"):
        """values None/{} clears it. uid "" = everyone. Safe from any thread."""
        from . import motion as mo
        vals = mo.clean(values, partial=True) if values else {}
        with self.cfg.lock:
            if uid:
                self.users.update_person(uid, motion_override=vals)
            else:
                self.cfg.data.setdefault("motion", {})["everyone"] = vals
                self.cfg.save()
        target = self._name(uid) if uid else "everyone"
        self.event("motion", f"{who} {'set' if vals else 'cleared'} the motion override for {target}", uid or None)
        self._publish()

    def _stats_loop(self):
        """Counts time in VC with you for everyone in the call (unlocks), once a minute."""
        while True:
            time.sleep(60)
            snap = self.last_snap
            if not snap.get("in_call"):
                continue
            ids = [m["id"] for m in snap.get("members", []) if not m.get("is_self") and not m.get("demo")]
            if not ids:
                continue
            with self.cfg.lock:
                for uid in ids:
                    rec = self.users.data["people"].setdefault(str(uid), {})
                    st = rec.setdefault("stats", {})
                    st["vc_seconds"] = int(st.get("vc_seconds", 0)) + 60
                self.cfg.save()

    def _pics_ready(self):
        """Pictures finish in bursts (everyone in a call at once): publish once per burst."""
        self.ui_q.put(("pics", None, None))
        if self._pics_timer is None or not self._pics_timer.is_alive():
            self._pics_timer = threading.Timer(0.25, self._publish)
            self._pics_timer.daemon = True
            self._pics_timer.start()

    def _publish(self):
        """Works out every group's lineup, sends it to the strip pages and shows/hides
        each group's OBS source. Safe to call from any thread."""
        snap = self.last_snap
        with self.cfg.lock:
            byid = {m["id"]: m for m in snap["members"]}
            pics = {m["id"]: self._pic_of(m) for m in snap["members"]}
            members = [Member(m["id"], m.get("seq", 0), m["name"], bool(m.get("is_self")))
                       for m in snap["members"]]
            lu = self.users.lineup(members, self.hidden_sources,
                                   main_others_needed=self.cfg.get("strip", "min_others"))
            lineups = {g: [dict(byid[i], name=self.users.display_name(i, byid[i]["name"]),
                                discord_name=byid[i]["name"], **pics[i]) for i in ids]
                       for g, ids in lu.groups.items()}
            looks = self.cfg.section("looks")
            looks["people"] = {pid: self.users.looks_of(pid) for pid in self.users.saved_ids()
                               if self.users.looks_of(pid)}
            group_strip = {g: dict(self.users.group_cfg(g).get("strip") or {}) for g in self.users.groups()}
            sources = {g: (self.cfg.get("obs", "source_name") if g == MAIN
                           else self.users.group_cfg(g).get("source_name", "")) for g in self.users.groups()}
            follows = {self.users.group_cfg(g).get("follow_source", "") for g in self.users.groups() if g != MAIN}
            mode = self.cfg.get("strip", "mode")
            extra = {}
            for part in self.hooks("publish", snap, members, byid, pics):
                extra.update(part or {})
            extra.setdefault("speaking", self._speaking_list())
            # per-person motion (multipliers on the Puppets settings; overrides already applied)
            extra["motion"] = {m["id"]: self._motion_of(m["id"])[0] for m in snap["members"]}
            extra["stage"] = self._stage_state()
            extra["joystick_strip"] = bool(self.venues.settings().get("joystick_strip", True))
        self.lineup = lu
        self.server.publish({"roster": {k: v for k, v in snap.items() if k != "members"},
                             "lineups": lineups, "config": self.cfg.section("strip"),
                             "group_strip": group_strip, "looks": looks, **extra})
        active = snap["in_call"] or snap["has_demo"]
        wants = {}
        for g, src in sources.items():
            if not src:
                continue
            if mode == "hide":
                vis = False
            elif mode == "show" and g == MAIN:
                vis = True
            else:
                vis = active and lu.open.get(g, False)
            wants[src] = wants.get(src, False) or vis
        self.obs.set_wants(wants)
        self.obs.set_watch(follows)

    def _migrate_v060(self):
        """v0.6.0 ships a real popsicle stick. Older stick pictures (stretched photos with white
        backgrounds) looked like white lines, so drop the old pick once; it can be picked again."""
        vs = self.venues.data["settings"]
        if not vs.get("_v060"):
            with self.cfg.lock:
                vs.pop("stick_image", None)
                for gone in ("edge_style", "stick_w", "stick_color", "turn"):
                    vs.pop(gone, None)
                vs["_v060"] = True
                self.cfg.save()

    def _migrate_v030(self):
        """v0.3.0 kept per-person looks under looks.people; they live on each person now."""
        old = self.cfg.section("looks").get("people") or {}
        if old:
            with self.cfg.lock:
                n = self.users.migrate_looks_people(old)
                self.cfg.data["looks"]["people"] = {}
                self.cfg.save()
            self.log(f"Moved {n} saved look{'s' * (n != 1)} into Users")


    # ---- media, talking, scenes, local API (core; plugins add to these through hooks) ----------------
    def _media_url(self, key, path):
        if not path or not os.path.isfile(path):
            return ""
        return f"/media/{urllib.parse.quote(key, safe='')}?v={int(os.path.getmtime(path))}"

    def _media_path(self, key):
        """Only files picked in the app can be served (see server.py): baked pictures, the sound and item
        slots, and whatever plugins offer (the media hook)."""
        if key.startswith("pic/"):
            return self.pictures.path_for(key[4:])
        with self.cfg.lock:
            kind, _, name = key.partition("/")
            if kind in ("sfx", "item", "splat") and name.isalnum():
                setting = {"sfx": f"sfx_{name}", "item": f"item_{name}_image", "splat": f"item_{name}_splat"}[kind]
                return self.venues.settings().get(setting) or None
            return self.hook_first("media", key)

    def _speaking_list(self):
        return sorted(i for i in self.speaking_raw if not self.users.mic_ignored(i))


    def _api(self, method, path, query, body):
        """/api/... on this PC: phones' calls (through the Remote plugin) and plugin pages like the designer."""
        if path.startswith("/remote/"):
            return self._remote_api(method, path, query, body)
        res = self.hook_first("local_api", method, path, query, body)
        return res if res is not None else (404, {"error": "unknown"})

    def _on_scene(self, scene):
        self.program_scene = scene
        self.log(f"Scene: {scene}")
        self.hooks("scene", scene)
        self._publish()

    def _on_speaking(self, ids):
        self.speaking_raw = set(ids)
        now = time.time()
        for i in ids:
            self.last_talk[str(i)] = now
        with self.cfg.lock:
            talk = self._speaking_list()
        self.server.publish_part("speaking", talk)


    def log(self, text):
        self.ui_q.put(("log", time.strftime("%H:%M:%S ") + text, None))

    def notify(self, title, text, kind="other"):
        """1.2.0: a normal Windows notification (corner popup + Action Center). Plugins call it too.
        Settings → App → Desktop notifications switches them off. Safe from any thread."""
        self.log(f"{title}: {text}")
        if not self.cfg.get("app", "notify"):
            return False
        tray = getattr(self, "tray", None)
        return bool(tray and tray.available and tray.notify(text, title))

    def _pump(self):
        try:
            while True:
                kind, a, b = self.ui_q.get_nowait()
                if kind in self.dots:
                    self.dots[kind].itemconfigure("d", fill=DOT.get(a, DOT["off"]))
                    self.conn_code[kind] = a
                    self.conn_state[kind] = b or a
                    self.status_var.set(b if not self.port_busy else
                                        "⚠ Another Callbox or the old Call Strip is running. Quit it from the tray, then reopen this.")
                elif kind == "log":
                    self.logbox.configure(state="normal")
                    self.logbox.insert("end", a + "\n")
                    self.logbox.see("end")
                    self.logbox.configure(state="disabled")
                elif kind == "roster":
                    self._show_roster(a)
                    self._refresh_look_targets(a)
                    self._reload_users()
                elif kind == "lineup":
                    self._show_roster(self.last_snap)
                elif kind == "pics":
                    if self.u_sel:
                        self._draw_user_preview(self.u_sel)
                elif kind == "show":
                    self._show()
                elif kind == "quit":
                    self._quit()
                    return
                elif kind == "restart":
                    self._restart()
                    return
                elif kind == "call":
                    a(*(b or ()))
                elif kind == "calm":
                    if hasattr(self, "calm_btn"):
                        self.calm_btn.configure(text="Calm mode: ON" if self.calm else "Calm mode",
                                                style="Accent.TButton" if self.calm else "TButton")
                else:
                    self.hooks("pump", kind, a, b)
        except queue.Empty:
            pass
        if self.start_hidden and self.tray.available:
            self.start_hidden = False
            self.root.withdraw()
        self.root.after(100, self._pump)

    def _show_roster(self, snap):
        """Lineup order, grouped, with banned people listed last. Each row: name, Friend toggle,
        Ban (anyone who isn't a friend, a Stage Manager, you or a test person)."""
        self.call_var.set(f"In voice: {snap['channel']}" if snap["in_call"] else "Not in voice")
        for w in self.call_rows.winfo_children():
            w.destroy()
        byid = {m["id"]: m for m in snap["members"]}
        lu = self.lineup
        groups = [(g, ids) for g, ids in (lu.groups.items() if lu else []) if ids]
        multi = len(groups) > 1 or any(g != MAIN for g, _ in groups)

        def header(text):
            tk.Label(self.call_rows, text=text, bg=FIELD, fg=DIM, font=(FONT_B, 9),
                     anchor="w").pack(fill="x", padx=8, pady=(6, 0))

        def row(uid, text, banned=False):
            m = byid.get(uid, {})
            r = tk.Frame(self.call_rows, bg=FIELD)
            r.pack(fill="x", padx=4, pady=1)
            lbl = tk.Label(r, text=text, bg=FIELD, fg=DIM if banned else FG, font=(FONT, 10), anchor="w",
                           justify="left", cursor="" if m.get("demo") else "hand2")
            btns = tk.Frame(r, bg=FIELD)
            if self.mode == "wide":       # 1.2.0: narrow windows put the buttons under the name
                lbl.pack(side="left", fill="x", expand=True, padx=(4, 0))
                btns.pack(side="right")
            else:
                lbl.pack(fill="x", padx=(4, 0))
                btns.pack(anchor="e")
            self.wrap(lbl, 180 if self.mode == "wide" else 12)
            for w in (r, lbl):
                w.bind("<Button-3>", lambda e, uid=uid: self._call_menu(e, uid))
            if not m.get("demo"):
                lbl.bind("<Double-Button-1>", lambda _e, uid=uid: self.open_person(uid))
            if m.get("is_self"):
                return
            if banned:
                ttk.Button(btns, text="Unban", style="Small.TButton",
                           command=lambda: self._edit_user(uid, blocked=False)).pack(side="right", padx=2)
                return
            role = self.users.role_of(uid)
            if role == "sm":
                tk.Label(btns, text="★ SM", bg=FIELD, fg=T["gold"], font=(FONT_B, 9)).pack(side="right", padx=6)
            else:
                fr = role == "friend"
                ttk.Button(btns, text="★ Friend" if fr else "☆ Friend", style="Small.TButton",
                           command=lambda: self._edit_user(uid, role="" if fr else "friend")).pack(side="right", padx=2)
            if not self.users.is_friend(uid):
                ttk.Button(btns, text="Ban from Callbox", style="Ban.TButton",
                           command=lambda: self._ban(uid)).pack(side="right", padx=2)

        for g, ids in groups:
            if multi:
                header(f"{g}" + ("" if lu.open.get(g) else "  (closed)"))
            for i, uid in enumerate(ids, 1):
                m = byid.get(uid, {})
                tag = "  (you)" if m.get("is_self") else ("  (test)" if m.get("demo") else "")
                tag += f"  · P{self.users.priority_of(uid, bool(m.get('is_self')))}"
                if m.get("deafened"):
                    tag += "  · deafened"
                elif m.get("muted"):
                    tag += "  · muted"
                if lu and uid in lu.fell_back:
                    tag += f"  · from {self.users.group_of(uid)}"
                row(uid, f"{i}. {self.users.display_name(uid, m.get('name', ''))}{tag}")
        banned = [m for m in snap["members"] if self.users.is_blocked(m["id"])]
        if banned:
            header("Banned")
            for m in banned:
                row(m["id"], f"✕ {self.users.display_name(m['id'], m['name'])}", banned=True)
        on_surface(self.call_rows, "Field.")   # rounded buttons that blend into the list rows

    def _ban(self, uid):
        """One click: off the strip and venues (after the ban hammer lands). Unban from the Banned list
        or the Users tab."""
        with self.cfg.lock:
            nm = self._discord_name(uid)
            if nm:
                self.users.update_person(uid, name=nm)
        me = self.last_snap.get("self_id")
        self.ban_person(uid, self._name(me) if me else "Host")

    def _start_server(self):
        """After a restart the old copy may still be letting go of the port: keep trying for a bit."""
        tries = 40 if "--restarted" in sys.argv else 1
        for i in range(tries):
            try:
                self.server.start()
                return
            except OSError:
                if i == tries - 1:
                    raise
                time.sleep(0.25)

    SHUTDOWN_SECONDS = 5

    def _shutdown(self):
        """Saves, hides the window, then stops every part on a worker thread. A part that hangs can't
        freeze the app (1.1.2): after SHUTDOWN_SECONDS we give up on it, note it in
        data/shutdown.log, and the process exits anyway (see _quit / _restart)."""
        self.root.focus_set()     # commit a field being edited
        self._remember_window(save=False)
        try:
            self.root.update_idletasks()
            self.cfg.save()
        except Exception:
            pass
        try:
            self.root.withdraw()   # gone from the screen right away, even if a part is slow to stop
            self.root.update()
        except Exception:
            pass
        steps = [("plugins", lambda: self.hooks("shutdown")), ("tray", self.tray.stop)]
        steps += [(name, part.stop) for name, part in
                  (("discord", self.discord), ("obs", self.obs), ("pages server", self.server))]
        doing = {"now": None}

        def work():
            for name, fn in steps:
                doing["now"] = name
                try:
                    fn()
                except Exception:
                    pass
            doing["now"] = None

        t = threading.Thread(target=work, daemon=True, name="shutdown")
        t.start()
        t.join(self.SHUTDOWN_SECONDS)
        if t.is_alive():
            try:
                from .paths import data
                with open(data("shutdown.log"), "a", encoding="utf-8") as f:
                    f.write(f"{time.strftime('%Y-%m-%d %H:%M:%S')}  stuck stopping: {doing['now']}\n")
            except Exception:
                pass

    def _quit(self):
        self._shutdown()
        try:
            self.root.destroy()
        finally:
            os._exit(0)    # don't let a stuck thread keep a hidden copy (and its ports) alive

    def _restart(self):
        """Tray → Restart (or App tab): close everything cleanly, then start a fresh copy that comes back
        the way this one was (window open, or just in the tray)."""
        hidden = self.root.state() in ("withdrawn", "iconic")
        self.log("Restarting…")
        self._shutdown()
        try:
            shell.relaunch(tray=hidden)
        except Exception as e:
            from tkinter import messagebox
            messagebox.showerror("Callbox", f"Couldn't restart: {e}\nOpen Callbox again from its shortcut.")
        try:
            self.root.destroy()
        finally:
            os._exit(0)    # frees every port at once; the new copy waits for them

    def run(self):
        self.root.mainloop()


def make_app():
    """Core + the mixins of every plugin that's on, as one class."""
    from . import migrate
    try:
        moved = migrate.first_run()
    except Exception as e:                        # never block startup over this
        moved = f"Copying the old apps' setup failed: {e}"
    from .config import Config as _C
    wanted = (_C().data.get("app", {}) or {}).get("plugins", {}) or {}
    found = pluginmod.discover()
    on, why = pluginmod.resolve(found, wanted)
    cls = type("App", tuple(p.mixin for p in on) + (Core,), {})
    cls.plugins_all, cls.plugins_on, cls.plugins_off_why = found, on, why
    app = cls()
    if moved:
        app.log(moved)
    return app


def main():
    make_app().run()

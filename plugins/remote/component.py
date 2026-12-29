"""The Remote plugin's main part (was the Cam Remote app): people in your call open a link or scan a QR
and get a phone page with effect buttons, their puppet, seats and fun stuff. Lives in Callbox's
Remote tab; Callbox owns the window, tray and log."""
import os
import queue
import socket
import subprocess
import sys
import threading
import time
import tkinter as tk
import webbrowser
from tkinter import filedialog, simpledialog, ttk

from .cr import config, qr, sounds, tunnel
from .cr.ui_extra import LookEditor
from .cr.actions import Actions
from .cr.auth import Auth
from .cr.obs_link import OBSLink
from .cr.overlay import OverlayServer
from .cr.server import RemoteServer
from callbox.theme import T
from callbox.ui_shell import Flow, S, Store, TILE, shown

# Callbox's theme instead of Cam Remote's own colors
BG, CARD, EDGE, AMBER, TEXT, DIM = T["field"], T["panel"], T["border"], T["accent"], T["fg"], T["dim"]
PANEL = T["panel"]
GOOD, BAD = "#4cd47a", T["danger"]
UI_FONT, MONO = T["font"], T["font_mono"]


def human(n):
    for u in ("B", "KB", "MB", "GB"):
        if n < 1024:
            return f"{n:.0f} {u}" if u == "B" else f"{n:.1f} {u}"
        n /= 1024
    return f"{n:.1f} TB"


def lan_ip():
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.connect(("8.8.8.8", 80))
        ip = s.getsockname()[0]
        s.close()
        return ip
    except Exception:
        return "127.0.0.1"


class RemoteComponent:
    def __init__(self, host):
        """host: the Callbox app (window, UI queue, log). 1.2.0: the UI is built section by section
        (build_live, build_fx, build_activity, build_login, build_promo, build_alerts, tile, person_section)."""
        self.host = host
        self.root = host.root
        self.cfg = config.load_config()
        self.live = False
        self.link = ""
        self.qr_visible = False
        self._qr_timer = None
        self._last_vcam = False

        self.obs = OBSLink(self.cfg, self.log, lambda: self.post(self.sync_state))
        self.actions = Actions(self.obs, self.log)
        self.auth = Auth(self.cfg, self.log, lambda: config.save_config(self.cfg))
        self.auth.listeners.append(lambda: self.post(self.refresh_people))
        self.server = RemoteServer(self.cfg, self.actions, self.log, self.on_remote_press, auth=self.auth,
                                   on_join=self.on_remote_join)
        self.auth.on_join = self.on_remote_join
        self.tunnel = tunnel.Tunnel(self.log)
        self.overlay = OverlayServer(self.cfg, self.log)
        self.overlay.on_prompt = lambda text: self.post(self.venue_prompt, text)
        self._next_promo = 0

        self.reload_effects()
        self.blank_qr()
        sounds.make_default_chime()

    def start(self):
        """After Callbox's own servers are up."""
        self.server.is_calm = lambda: bool(getattr(self.host, "calm", False))
        self.overlay.start()
        self.obs.start()
        self.root.after(1000, self.promo_tick)

    # ================================================================ plumbing
    def post(self, fn, *a):
        """Run fn on the UI thread (through Callbox's UI queue)."""
        self.host.ui_q.put(("call", fn, a))

    def bg(self, fn, *a):
        def run():
            try:
                fn(*a)
            except Exception as e:
                self.log(f"Error: {e}")
        threading.Thread(target=run, daemon=True).start()

    def log(self, msg):
        stamp = time.strftime("%H:%M:%S")
        self.post(self._log_ui, f"[{stamp}] {msg}\n")
        self.host.log(f"Remote: {msg}")

    def _log_ui(self, line):
        if not hasattr(self, "logbox"):
            return
        self.logbox.configure(state="normal")
        self.logbox.insert("end", line)
        self.logbox.see("end")
        self.logbox.configure(state="disabled")

    # ================================================================ UI (1.2.0: sections of the Remote tab)
    def build_live(self, s):
        """Remote → Live: status chips, the link, Go Live / Stop, QR, New link, Open in Chrome, Check setup."""
        h, r = self.host, s.body
        chips = Flow(r, bg=PANEL)
        chips.pack(fill="x", pady=(2, 8))
        self.chip_obs = self._chip(chips, "OBS")
        self.chip_cam = self._chip(chips, "Virtual Cam")
        self.chip_live = self._chip(chips, "Remote")
        card = tk.Frame(r, bg=CARD, highlightbackground=EDGE, highlightthickness=1)
        card.pack(fill="x")
        self.link_card = card
        row = tk.Frame(card, bg=CARD)
        row.pack(fill="x", padx=8, pady=8)
        self.link_var = tk.StringVar(value="Remote is off")
        tk.Entry(row, textvariable=self.link_var, state="readonly", readonlybackground=CARD, fg=TEXT,
                 relief="flat", font=(MONO, 9)).pack(side="left", fill="x", expand=True, ipady=4)
        ttk.Button(row, text="Copy", style="Small.TButton", command=self.copy_link).pack(side="left", padx=(6, 0))
        # download bar (hidden until needed)
        self.dl = tk.Frame(r, bg=PANEL)
        self.dl_canvas = tk.Canvas(self.dl, height=8, bg=EDGE, highlightthickness=0)
        self.dl_canvas.pack(fill="x")
        self.dl_bar = self.dl_canvas.create_rectangle(0, 0, 0, 8, fill=AMBER, width=0)
        self.dl_text = tk.Label(self.dl, bg=PANEL, fg=DIM, font=(UI_FONT, 9))
        self.dl_text.pack(anchor="w", pady=(3, 0))
        b1 = h.flow(r)
        self.btn_live = ttk.Button(b1, text="Go Live", style="Accent.TButton", command=self.toggle_live)
        self.btn_qr = ttk.Button(b1, text="Show QR on cam", command=self.toggle_qr)
        self.btn_chrome = ttk.Button(b1, text="Open in Chrome", command=self.open_chrome)
        ttk.Button(b1, text="New link", command=self.new_link)
        ttk.Button(b1, text="Check setup", command=self.check_setup)
        h.note(r, "The remote only turns on and off when you say so: here, on Home, or from the tray icon.")
        for t, w in (("Go Live / Stop Remote", "start on off toggle"), ("Show QR on cam", "code scan"),
                     ("Open remote in Chrome", "browser link"), ("New link", "url token"),
                     ("Copy remote link", "url"), ("Check setup", "obs sources")):
            h.index_item("remote", "Live", t, "", w)
        self.refresh_chips()

    def build_fx(self, s):
        """Remote → Effects: the effect buttons from effects.json, each with Test."""
        h = self.host
        self.fx_frame = tk.Frame(s.body, bg=PANEL)
        self.fx_frame.pack(fill="x")
        fl = h.flow(s.body)
        ttk.Button(fl, text="Reload effects", command=self.reload_effects)
        ttk.Button(fl, text="Open folder", command=lambda: self.open_path(config.APP_DIR))
        h.note(s.body, "Effects live in effects.json in that folder. Reload after editing it.")
        h.index_item("remote", "Effects", "Effect buttons (Test, Reload, Open folder)", "", "effects.json")
        self.render_effects()

    def build_activity(self, s):
        """Remote → Activity: the remote's log and who signed in this session."""
        h = self.host
        self.logbox = tk.Text(s.body, bg=CARD, fg=TEXT, relief="flat", height=9, font=(MONO, 9),
                              state="disabled", wrap="word", highlightthickness=0)
        self.logbox.pack(fill="x")
        h.row_label(s.body, "Signed in this session")
        self.people_list = self._list(s.body, 4)
        self.people_list.pack(fill="x")
        fl = h.flow(s.body)
        ttk.Button(fl, text="Open their page", style="Small.TButton",
                   command=lambda: self._picked_uid() and h.open_person(self._picked_uid(), "Remote cooldowns"))
        ttk.Button(fl, text="Ban from Callbox", style="Ban.TButton", command=self.ban_selected)
        h.note(s.body, "★ = on the allowlist. Cooldown speed and the allowlist are on each person's page.")
        h.index_item("remote", "Activity", "Signed in this session", "", "who people log")
        self.people_ids = []
        self.refresh_people()

    def tile(self, body):
        """Home tile: on/off, Show QR, Copy link, Open in Chrome, how many are signed in."""
        h = self.host
        line, count = tk.StringVar(), tk.StringVar()
        h.tile_text(body, var=line)
        h.tile_text(body, var=count, dim=True)
        fl = h.flow(body, bg=TILE)
        on = ttk.Button(fl, text="Turn on", style="Accent.TButton", command=self.toggle_live)
        qrb = ttk.Button(fl, text="Show QR", style="Small.TButton", command=self.toggle_qr)
        cp = ttk.Button(fl, text="Copy link", style="Small.TButton", command=self.copy_link)
        ch = ttk.Button(fl, text="Open in Chrome", style="Small.TButton", command=self.open_chrome)

        def refresh():
            line.set(("On" + (f": {self.link}" if self.link else ", opening the link…")) if self.live else "Off")
            n = len(self.auth.seen)
            count.set(f"{n} signed in this session" if n else "Nobody signed in yet")
            on.configure(text="Turn off" if self.live else "Turn on", style="TButton" if self.live else "Accent.TButton")
            qrb.configure(text="Hide QR" if self.qr_visible else "Show QR")
            for b in (qrb, cp, ch):
                b.state(["!disabled"] if self.live and self.link else ["disabled"])
        refresh()
        self._tile_refresh = refresh
        return refresh

    def person_section(self, s):
        """A person's page → Remote: their cooldown speed and the allowlist."""
        h = self.host
        f = tk.Frame(s.body, bg=PANEL)
        f.pack(fill="x")
        tk.Label(f, text="Cooldowns for them", bg=PANEL, fg=TEXT, font=(UI_FONT, 10)).pack(side="left")
        self.power_var = tk.StringVar(value="")
        self.power_box = ttk.Combobox(f, textvariable=self.power_var, state="readonly", width=20,
                                      values=[lbl for lbl, _k in self.POWERS])
        self.power_box.pack(side="left", padx=8)
        self.power_box.bind("<<ComboboxSelected>>", lambda _e: self.set_power_selected())
        self.allow_one = tk.BooleanVar()
        ttk.Checkbutton(s.body, text="On the allowlist (★)", variable=self.allow_one,
                        command=self.toggle_allow).pack(anchor="w", pady=(6, 0))
        h.note(s.body, "The allowlist matters when Remote → Sign-in → Only allowlisted people is on.")
        h.index_item("person", "Remote", "Remote cooldown speed for one person", "instant faster slower", "power")
        h.index_item("person", "Remote", "Allowlist", "", "invite")
        return self.show_power_selected

    # ---------------------------------------------------------------- people (Activity + person page)
    def _list(self, parent, height):
        return tk.Listbox(parent, bg=BG, fg=TEXT, selectbackground=EDGE, selectforeground=TEXT,
                          relief="flat", highlightthickness=0, font=(UI_FONT, 10), height=height,
                          activestyle="none", exportselection=False)

    POWERS = (("Normal (1×)", 1.0), ("Instant (no cooldowns)", 0.0), ("Much faster (¼×)", 0.25),
              ("Faster (½×)", 0.5), ("Slower (2×)", 2.0), ("Much slower (4×)", 4.0), ("Custom…", None))

    @staticmethod
    def power_tag(k):
        if k == 1:
            return ""
        if k == 0:
            return "  ⚡instant"
        return f"  {'⚡' if k < 1 else '🐢'}{k:g}×"

    def refresh_people(self):
        if hasattr(self, "_tile_refresh"):
            self._tile_refresh()
        if not hasattr(self, "people_list"):
            return
        a = self.cfg["auth"]
        allow = a.get("allowlist") or {}
        keep = self._picked_uid()
        self.people_list.delete(0, "end")
        self.people_ids = []
        for uid, s in sorted(self.auth.seen.items(), key=lambda kv: -kv[1]["last"]):
            if self.auth.is_banned(uid):
                continue
            tag = ("  ★" if uid in allow else "") + self.power_tag(self.server.power(uid))
            presses = f"{s['presses']} press{'es' * (s['presses'] != 1)}"
            self.people_list.insert("end", f"  {s['name']}{tag}  ·  {presses}  ·  "
                                           f"{time.strftime('%H:%M', time.localtime(s['last']))}")
            self.people_ids.append(uid)
        if keep in self.people_ids:
            self.people_list.selection_set(self.people_ids.index(keep))

    def _picked_uid(self):
        if not hasattr(self, "people_list"):
            return None
        sel = self.people_list.curselection()
        return self.people_ids[sel[0]] if sel and sel[0] < len(self.people_ids) else None

    def ban_selected(self):
        """One ban (1.2.0): the remote's Block and Callbox's Ban are the same thing now."""
        uid = self._picked_uid()
        if uid:
            name = self.auth.seen.get(uid, {}).get("name", "")
            if name:
                with self.host.cfg.lock:
                    self.host.users.remember_name(uid, name, "")
            self.host._ban(uid)
            self.post(self.refresh_people)

    def show_power_selected(self):
        uid = self.host.person_uid
        if not uid or not hasattr(self, "power_var"):
            return
        k = self.server.power(uid)
        self.power_var.set(next((l for l, v in self.POWERS if v == k), f"Custom ({k:g}×)"))
        self.allow_one.set(uid in (self.cfg["auth"].get("allowlist") or {}))

    def set_power_selected(self):
        uid = self.host.person_uid
        if not uid:
            return
        k = dict(self.POWERS).get(self.power_var.get())
        if self.power_var.get().startswith("Custom"):
            k = simpledialog.askfloat("Custom cooldowns",
                                      "Cooldown multiplier for this person\n(0 = instant, 0.5 = twice as fast, 2 = twice as slow):",
                                      parent=self.root, minvalue=0, maxvalue=20,
                                      initialvalue=self.server.power(uid))
            if k is None:
                return self.show_power_selected()
        powers = self.cfg["auth"].setdefault("powers", {})
        name = self.host._name(uid)
        if k == 1:
            powers.pop(uid, None)
        else:
            powers[uid] = {"name": name, "cooldown": k}
        config.save_config(self.cfg)
        self.log(f"{name}: cooldowns {'normal' if k == 1 else ('instant' if k == 0 else f'{k:g}×')}")
        self.refresh_people()
        self.show_power_selected()

    def toggle_allow(self):
        uid = self.host.person_uid
        if not uid:
            return
        allow = self.cfg["auth"].setdefault("allowlist", {})
        if self.allow_one.get():
            allow[uid] = self.host._name(uid)
            self.log(f"Allowlisted {allow[uid]}")
        else:
            allow.pop(uid, None)
        config.save_config(self.cfg)
        self.refresh_people()

    # ---------------------------------------------------------------- sign-in section
    def _rstore(self, sec, after=None):
        """Settings in the remote's part of config.json (cfg[sec]) for setting cards."""
        def put(key, val, final):
            if key == "bounce_url" and val and not val.endswith("/"):
                val += "/"
            self.cfg[sec][key] = val
            config.save_config(self.cfg)
            if after:
                after(key)
        return Store("remote:" + sec, lambda k: self.cfg[sec].get(k), put,
                     lambda k: config.DEFAULTS[sec].get(k))

    LOGIN_FIELDS = (
        S("bounce_url", "Bounce page", "str", "The address of your bounce page (GitHub Pages)",
          tip="Discord sends people back to this page after they sign in, and it sends them on to your remote. "
              "Add the same address in the Developer Portal → OAuth2 → Redirects.", words="redirect login"),
        S("min_account_age_days", "Min account age", "int", "Stops brand-new alt accounts. 0 = off",
          rng=(0, 90), fmt=(lambda v: f"{v:g} days"), words="alt"),
        S("allowlist_only", "Only allowlisted people", "bool", "Invite-only: people with ★ on their page",
          words="invite"),
    )

    def build_login(self, s):
        """Remote → Sign-in. Discord sign-in is always on; the app's ID/secret are in Settings → Discord."""
        h = self.host
        self.login_status = tk.Label(s.body, bg=PANEL, fg=AMBER, font=(UI_FONT, 10, "bold"), anchor="w",
                                     justify="left")
        self.login_status.pack(fill="x", pady=(2, 4))
        h.wrap(self.login_status, 10)
        h.cards(s, self._rstore("auth", lambda _k: self.update_login_status()), self.LOGIN_FIELDS)
        fl = h.flow(s.body)
        ttk.Button(fl, text="Copy bounce address", command=self.copy_bounce)
        ttk.Button(fl, text="Settings → Discord", command=lambda: h.goto("settings", "Discord"))
        self.update_login_status()

    def update_login_status(self):
        if not hasattr(self, "login_status"):
            return
        if self.auth.active():
            txt, col = "Sign-in is set up: people sign in with Discord before they can use the remote.", GOOD
        else:
            txt, col = ("Sign-in isn't set up yet, so the remote can't go live. Fill in the bounce page here and the "
                        "client ID + secret in Settings → Discord."), AMBER
        self.login_status.configure(text=txt, fg=col)

    def copy_bounce(self):
        url = self.cfg["auth"].get("bounce_url")
        if url:
            self.root.clipboard_clear()
            self.root.clipboard_append(url)
            self.log("Bounce address copied. Paste it under OAuth2 → Redirects in the Developer Portal.")

    # ---------------------------------------------------------------- promo section
    PROMO_FIELDS = (
        S("enabled", "Run on a timer", "bool", "Ticker + QR pop up on their own while the remote is on"),
        S("every_minutes", "Every", "float", rng=(1, 60), step=1, fmt=(lambda v: f"{v:g} min")),
        S("qr_seconds", "QR stays up", "float", "0 = ticker only", rng=(0, 60), step=1, fmt=(lambda v: f"{v:g} s")),
        S("text_with_qr", "Ticker text", "str", words="promo message"),
        S("rotate_fx", "Mix in lines about puppet effects", "bool"),
        S("lean_in", "…with a puppet leaning in to show the effect", "bool", "Uses the Callbox Promo browser source"),
    )

    def build_promo(self, s):
        """Remote → Promo: the ticker across the top + the QR popping up, on a timer while the remote is on."""
        h = self.host
        h.cards(s, self._rstore("promo", self._promo_changed), self.PROMO_FIELDS)
        h.cards(s, self._rstore("qr", self._promo_changed),
                (S("caption", "Text under the QR", "str", "Blank = a plain QR", words="caption"),))
        fl = h.flow(s.body)
        ttk.Button(fl, text="Show now", style="Accent.TButton", command=self.promo)
        ttk.Button(fl, text="Ticker look…", command=self.edit_ticker_look)
        self.promo_status = tk.Label(s.body, bg=PANEL, fg=DIM, font=(UI_FONT, 9), anchor="w")
        self.promo_status.pack(fill="x", pady=(4, 0))
        h.index_item("remote", "Promo", "Ticker look", "font colors speed", "style")

    def _promo_changed(self, key):
        if key in ("enabled", "every_minutes", "rotate_fx", "lean_in") and self.live:
            self.schedule_promo()
        if key == "caption":
            self.write_qr() if self.link else self.blank_qr()

    @staticmethod
    def _fmt(v):
        return str(int(v)) if isinstance(v, float) and v.is_integer() else str(v)

    TICKER_LOOK = (("font_size_pct", "Text size (% of height)", "num", (20, 95, 1)),
                   ("font", "Font", "font", None),
                   ("font_weight", "Boldness", "num", (100, 900, 100)),
                   ("color_from", "Text color (left)", "color", None),
                   ("color_to", "Text color (right)", "color", None),
                   ("band_color", "Background color", "color", None),
                   ("band_opacity", "Background opacity", "num", (0, 1, 0.05)),
                   ("edge_lines", "Glowing edge lines", "bool", None),
                   ("mode", "Style", "choice", ("scroll", "hold")),
                   ("direction", "Scroll direction", "choice", ("left", "right")),
                   ("speed_px_per_sec", "Scroll speed (px/s)", "num", (40, 1200, 10)),
                   ("hold_seconds", "Hold time (hold style)", "num", (1, 30, 1)),
                   ("passes", "Times it goes by", "num", (1, 5, 1)))

    def _look_changed(self):
        config.save_config(self.cfg)
        self.overlay.restyle()

    def edit_ticker_look(self):
        LookEditor(self.root, "Ticker look", self.cfg["ticker"], self.TICKER_LOOK, self._look_changed,
                   on_preview=self.preview_ticker)

    def preview_ticker(self):
        self.overlay.preview()
        self.overlay.play(self.cfg["promo"]["text_with_qr"])

    def copy_ticker(self):
        self.root.clipboard_clear()
        self.root.clipboard_append(self.overlay.url("ticker"))
        self.log("Ticker address copied. Add it as a Browser source (see README).")

    def schedule_promo(self):
        mins = float(self.cfg["promo"]["every_minutes"] or 0)
        self._next_promo = time.time() + mins * 60 if (self.cfg["promo"]["enabled"] and mins > 0) else 0

    def promo_tick(self):
        if self.live and self._next_promo and time.time() >= self._next_promo:
            self.promo()
        if hasattr(self, "promo_status"):
            if not self.live:
                txt = "Waiting for the remote to go live."
            elif not self._next_promo:
                txt = "Timer is off. Use Show now."
            else:
                left = max(0, int(self._next_promo - time.time()))
                txt = f"Next one in {left // 60}:{left % 60:02d}"
            self.promo_status.configure(text=txt)
        self.root.after(1000, self.promo_tick)

    def promo(self):
        if not self.live or not self.link:
            return self.log("Go live first.")
        p = self.cfg["promo"]
        text, fx = p["text_with_qr"], None
        lines = [l for l in (p.get("fx_lines") or []) if isinstance(l, dict) and l.get("text")]
        if p.get("rotate_fx", True) and lines:
            # normal line, then each effect line in turn, then the normal one again
            self._promo_i = (getattr(self, "_promo_i", -1) + 1) % (len(lines) + 1)
            if self._promo_i:
                text, fx = lines[self._promo_i - 1]["text"], lines[self._promo_i - 1].get("fx")
        self.overlay.play(text)
        if p["qr_seconds"]:
            self.set_qr(True, auto_hide=p["qr_seconds"])
        if fx and p.get("lean_in", True):
            self.bg(lambda: self._lean_in(fx, p["qr_seconds"] or 15))
        self.schedule_promo()

    PROMO_SOURCE = "Callbox Promo"

    def _lean_in(self, fx, seconds):
        """Someone in the call, wearing the effect, leans in from off-screen right above the QR
        (the Callbox Promo source). Waits until their picture is baked so it never pops in empty."""
        who = self.host.promo_pick()
        ex = None
        for _ in range(60):
            ex = self.host.promo_example(fx, who)
            if ex:
                break
            time.sleep(0.5)
        if not ex:
            return self.log("The promo puppet took too long to bake, skipped it this time.")
        rect, canvas = self._qr_rect()
        self._promo_n = getattr(self, "_promo_n", 0) + 1
        self.host.server.publish_part("promo", {"n": self._promo_n, "t": time.time(), "seconds": seconds,
                                                 "pics": ex, "qr": rect, "canvas": canvas})

    def _qr_rect(self):
        """Where the QR sits in the scene that's live: [x, y, w, h] in canvas pixels, and the canvas size."""
        if not self.obs.connected:
            return None, None
        try:
            vs = self.obs.raw("GetVideoSettings", {})
            canvas = [vs.get("baseWidth", 1920), vs.get("baseHeight", 1080)]
            scene = self.obs.raw("GetCurrentProgramScene", {}).get("currentProgramSceneName")
            sid = self.obs.raw("GetSceneItemId", {"sceneName": scene, "sourceName": self.cfg["qr"]["source_name"]})["sceneItemId"]
            t = self.obs.raw("GetSceneItemTransform", {"sceneName": scene, "sceneItemId": sid})["sceneItemTransform"]
            return [t["positionX"], t["positionY"], t["width"], t["height"]], canvas
        except Exception:
            return None, None

    def _ensure_promo_source(self):
        """One canvas-size browser source for the promo puppet, in every scene that has the QR, just above it."""
        qr_name = self.cfg["qr"]["source_name"]
        try:
            vs = self.obs.raw("GetVideoSettings", {})
            w, h = vs.get("baseWidth", 1920), vs.get("baseHeight", 1080)
            port = self.host.cfg.get("strip", "port")
            have = {i["inputName"] for i in self.obs.raw("GetInputList", {}).get("inputs", [])}
            for sc in self.obs.raw("GetSceneList", {}).get("scenes", []):
                name = sc["sceneName"]
                items = self.obs.raw("GetSceneItemList", {"sceneName": name}).get("sceneItems", [])
                qr = next((i for i in items if i["sourceName"] == qr_name), None)
                if not qr or any(i["sourceName"] == self.PROMO_SOURCE for i in items):
                    continue
                if self.PROMO_SOURCE not in have:
                    r = self.obs.raw("CreateInput", {"sceneName": name, "inputName": self.PROMO_SOURCE,
                                                      "inputKind": "browser_source",
                                                      "inputSettings": {"url": f"http://127.0.0.1:{port}/promo",
                                                                        "width": w, "height": h, "shutdown": False}})
                    have.add(self.PROMO_SOURCE)
                    item = r["sceneItemId"]
                    self.log(f"Added the '{self.PROMO_SOURCE}' browser source (for the promo puppet)")
                else:
                    item = self.obs.raw("CreateSceneItem", {"sceneName": name, "sourceName": self.PROMO_SOURCE})["sceneItemId"]
                self.obs.raw("SetSceneItemIndex", {"sceneName": name, "sceneItemId": item,
                                                   "sceneItemIndex": qr["sceneItemIndex"] + 1})
        except Exception as e:
            self.log(f"Couldn't set up the promo source: {e}")

    # ---------------------------------------------------------------- alerts tab
    POPUP_LOOK = (("position", "Where on screen", "choice", ("top-left", "top-right", "bottom-left", "bottom-right")),
                  ("seconds", "Stays up (seconds)", "num", (1, 20, 1)),
                  ("max_on_screen", "Max at once", "num", (1, 8, 1)),
                  ("font_size_px", "Text size (px)", "num", (14, 80, 1)),
                  ("font", "Font", "font", None),
                  ("font_weight", "Boldness", "num", (100, 900, 100)),
                  ("name_color", "Name color", "color", None),
                  ("text_color", "Text color", "color", None),
                  ("card_color", "Card color", "color", None),
                  ("card_opacity", "Card opacity", "num", (0, 1, 0.05)),
                  ("color_from", "Side bar color (top)", "color", None),
                  ("color_to", "Side bar color (bottom)", "color", None),
                  ("show_avatars", "Show Discord avatars", "bool", None),
                  ("text_press", "Press text", "text", None),
                  ("text_join", "Join text", "text", None))

    def build_alerts(self, s):
        """Remote → Alerts: sounds on this PC and popups on cam."""
        h = self.host
        st = self._rstore("alerts")

        def sound_box(key):
            def build(parent):
                f = tk.Frame(parent, bg=PANEL)
                v = tk.StringVar(value=self.cfg["alerts"].get(key, ""))
                e = ttk.Entry(f, textvariable=v, width=18)
                e.pack(side="left", fill="x", expand=True)
                for ev in ("<FocusOut>", "<Return>"):
                    e.bind(ev, lambda _e: self.save_alert(key, v.get().strip()))

                def browse():
                    pth = filedialog.askopenfilename(parent=self.root, title="Pick a .wav sound",
                                                     initialdir=config.path("sounds"), filetypes=[("WAV sound", "*.wav")])
                    if pth:
                        v.set(pth)
                        self.save_alert(key, pth)
                ttk.Button(f, text="…", width=3, command=browse).pack(side="left", padx=(4, 0))
                ttk.Button(f, text="Test", style="Small.TButton",
                           command=lambda: sounds.play(v.get().strip(), self.cfg["alerts"]["volume"], self.log)
                           ).pack(side="left", padx=(4, 0))
                return f
            return build
        h.cards(s, st, (
            S("join_sound", "Sound when someone joins the remote", "bool", "Plays on this PC only"),
            S("join_sound_file", "Join sound", "custom", ".wav file", build=sound_box("join_sound_file")),
            S("press_sound", "Sound when someone presses a button", "bool"),
            S("press_sound_file", "Press sound", "custom", ".wav file", build=sound_box("press_sound_file")),
            S("volume", "Volume", "int", rng=(5, 100), fmt=(lambda v: f"{v:g}%")),
            S("popup_presses", "On-cam popup when someone presses a button", "bool", "Remote Popups source"),
            S("popup_joins", "On-cam popup when someone joins the remote", "bool", "Remote Popups source"),
        ))
        fl = h.flow(s.body)
        ttk.Button(fl, text="Test popup", style="Accent.TButton", command=self.test_popup)
        ttk.Button(fl, text="Popup look…", command=self.edit_popup_look)
        h.index_item("remote", "Alerts", "Popup look", "position font colors", "style")

    def save_alert(self, key, val):
        if self.cfg["alerts"].get(key) == val:
            return
        self.cfg["alerts"][key] = val
        config.save_config(self.cfg)

    def edit_popup_look(self):
        LookEditor(self.root, "Popup look", self.cfg["popups"], self.POPUP_LOOK, self._look_changed,
                   on_preview=self.test_popup)

    def copy_popups(self):
        self.root.clipboard_clear()
        self.root.clipboard_append(self.overlay.url("popups"))
        self.log("Popup address copied. Add it as a Browser source the size of your canvas (see README).")

    def _popup_text(self, template, eff=None):
        t = template
        if eff:
            t = t.replace("{icon}", eff.get("icon", "")).replace("{effect}", eff.get("label", ""))
        return " ".join(t.split())

    def test_popup(self):
        self.overlay.preview()
        eff = next(iter(self.actions.effects.values()), {"icon": "✨", "label": "Test Effect"})
        self.overlay.push_event("press", "Someone", self._popup_text(self.cfg["popups"]["text_press"], eff),
                                "https://cdn.discordapp.com/embed/avatars/0.png")

    def on_remote_join(self, user):
        self.post(self._joined, user)

    def _joined(self, user):
        al, pp = self.cfg["alerts"], self.cfg["popups"]
        if user is None:            # sign-in is always on (1.2.0), so there's always someone
            return
        if al["join_sound"]:
            sounds.play(al["join_sound_file"], al["volume"], self.log)
        if al["popup_joins"]:
            self.overlay.push_event("join", user["name"], self._popup_text(pp["text_join"]), self.auth.avatar_url(user))

    def on_remote_press(self, effect_id, _key, user):
        self.post(self._pressed, effect_id, user)

    def _pressed(self, effect_id, user):
        al, pp = self.cfg["alerts"], self.cfg["popups"]
        if al["press_sound"] and al["press_sound_file"]:
            sounds.play(al["press_sound_file"], al["volume"], self.log)
        if al["popup_presses"] and user:
            eff = self.actions.effects.get(effect_id, {})
            self.overlay.push_event("press", user["name"], self._popup_text(pp["text_press"], eff),
                                    self.auth.avatar_url(user))

    def _chip(self, parent, name):
        f = tk.Frame(parent, bg=CARD, highlightbackground=EDGE, highlightthickness=1)
        dot = tk.Label(f, text="●", bg=CARD, fg=DIM, font=(UI_FONT, 10))
        dot.pack(side="left", padx=(8, 2), pady=3)
        tk.Label(f, text=name, bg=CARD, fg=TEXT, font=(UI_FONT, 9)).pack(side="left", padx=(0, 9))
        return dot

    def refresh_chips(self):
        if hasattr(self, "chip_obs"):
            self.chip_obs.configure(fg=GOOD if self.obs.connected else BAD)
            self.chip_cam.configure(fg=GOOD if self.obs.vcam_active else DIM)
            self.chip_live.configure(fg=AMBER if self.live else DIM)
            self.btn_live.configure(text="Stop Remote" if self.live else "Go Live",
                                    style="TButton" if self.live else "Accent.TButton")
            self.btn_qr.configure(text="Hide QR" if self.qr_visible else "Show QR on cam")
            self.btn_chrome.state(["!disabled"] if self.live and self.link else ["disabled"])
        if hasattr(self, "_tile_refresh"):
            self._tile_refresh()
        tray = getattr(self.host, "tray", None)
        if tray:
            tray.update_menu()

    def open_chrome(self):
        """The current link in Chrome (or the default browser if Chrome isn't installed)."""
        if not (self.live and self.link):
            return self.log("Turn the remote on first.")
        from callbox.shell import open_in_chrome
        open_in_chrome(self.link)

    def render_effects(self):
        if not hasattr(self, "fx_frame"):
            return
        for w in self.fx_frame.winfo_children():
            w.destroy()
        for e in self.actions.effects.values():
            row = tk.Frame(self.fx_frame, bg=CARD, highlightbackground=EDGE, highlightthickness=1)
            row.pack(fill="x", pady=2)
            tag = "" if e["remote"] else "  (app only)"
            col = TEXT if e["enabled"] else DIM
            ttk.Button(row, text="Test", style="Small.TButton",
                       command=lambda i=e["id"]: self.actions.run_effect(i, "you")).pack(side="right", padx=6, pady=3)
            lbl = tk.Label(row, text=f"{e['icon']}  {e['label']}{tag}   {e['cooldown']}s", bg=CARD, fg=col,
                           font=(UI_FONT, 10), anchor="w", justify="left")
            lbl.pack(side="left", fill="x", expand=True, padx=10, pady=5)
            row.bind("<Configure>", lambda ev, l=lbl: shown(l) and l.configure(wraplength=max(120, ev.width - 90)))

    # ================================================================ state
    def sync_state(self):
        if self.obs.connected and not getattr(self, "_qr_pointed", False):
            self._qr_pointed = True
            self.bg(self._point_qr_source)
        elif not self.obs.connected:
            self._qr_pointed = False
        # 1.2.0: the remote is manual only. The virtual cam no longer starts it, and nothing stops it on its
        # own (not the virtual cam stopping, not OBS closing): only you, or quitting Callbox.
        self._last_vcam = self.obs.connected and self.obs.vcam_active
        self.refresh_chips()

    def _point_qr_source(self):
        """Callbox keeps qr.png in its own data folder. If OBS's QR image source still points somewhere
        else (like the old Cam Remote folder), point it here."""
        name = self.cfg["qr"]["source_name"]
        try:
            cur = self.obs.raw("GetInputSettings", {"inputName": name}).get("inputSettings", {}).get("file", "")
        except Exception:
            return
        self._ensure_promo_source()
        if os.path.normcase(os.path.abspath(cur or "")) != os.path.normcase(os.path.abspath(qr.QR_PNG)):
            try:
                self.obs.raw("SetInputSettings", {"inputName": name, "inputSettings": {"file": qr.QR_PNG}})
                self.log(f"Pointed OBS's '{name}' at Callbox's qr.png")
            except Exception as e:
                self.log(f"Couldn't point '{name}' at qr.png: {e}")

    def toggle_live(self):
        if self.live:
            self.stop_live("stopped by you")
        else:
            self.go_live()

    def go_live(self):
        if self.live:
            return
        if not self.auth.active():
            self.log("Set up Discord sign-in first (Remote → Sign-in and Settings → Discord). "
                     "The remote always needs it.")
            self.host.notify("Remote didn't start", "Discord sign-in isn't set up yet.")
            return
        if self.host.cfg.get("discord", "remote_redirect") == "needed":
            return self.ask_redirect()
        self.live = True
        self.refresh_chips()
        if self.cfg["remote"]["new_link_each_session"]:
            self.server.new_token()
        self.bg(self._go_live_worker)

    def ask_redirect(self):
        """Before the first Go Live with a new Discord app: its Redirects list needs the sign-in page's address."""
        w = getattr(self, "_redirect_win", None)
        if w is not None and w.winfo_exists():
            return w.lift()
        from callbox.ui_setup import oauth_page
        url = self.cfg["auth"]["bounce_url"]
        self._redirect_win = w = tk.Toplevel(self.root)
        w.title("One more thing for the remote")
        w.configure(bg=PANEL, padx=20, pady=16)
        w.resizable(False, False)
        if self.root.state() == "normal":
            w.transient(self.root)
            w.geometry(f"+{self.root.winfo_rootx() + 20}+{self.root.winfo_rooty() + 60}")

        def line(text, **k):
            tk.Label(w, text=text, bg=PANEL, fg=k.get("fg", TEXT), font=(UI_FONT, 10), justify="left",
                     wraplength=400).pack(anchor="w", pady=(0, 8))
        line("People sign in with Discord to use the remote, so your Discord app needs this address too. "
             "You only do this once.")
        line("On its OAuth2 page, add this under Redirects (next to the one that's there), then press Save Changes.")
        r = tk.Frame(w, bg=BG, padx=8, pady=4)
        r.pack(fill="x", pady=(0, 10))
        copy = ttk.Button(r, text="Copy", style="Small.TButton")
        copy.configure(command=lambda: (self.host._copy(url), copy.configure(text="Copied")))
        copy.pack(side="right")
        tk.Label(r, text=url, bg=BG, fg=TEXT, font=(MONO, 9)).pack(side="left", padx=(0, 8))

        def done():
            self.host.cfg.update("discord", remote_redirect="done")
            w.destroy()
            self.go_live()
        fl = tk.Frame(w, bg=PANEL)
        fl.pack(fill="x")
        ttk.Button(fl, text="Open its OAuth2 page",
                   command=lambda: webbrowser.open(oauth_page(self.cfg["auth"]["client_id"]))).pack(side="left")
        ttk.Button(fl, text="It's added, go live", style="Accent.TButton", command=done).pack(side="right")
        w.lift()

    def _go_live_worker(self):
        port = int(self.cfg["server"]["port"])
        if self.cfg["tunnel"]["mode"] == "lan":
            self.server.start()
            self.server.accepting = True
            self.post(self.set_link, f"http://{lan_ip()}:{port}{self.server.base_path}")
            return
        if not tunnel.installed():
            self.log("First run: downloading cloudflared (one time)…")
            self.post(lambda: self.dl.pack(fill="x", padx=16, pady=(8, 0), after=self.link_card))
            try:
                tunnel.download(lambda d, t, s, l: self.post(self.show_dl, d, t, s, l))
            except Exception as e:
                self.log(f"Download failed: {e}")
                self.host.notify("Remote didn't start", f"Downloading cloudflared failed: {e}")
                self.post(self.stop_live, "download failed")
                return
            finally:
                self.post(self.dl.pack_forget)
        self.server.start()
        self.server.accepting = True
        self.log("Opening tunnel…")
        self.tunnel.start(port, lambda url: self.post(self.set_link, url + self.server.base_path))

    def show_dl(self, done, total, speed, left):
        w = self.dl_canvas.winfo_width()
        frac = done / total if total else 0
        self.dl_canvas.coords(self.dl_bar, 0, 0, w * frac, 8)
        tot = human(total) if total else "?"
        self.dl_text.configure(text=f"{human(done)} / {tot}   ·   {human(speed)}/s   ·   {left:.0f}s left")

    def set_link(self, url):
        if not self.live:
            return
        self.link = url
        self.link_var.set(url)
        self.write_qr()
        self.overlay.set_live(True)
        self.schedule_promo()
        self.log("Remote is live.")
        if self.root.state() != "normal":
            self.host.notify("Remote is on", "The link is ready. Right-click the tray icon to open it in Chrome.")
        self.refresh_chips()
        secs = self.cfg["qr"]["auto_show_seconds"]
        if secs:
            self.set_qr(True, auto_hide=secs)

    def stop_live(self, why=""):
        if not self.live:
            return
        self.live = False
        self.server.accepting = False
        self.link = ""
        self.link_var.set("Remote is off")
        self.bg(self.tunnel.stop)
        self.bg(self.server.stop)
        self.overlay.set_live(False)
        self._next_promo = 0
        self.blank_qr()
        if self.obs.connected:
            self.set_qr(False)
        self.qr_visible = False
        self.log(f"Remote off ({why})." if why else "Remote off.")
        self.refresh_chips()

    def new_link(self):
        if not self.live:
            return self.log("Go live first.")
        self.server.new_token()
        base = self.link.split("/r/")[0]
        self.set_link(base + self.server.base_path)
        self.log("New link made; the old one no longer works.")

    def venue_prompt(self, text):
        """Call Strip switched into a picked-seat venue: flash the QR with its text (only while live
        with sign-in on, since picking seats needs sign-in)."""
        if not self.live or not self.link or not self.auth.active():
            return
        text = text or "Scan here to pick your seat in the remote"
        self.overlay.play(text)
        self.set_qr(True, auto_hide=self.cfg["promo"].get("qr_seconds", 20) or 20, caption=text)
        self.log("Venue changed: showing the QR so people can pick seats.")

    # ================================================================ QR
    def write_qr(self, caption=None):
        q = self.cfg["qr"]
        qr.write(self.link, q["size_px"], q.get("caption", "") if caption is None else caption,
                 q.get("caption_font", "segoeuib.ttf"))
        self._qr_caption = caption

    def blank_qr(self):
        qr.blank(self.cfg["qr"]["size_px"], self.cfg["qr"].get("caption", ""))

    def toggle_qr(self):
        if not self.live and not self.qr_visible:
            return self.log("Go live first. There's no link to show yet.")
        self.set_qr(not self.qr_visible)

    def set_qr(self, show, auto_hide=0, caption=None):
        if show and self.link and caption != getattr(self, "_qr_caption", None):
            try:
                self.write_qr(caption)
            except Exception as e:
                self.log(f"QR: {e}")
        elif not show and getattr(self, "_qr_caption", None) is not None and self.link:
            threading.Timer(1.0, lambda: self.post(self._restore_qr)).start()
        if self._qr_timer:
            self._qr_timer.cancel()
            self._qr_timer = None
        self.qr_visible = show
        self.refresh_chips()
        name = self.cfg["qr"]["source_name"]

        def work():
            try:
                n = self.obs.set_source_visible(name, show)
                if n == 0 and show:
                    self.log(f"Add an Image source named '{name}' pointing at qr.png (see README).")
            except Exception as e:
                self.log(f"QR: {e}")
        self.bg(work)
        if show and auto_hide:
            self._qr_timer = threading.Timer(auto_hide, lambda: self.post(self.set_qr, False))
            self._qr_timer.daemon = True
            self._qr_timer.start()

    def _restore_qr(self):
        if not self.qr_visible and self.link and getattr(self, "_qr_caption", None) is not None:
            try:
                self.write_qr()
            except Exception as e:
                self.log(f"QR: {e}")

    # ================================================================ misc
    def reload_effects(self):
        try:
            self.actions.set_effects(config.load_effects())
            self.render_effects()
            self.log(f"Loaded {len(self.actions.effects)} effects.")
        except Exception as e:
            self.log(f"effects.json has a problem: {e}")

    def check_setup(self):
        if not self.obs.connected:
            return self.log("Connect OBS first.")

        def work():
            rep = self.actions.check()
            for eid, probs in rep.items():
                label = self.actions.effects[eid]["label"]
                if probs:
                    for p in probs:
                        self.log(f"⚠ {label}: {p}")
                else:
                    self.log(f"✔ {label}: ready")
            if not self.obs.items_for_source(self.cfg["qr"]["source_name"]):
                self.log(f"⚠ QR: no source named '{self.cfg['qr']['source_name']}' in any scene")
            else:
                self.log("✔ QR source found")
        self.bg(work)

    def copy_link(self):
        if self.link:
            self.root.clipboard_clear()
            self.root.clipboard_append(self.link)
            self.log("Link copied.")

    def open_path(self, p):
        if sys.platform == "win32":
            os.startfile(p)
        else:
            subprocess.Popen(["xdg-open", p])

    def stop(self):
        """Callbox is closing."""
        try:
            self.stop_live()
        except Exception:
            pass
        for part in (self.tunnel, self.server, self.overlay, self.obs):
            try:
                part.stop()
            except Exception:
                pass

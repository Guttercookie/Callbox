"""The setup window: walks someone through making their own Discord app and hooking up OBS.
It never looks at anything (files, the clipboard) by itself. Each Auto or Paste button does its one thing, when
pressed, and the text next to it says what that is.
Opens by itself on a fresh install, and from Settings → App → Run setup again."""
import json
import re
import threading
import tkinter as tk
from tkinter import ttk
import urllib.error
import urllib.parse
import urllib.request
import webbrowser

from .obs_setup import OBS, OBSError, saved_settings
from .theme import T
from .ui_shell import Flow

BG, PANEL, FIELD, FG, DIM, ACCENT = T["bg"], T["panel"], T["field"], T["fg"], T["dim"], T["accent"]
FONT, FONT_B, FS = T["font"], T["font_bold"], T["font_size"]
GOOD, WARN = "#4cd47a", T["gold"]
PORTAL = "https://discord.com/developers/applications"
TOKEN_URL = "https://discord.com/api/v10/oauth2/token"


def oauth_page(cid):
    """The app's own OAuth2 page, or the list of apps if there's no usable ID yet."""
    cid = (cid or "").strip()
    return f"{PORTAL}/{cid}/oauth2" if re.fullmatch(r"\d{17,20}", cid) else PORTAL


def check_app(cid, secret, redirect="http://localhost"):
    """Does this client ID go with this secret? Returns (ok, message). It asks Discord to swap a made-up
    code: a wrong secret is refused as 'invalid_client', a right one gets as far as 'that code is no good'.
    Nothing is signed in or changed."""
    cid, secret = cid.strip(), secret.strip()
    if not re.fullmatch(r"\d{17,20}", cid):
        return False, "The Application ID is a long number (17 to 20 digits). Copy it from the app's General Information page."
    if len(secret) < 20:
        return False, "That's too short for a client secret. On the OAuth2 page press Reset Secret, then Copy."
    body = urllib.parse.urlencode({"grant_type": "authorization_code", "code": "setup-check", "client_id": cid,
                                   "client_secret": secret, "redirect_uri": redirect}).encode()
    req = urllib.request.Request(TOKEN_URL, data=body, headers={
        "Content-Type": "application/x-www-form-urlencoded", "User-Agent": "Callbox (local tool)"})
    try:
        with urllib.request.urlopen(req, timeout=15):
            return True, "That's a match."
    except urllib.error.HTTPError as e:
        try:
            err = json.loads(e.read()).get("error")
        except (ValueError, OSError, AttributeError):
            err = ""
        if err == "invalid_grant":
            return True, "That's a match."
        if err == "invalid_client" or e.code == 401:
            return False, "Discord says the ID and secret don't go together. Copy both again (Reset Secret makes a new one)."
        return False, f"Discord answered {e.code}. Try again in a minute."
    except OSError as e:
        return False, f"Couldn't reach Discord ({getattr(e, 'reason', e)})."


class SetupUI:
    """Mixed into the app: decides when the setup window opens."""

    def _setup_started(self):
        if self.cfg.get("app", "setup_done"):
            return
        if self.cfg.get("discord", "client_id"):           # someone who's been using it already
            self.cfg.update("app", setup_done=True)
            return
        self.root.after(600, self.open_setup)

    def open_setup(self):
        w = getattr(self, "_setup_win", None)
        if w is not None and w.alive():
            return w.w.lift()
        self._setup_win = SetupWindow(self)

    def _obs_add_list(self):
        """Sources the setup window can add: the strip, then whatever each plugin offers."""
        base = f"http://127.0.0.1:{self.cfg.get('strip', 'port')}"
        out = [{"name": self.cfg.get("obs", "source_name") or "Call Strip", "url": base + "/", "place": "bottom",
                "height": int(self.cfg.get("strip", "max_size")) + 60, "on": True,
                "why": "Everyone in the call, along the bottom."}]
        for part in self.hooks("obs_add", base):
            out += list(part or [])
        return out


class SetupWindow:
    def __init__(self, app):
        self.app = app
        self.w = w = tk.Toplevel(app.root)
        w.title("Set up Callbox")
        w.configure(bg=PANEL)
        w.minsize(420, 520)
        h = min(690, w.winfo_screenheight() - 120)
        x = max(0, min(app.root.winfo_rootx() + 20, w.winfo_screenwidth() - 540))
        w.geometry(f"520x{h}+{x}+{max(20, min(app.root.winfo_rooty(), w.winfo_screenheight() - h - 60))}")
        w.transient(app.root)
        w.protocol("WM_DELETE_WINDOW", self.finish)
        self.steps = [self.welcome, self.discord_app, self.discord_link, self.obs, self.done]
        self.i = 0
        foot = tk.Frame(w, bg=PANEL, padx=20, pady=14)
        foot.pack(side="bottom", fill="x")
        self.dots = tk.Label(foot, bg=PANEL, fg=DIM, font=(FONT, FS - 1))
        self.dots.pack(side="left")
        self.next_b = ttk.Button(foot, style="Accent.TButton", command=lambda: self.go(1))
        self.next_b.pack(side="right")
        self.back_b = ttk.Button(foot, text="Back", command=lambda: self.go(-1))
        self.back_b.pack(side="right", padx=8)
        holder = tk.Frame(w, bg=PANEL)
        holder.pack(fill="both", expand=True)
        self.cv = tk.Canvas(holder, bg=PANEL, highlightthickness=0)
        sb = ttk.Scrollbar(holder, orient="vertical", command=self.cv.yview)
        self.cv.configure(yscrollcommand=sb.set)
        sb.pack(side="right", fill="y")
        self.cv.pack(side="left", fill="both", expand=True)
        self.body = tk.Frame(self.cv, bg=PANEL, padx=20, pady=16)
        win = self.cv.create_window(0, 0, window=self.body, anchor="nw")
        self.cv.bind("<Configure>", lambda e: self.cv.itemconfigure(win, width=e.width))
        self.body.bind("<Configure>", lambda e: self.cv.configure(scrollregion=(0, 0, e.width, e.height)))
        w.bind("<MouseWheel>", lambda e: self.cv.yview_scroll(-1 if e.delta > 0 else 1, "units"))
        self.job = None
        self.show()

    def alive(self):
        try:
            return bool(self.w.winfo_exists())
        except tk.TclError:
            return False

    # ---- moving between steps ---------------------------------------------------------------------------
    def go(self, d):
        self.i = max(0, self.i + d)
        if self.i >= len(self.steps):
            return self.finish()
        self.show()

    def show(self):
        if self.job:
            self.w.after_cancel(self.job)
            self.job = None
        for c in self.body.winfo_children():
            c.destroy()
        self.next_b.configure(text="Next")
        self.back_b.state(["disabled"] if self.i == 0 else ["!disabled"])
        self.dots.configure(text=f"Step {self.i + 1} of {len(self.steps)}")
        self.steps[self.i]()
        self.cv.yview_moveto(0)

    def finish(self):
        self.app.cfg.update("app", setup_done=True)
        if self.job:
            self.w.after_cancel(self.job)
        self.w.destroy()

    # ---- pieces -----------------------------------------------------------------------------------------------
    def title(self, text):
        tk.Label(self.body, text=text, bg=PANEL, fg=FG, font=(FONT_B, FS + 6), anchor="w").pack(fill="x", pady=(0, 6))

    def text(self, text, color=FG, top=4, parent=None, size=0):
        parent = parent or self.body
        lbl = tk.Label(parent, text=text, bg=parent.cget("bg"), fg=color, font=(FONT, FS + size), anchor="w", justify="left")
        lbl.pack(fill="x", pady=(top, 0))
        lbl.bind("<Configure>", lambda e: lbl.configure(wraplength=max(200, e.width - 4)))
        return lbl

    def step(self, n, text):
        r = tk.Frame(self.body, bg=PANEL)
        r.pack(fill="x", pady=(10, 0))
        tk.Label(r, text=str(n), bg=ACCENT, fg=T["accent_fg"], font=(FONT_B, FS), width=2).pack(side="left", anchor="n")
        box = tk.Frame(r, bg=PANEL)
        box.pack(side="left", fill="x", expand=True, padx=(10, 0))
        self.text(text, parent=box, top=0)
        return box

    def copy_row(self, parent, value):
        r = tk.Frame(parent, bg=FIELD, padx=8, pady=4)
        r.pack(fill="x", pady=(4, 0))
        b = ttk.Button(r, text="Copy", style="Field.TButton")
        b.configure(command=lambda: (self.app._copy(value), b.configure(text="Copied")))
        b.pack(side="right")
        tk.Label(r, text=value, bg=FIELD, fg=FG, font=(T["font_mono"], FS - 1), anchor="w").pack(side="left")

    def entry(self, parent, label, sec, key, secret=False, paste=True):
        tk.Label(parent, text=label, bg=PANEL, fg=DIM, font=(FONT, FS - 1), anchor="w").pack(fill="x", pady=(6, 2))
        var = tk.StringVar(value=str(self.app.cfg.get(sec, key) or ""))
        r = tk.Frame(parent, bg=PANEL)
        r.pack(fill="x")
        if paste:
            ttk.Button(r, text="Paste", command=lambda: self.paste(var)).pack(side="right", padx=(6, 0))
        ttk.Entry(r, textvariable=var, show="•" if secret else "").pack(side="left", fill="x", expand=True)
        return var

    def paste(self, var):
        try:
            var.set(self.w.clipboard_get().strip())
        except tk.TclError:                    # nothing copied, or not text
            pass

    def bg(self, fn, done):
        """fn() off the window's thread, then done(result) back on it (if the window's still open)."""
        def work():
            res = fn()
            self.app.ui_q.put(("call", lambda: self.alive() and done(res), ()))
        threading.Thread(target=work, daemon=True).start()

    # ---- the steps -------------------------------------------------------------------------------------------
    def welcome(self):
        self.title("Welcome to Callbox")
        self.text("Callbox puts the people in your Discord call into OBS. This sets it up in a few minutes.")
        self.text("You need:", top=14)
        self.text("•  the Discord desktop app, open and signed in (not Discord in a browser)")
        self.text("•  OBS 28 or newer, open")
        self.text("Discord only lets an app see your calls if it's your own, so the first step is making one. "
                  "It's free, and it stays private to you.", DIM, top=14)
        self.text("Callbox doesn't go looking through your PC. Where it can fill something in, there's an Auto button that "
                  "says what it reads, and you can always type it in yourself.", DIM)
        self.text("You can close this and come back: Settings → App → Run setup again.", DIM)
        self.next_b.configure(text="Start")

    def discord_app(self):
        cfg = self.app.cfg
        self.title("Make your Discord app")
        b = self.step(1, "Open the Developer Portal, press New Application and give it a name. Callbox is fine.")
        ttk.Button(b, text="Open the Developer Portal", command=lambda: webbrowser.open(PORTAL)).pack(anchor="w", pady=(4, 0))
        b = self.step(2, "On the page that opens, copy the Application ID.")
        cid = self.entry(b, "Application ID (also called Client ID)", "discord", "client_id")
        b = self.step(3, "On its OAuth2 page, add this under Redirects and press Save Changes.")
        page = ttk.Button(b, text="Open its OAuth2 page")
        page.configure(command=lambda: webbrowser.open(oauth_page(cid.get())))
        page.pack(anchor="w", pady=(4, 0))
        self.copy_row(b, cfg.get("discord", "redirect_uri"))
        b = self.step(4, "On the same page press Reset Secret and copy the secret.")
        sec = self.entry(b, "Client secret (stays on this PC)", "discord", "client_secret", secret=True)
        fl = tk.Frame(b, bg=PANEL)
        fl.pack(fill="x", pady=(8, 0))
        btn = ttk.Button(fl, text="Check and save", style="Accent.TButton")
        btn.pack(side="left")
        res = self.text("", DIM, parent=b)

        def done(r):
            ok, msg = r
            btn.state(["!disabled"])
            res.configure(text=("✓ " if ok else "") + msg, fg=GOOD if ok else WARN)
            if ok:
                self.app.set_discord_app(cid.get().strip(), sec.get().strip())

        def check():
            btn.state(["disabled"])
            res.configure(text="Asking Discord…", fg=DIM)
            c, s = cid.get(), sec.get()
            self.bg(lambda: check_app(c, s, cfg.get("discord", "redirect_uri")), done)
        btn.configure(command=check)

    def discord_link(self):
        self.title("Let it see your calls")
        self.text("Press Connect. The Discord app pops up and asks to authorize: press Authorize there.")
        ttk.Button(self.body, text="Connect", style="Accent.TButton", command=self.app.discord_restart).pack(anchor="w", pady=(10, 0))
        st = self.text("", DIM, top=12)
        self.text("No popup? Make sure the Discord desktop app is open, then press Connect again. If it says the "
                  "redirect is wrong, http://localhost is missing from the Redirects list (or wasn't saved).", DIM, top=14)

        def tick():
            code = getattr(self.app, "conn_code", {}).get("discord", "")
            msg = getattr(self.app, "conn_state", {}).get("discord", "Not connected yet")
            good = code == "ok"
            st.configure(text=("✓ " if good else "") + msg, fg=GOOD if good else WARN if code in ("error", "auth") else DIM)
            self.job = self.w.after(500, tick)
        tick()

    def obs(self):
        cfg = self.app.cfg
        self.title("Hook up OBS")
        b = self.step(1, "Connect to OBS. Callbox needs OBS's WebSocket password.")
        auto = ttk.Button(b, text="Auto: use OBS's saved password", style="Accent.TButton")
        auto.pack(anchor="w", pady=(8, 0))
        self.text("Reads the port and password from OBS's own WebSocket settings file on this PC, then connects. "
                  "Nothing else is read, and it's only used to talk to OBS here.", DIM, parent=b, size=-1)
        self.text("Or by hand: in OBS open Tools → WebSocket Server Settings, tick Enable WebSocket server, press Apply, "
                  "then Show Connect Info and copy the password.", parent=b, top=12)
        pw = self.entry(b, "Server password", "obs", "password", secret=True)
        port = self.entry(b, "Server port (4455 unless you changed it)", "obs", "port", paste=False)
        btn = ttk.Button(b, text="Connect")
        btn.pack(anchor="w", pady=(8, 0))
        res = self.text("", DIM, parent=b)
        rest = tk.Frame(self.body, bg=PANEL)
        rest.pack(fill="x")

        def connect():
            btn.state(["disabled"])
            res.configure(text="Connecting…", fg=DIM)
            host, p, k = cfg.get("obs", "host"), port.get().strip(), pw.get()

            def work():
                try:
                    with OBS(host, p, k) as o:
                        return o.scenes()
                except OBSError as e:
                    return str(e)

            def done(r):
                btn.state(["!disabled"])
                if isinstance(r, str):
                    return res.configure(text=r, fg=WARN)
                res.configure(text="✓ Connected", fg=GOOD)
                cfg.update("obs", password=k, port=int(p or 4455))
                self.app._on_setting("obs", "password")
                self._pick_sources(rest, r)
            self.bg(work, done)

        def fill():
            try:
                found = saved_settings()
            except OBSError as e:
                return res.configure(text=str(e), fg=WARN)
            pw.set(found["password"])
            port.set(str(found["port"]))
            connect()
        btn.configure(command=connect)
        auto.configure(command=fill)

    def _pick_sources(self, box, found):
        for c in box.winfo_children():
            c.destroy()
        names, live = found
        keep, self.body = self.body, box
        b = self.step(2, "Pick the scene you use in calls, and what to add to it. Anything it already has is left alone.")
        self.body = keep
        scene = tk.StringVar(value=live or (names[0] if names else ""))
        ttk.Combobox(b, textvariable=scene, values=names, state="readonly").pack(fill="x", pady=(6, 4))
        picks = []
        for src in self.app._obs_add_list():
            v = tk.BooleanVar(value=bool(src.get("on")))
            ttk.Checkbutton(b, text=src["name"], variable=v).pack(anchor="w", pady=(6, 0))
            self.text(src.get("why", ""), DIM, parent=b, top=0, size=-1)
            picks.append((v, src))
        btn = ttk.Button(b, text="Add to OBS", style="Accent.TButton")
        btn.pack(anchor="w", pady=(10, 0))
        res = self.text("", DIM, parent=b)

        def add():
            want, sc = [s for v, s in picks if v.get()], scene.get()
            if not want or not sc:
                return res.configure(text="Pick a scene and at least one thing to add.", fg=WARN)
            btn.state(["disabled"])
            host, p, k = (self.app.cfg.get("obs", x) for x in ("host", "port", "password"))

            def work():
                out = []
                try:
                    with OBS(host, p, k) as o:
                        for s in want:
                            out.append((s["name"], o.add(sc, s)))
                    return out, ""
                except OBSError as e:
                    return out, str(e)

            def done(r):
                got, err = r
                btn.state(["!disabled"])
                new = [n for n, how in got if how == "added"]
                old = [n for n, how in got if how == "there"]
                msg = ("✓ Added " + ", ".join(new) + ". " if new else "") + \
                      ("Already there: " + ", ".join(old) + ". " if old else "") + (("Then: " + err) if err else "")
                res.configure(text=msg.strip(), fg=WARN if err else GOOD)
                self.app.obs.dirty.set()
                self.app.hooks("obs_changed")
            self.bg(work, done)
        btn.configure(command=add)

    def done(self):
        self.title("That's it")
        self.text("Join a call with someone and they show up in OBS. The strip hides itself when you're alone, so an "
                  "empty strip before that is normal.")
        self.text("Want to see it now? Home → Test people adds pretend ones.", top=10)
        if self.app.plugin_on("remote"):
            self.text("The phone remote is off until you press Go Live on the Remote tab. The first time, it asks you to "
                      "add one more address to your Discord app. People scan the QR, sign in "
                      "with Discord, and can change their picture and mess with your scene. Banning someone from Callbox "
                      "locks them out of it.", top=10)
        if self.app.plugin_on("venues"):
            self.text("Venues are scenes where everyone's a puppet in a seat. Make one on the Stage tab.", top=10)
        self.text("Closing Callbox's window keeps it running by the clock. Right-click the icon there to quit.", DIM, top=14)
        self.next_b.configure(text="Done")

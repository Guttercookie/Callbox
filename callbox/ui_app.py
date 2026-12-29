"""App tab (v0.11.0): theme picker + editor, the app icon, shortcuts, start with Windows, restart.
Mixed into App like VenueUI / FunUI."""
import os
import tkinter as tk
from tkinter import colorchooser, filedialog, messagebox, ttk
from tkinter import font as tkfont

from . import shell
from . import theme as thememod
from . import tray as traymod
from .theme import T, mix
from .ui_shell import Flow, S, Store

PANEL, FIELD, FG, DIM, HOVER, ACCENT = T["panel"], T["field"], T["fg"], T["dim"], T["hover"], T["accent"]
FONT, FONT_B, FS = T["font"], T["font_bold"], T["font_size"]


class AppUI:
    # ---- tab ------------------------------------------------------------------------------
    def _sec_app(self, s):
        """Settings → App (1.2.0 section). Theme, icon, shortcuts, start with Windows, Restart / Quit;
        Advanced: notifications and the page port."""
        f = ttk.Frame(s.body, style="Panel.TFrame")
        f.pack(fill="x")
        f.columnconfigure(1, weight=1)

        def head(row, text, top=0):
            ttk.Label(f, text=text, style="Panel.TLabel", font=(FONT_B, FS + 1)).grid(
                row=row, column=0, columnspan=3, sticky="w", pady=(top, 4))

        # theme
        head(0, "Theme")
        ttk.Label(f, text="Theme", style="Panel.TLabel").grid(row=1, column=0, sticky="w", padx=(0, 10))
        self.a_theme = tk.StringVar(value=thememod.NAME)
        self.a_theme_box = ttk.Combobox(f, textvariable=self.a_theme, values=thememod.names(),
                                        state="readonly", width=22)
        self.a_theme_box.grid(row=1, column=1, sticky="w")
        self.a_theme_box.bind("<<ComboboxSelected>>", lambda _e: self._draw_theme_swatches())
        self.a_swatch = tk.Canvas(f, height=26, width=12 * 22, bg=PANEL, highlightthickness=0)
        self.a_swatch.grid(row=2, column=0, columnspan=2, sticky="w", pady=(6, 0))
        b = Flow(f)
        b.grid(row=3, column=0, columnspan=2, sticky="ew", pady=(8, 0))
        ttk.Button(b, text="Use this theme", style="Accent.TButton", command=self._use_theme)
        ttk.Button(b, text="Edit / make your own…", command=self._edit_theme)
        ttk.Button(b, text="Open themes folder", command=self._open_themes)
        self.wrap(ttk.Label(f, text="Switching theme restarts Callbox. Your own themes are files in the themes "
                                    "folder, so you can share them.", style="Dim.TLabel", justify="left"), 20
                  ).grid(row=4, column=0, columnspan=2, sticky="w", pady=(4, 0))
        self._draw_theme_swatches()

        # icon
        head(5, "Icon", top=18)
        self.a_icon = tk.Label(f, bg=PANEL, bd=0)
        self.a_icon.grid(row=6, column=0, sticky="w")
        ib = Flow(f)
        ib.grid(row=6, column=1, sticky="ew", padx=(10, 0))
        ttk.Button(ib, text="Use my own picture…", command=self._pick_icon)
        ttk.Button(ib, text="Back to the placeholder", command=lambda: self._apply_icon(None))
        self.wrap(ttk.Label(f, text="Used for the window, taskbar, tray and shortcuts. A square PNG, 256×256 or "
                                    "bigger, works best (saved as assets/icon.png).", style="Dim.TLabel",
                            justify="left"), 20).grid(row=7, column=0, columnspan=2, sticky="w", pady=(4, 0))
        self._show_icon_preview()

        # shortcuts + startup
        head(8, "Shortcuts", top=18)
        self.a_sc = {}
        for row, where, label in ((9, "start", "Start Menu"), (10, "desktop", "Desktop")):
            ttk.Label(f, text=label, style="Panel.TLabel").grid(row=row, column=0, sticky="w", pady=2)
            fr = ttk.Frame(f, style="Panel.TFrame")
            fr.grid(row=row, column=1, sticky="w", pady=2)
            v = tk.StringVar()
            ttk.Label(fr, textvariable=v, style="Dim.TLabel", width=10).pack(side="left")
            btn = ttk.Button(fr, style="Small.TButton", width=8, command=lambda w=where: self._toggle_shortcut(w))
            btn.pack(side="left")
            self.a_sc[where] = (v, btn)
        if traymod.startup_supported():
            self.startup_var = tk.BooleanVar(value=traymod.startup_enabled())
            ttk.Checkbutton(f, text="Start with Windows (in the tray)", variable=self.startup_var,
                            command=self._toggle_startup).grid(row=11, column=1, sticky="w", pady=(6, 0))
        self._show_shortcuts()

        # this app
        head(12, "Callbox", top=18)
        ab = Flow(f)
        ab.grid(row=13, column=0, columnspan=2, sticky="ew")
        ttk.Button(ab, text="Restart", command=lambda: self.ui_q.put(("restart", None, None)))
        ttk.Button(ab, text="Quit", command=self._quit)
        ttk.Button(ab, text="Run setup again", command=self.open_setup)
        self.wrap(ttk.Label(f, text="Closing the window keeps it running in the tray. Right-click the tray icon "
                                    "for Restart and Quit.", style="Dim.TLabel", justify="left"), 20
                  ).grid(row=14, column=0, columnspan=2, sticky="w", pady=(4, 0))
        self.root.after(1500, self._first_run_shortcuts)
        for t, w in (("Theme", "colors dark light font"), ("Icon", "picture tray"), ("Start Menu shortcut", ""),
                     ("Desktop shortcut", ""), ("Start with Windows", "startup boot login"),
                     ("Restart / Quit Callbox", "close exit"),
                     ("Run setup again", "wizard first discord obs")):
            self.index_item("settings", "App", t, "", w)

        from .config import DEFAULTS

        def put(key, val, final):
            self.cfg.update("app", **{key: val})
        app_store = Store("cfg:app", lambda k: self.cfg.get("app", k), put, lambda k: DEFAULTS["app"].get(k))
        self.cards(s, app_store, (S("notify", "Desktop notifications", "bool", "Windows popups for things that "
                                    "happen while Callbox is in the tray", adv=True,
                                    tip="The normal Windows notifications (corner popup + Action Center): a Stage "
                                        "Manager banning someone, the remote's link being ready, the remote "
                                        "failing to start.", words="toast popup alert"),))
        self.cards(s, self.cfg_store("strip", live=False, on_set=lambda k, f: None),
                   (S("port", "Page port", "int", "Applies after restarting Callbox. OBS browser sources use it.",
                      adv=True, words="7781 address"),))

    # ---- theme ----------------------------------------------------------------------------
    def _draw_theme_swatches(self):
        t = thememod.load(self.a_theme.get())
        cv = self.a_swatch
        cv.delete("all")
        for i, k in enumerate(thememod.KEYS):
            x = i * 22
            cv.create_rectangle(x, 2, x + 18, 24, fill=t[k], outline=t["border"])

    def _use_theme(self):
        name = self.a_theme.get()
        if name == thememod.NAME:
            self.status_var.set(f"Already using {name}")
            return
        self.cfg.update("app", theme=name)
        self.ui_q.put(("restart", None, None))

    def _open_themes(self):
        os.makedirs(thememod.THEMES_DIR, exist_ok=True)
        try:
            os.startfile(thememod.THEMES_DIR)   # noqa (Windows)
        except AttributeError:
            pass

    def _edit_theme(self):
        ThemeEditor(self, self.a_theme.get())

    def _themes_changed(self, select=None):
        self.a_theme_box.configure(values=thememod.names())
        if select:
            self.a_theme.set(select)
        elif self.a_theme.get() not in thememod.names():
            self.a_theme.set(thememod.NAME if thememod.NAME in thememod.names() else thememod.DEFAULT)
        self._draw_theme_swatches()

    # ---- icon -----------------------------------------------------------------------------
    def _show_icon_preview(self):
        try:
            from PIL import ImageTk
            self._a_icon_img = ImageTk.PhotoImage(shell.icon_image(48))
            self.a_icon.configure(image=self._a_icon_img)
        except Exception:
            pass

    def _pick_icon(self):
        p = filedialog.askopenfilename(parent=self.root, title="Icon picture",
                                       filetypes=[("Pictures", "*.png *.webp *.ico *.jpg *.jpeg"), ("All files", "*.*")])
        if p:
            self._apply_icon(p)

    def _apply_icon(self, path):
        try:
            shell.set_user_icon(path)
        except Exception as e:
            messagebox.showerror("Callbox", f"Couldn't use that picture: {e}", parent=self.root)
            return
        shell.dress_window(self.root, self.log)
        self.tray.set_icon()
        self._show_icon_preview()
        try:
            from PIL import ImageTk
            self._head_icon = ImageTk.PhotoImage(shell.icon_image(30))
            self._head_icon_lbl.configure(image=self._head_icon)
        except Exception:
            pass
        shell.refresh_shortcuts()
        self.log("Icon " + ("updated" if path else "reset to the placeholder"))

    # ---- shortcuts ------------------------------------------------------------------------
    def _show_shortcuts(self):
        for where, (v, btn) in self.a_sc.items():
            if os.name != "nt":
                v.set("Windows only")
                btn.state(["disabled"])
                continue
            on = shell.has_shortcut(where)
            v.set("✓ Added" if on else "Not added")
            btn.configure(text="Remove" if on else "Add")

    def _toggle_shortcut(self, where):
        try:
            if shell.has_shortcut(where):
                shell.remove_shortcut(where)
            else:
                shell.make_shortcut(where)
        except Exception as e:
            self.log(f"Shortcut: {e}")
            messagebox.showerror("Callbox", f"Couldn't make the shortcut: {e}", parent=self.root)
        self._show_shortcuts()

    def _first_run_shortcuts(self):
        """v0.11.0's first start: add the Start Menu + desktop shortcuts once (remove them in the App tab)."""
        from .paths import installed
        if os.name != "nt" or installed() or self.cfg.get("app", "shortcuts_offered"):   # the installer asked already
            return
        self.cfg.update("app", shortcuts_offered=True)
        made = []
        for where in ("start", "desktop"):
            if not shell.has_shortcut(where):
                try:
                    shell.make_shortcut(where)
                    made.append(where)
                except Exception as e:
                    self.log(f"Shortcut ({where}): {e}")
        if made:
            self.log("Added Callbox shortcuts: " + " + ".join("Start Menu" if w == "start" else "desktop" for w in made))
        self._show_shortcuts()


class ThemeEditor:
    """Pick each color with a swatch (or type a hex), pick the font, see a live mock-up, save as a theme."""

    def __init__(self, app, name):
        self.app = app
        self.colors = thememod.load(name)
        own = not thememod.is_builtin(name)
        self.w = w = tk.Toplevel(app.root, bg=PANEL)
        w.title("Theme editor")
        w.transient(app.root)
        w.resizable(False, False)
        shell.dress_window(w)
        body = ttk.Frame(w, style="Panel.TFrame", padding=16)
        body.pack(fill="both", expand=True)

        left = ttk.Frame(body, style="Panel.TFrame")
        left.grid(row=0, column=0, sticky="n")
        ttk.Label(left, text="Name", style="Panel.TLabel").grid(row=0, column=0, sticky="w", pady=(0, 8))
        self.name = tk.StringVar(value=name if own else f"My {name}")
        ttk.Entry(left, textvariable=self.name, width=22).grid(row=0, column=1, columnspan=2, sticky="w", pady=(0, 8))
        self.sw, self.hex = {}, {}
        for i, (k, (label, _fb)) in enumerate(thememod.KEYS.items(), 1):
            ttk.Label(left, text=label, style="Panel.TLabel").grid(row=i, column=0, sticky="w", padx=(0, 10), pady=2)
            b = tk.Button(left, width=3, relief="flat", bd=0, cursor="hand2", command=lambda k=k: self._pick(k))
            b.grid(row=i, column=1, sticky="w", pady=2)
            v = tk.StringVar(value=self.colors[k])
            e = ttk.Entry(left, textvariable=v, width=9)
            e.grid(row=i, column=2, sticky="w", padx=(6, 0), pady=2)
            e.bind("<FocusOut>", lambda _e, k=k: self._typed(k))
            e.bind("<Return>", lambda _e, k=k: self._typed(k))
            self.sw[k], self.hex[k] = b, v
        r = len(thememod.KEYS) + 1
        ttk.Label(left, text="Font", style="Panel.TLabel").grid(row=r, column=0, sticky="w", pady=(10, 2))
        fams = sorted({f for f in tkfont.families(app.root) if not f.startswith("@")})
        self.font = tk.StringVar(value=self.colors["font"])
        cb = ttk.Combobox(left, textvariable=self.font, values=fams, width=20)
        cb.grid(row=r, column=1, columnspan=2, sticky="w", pady=(10, 2))
        cb.bind("<<ComboboxSelected>>", lambda _e: self._redraw())
        ttk.Label(left, text="Text size", style="Panel.TLabel").grid(row=r + 1, column=0, sticky="w", pady=2)
        self.size = tk.IntVar(value=self.colors["font_size"])
        ttk.Spinbox(left, from_=8, to=14, textvariable=self.size, width=5,
                    command=self._redraw).grid(row=r + 1, column=1, columnspan=2, sticky="w", pady=2)

        ttk.Label(body, text="Preview", style="Dim.TLabel").grid(row=0, column=1, sticky="nw", padx=(20, 0))
        self.cv = tk.Canvas(body, width=330, height=300, highlightthickness=0, bg=PANEL)
        self.cv.grid(row=0, column=1, sticky="n", padx=(20, 0), pady=(18, 0))

        btns = ttk.Frame(body, style="Panel.TFrame")
        btns.grid(row=1, column=0, columnspan=2, sticky="e", pady=(16, 0))
        if own and name in thememod.custom_names():
            ttk.Button(btns, text="Delete", style="Ban.TButton", command=self._delete).pack(side="left", padx=(0, 24))
        ttk.Button(btns, text="Cancel", command=w.destroy).pack(side="left")
        ttk.Button(btns, text="Save", command=self._save).pack(side="left", padx=8)
        ttk.Button(btns, text="Save and use", style="Accent.TButton",
                   command=lambda: self._save(use=True)).pack(side="left")
        self._redraw()

    def _pick(self, k):
        c = colorchooser.askcolor(color=self.colors[k], parent=self.w, title=thememod.KEYS[k][0])[1]
        if c:
            self.colors[k] = c.lower()
            self.hex[k].set(self.colors[k])
            self._redraw()

    def _typed(self, k):
        v = self.hex[k].get().strip()
        if not v.startswith("#"):
            v = "#" + v
        if len(v) == 7 and all(ch in "0123456789abcdefABCDEF" for ch in v[1:]):
            self.colors[k] = v.lower()
        self.hex[k].set(self.colors[k])
        self._redraw()

    def _redraw(self):
        c = self.colors
        for k, b in self.sw.items():
            b.configure(bg=c[k], activebackground=c[k])
        try:
            fs = int(self.size.get())
        except (tk.TclError, ValueError):
            fs = 10
        f, fb = (self.font.get() or "Segoe UI", fs), (self.font.get() or "Segoe UI", fs, "bold")
        cv = self.cv
        cv.delete("all")
        cv.create_rectangle(0, 0, 330, 300, fill=c["bg"], width=0)
        cv.create_oval(14, 14, 36, 36, fill=c["accent"], width=0)
        cv.create_text(46, 25, text="Callbox", anchor="w", fill=c["fg"], font=(f[0], fs + 5, "bold"))
        cv.create_rectangle(250, 14, 316, 36, fill=c["panel"], width=0)
        cv.create_oval(258, 21, 266, 29, fill="#4cd47a", width=0)
        cv.create_text(272, 25, text="OBS", anchor="w", fill=c["fg"], font=(f[0], fs - 1))
        for i in range(30):
            cv.create_rectangle(14 + i * 10.2, 44, 14 + (i + 1) * 10.2 + 1, 46, width=0,
                                fill=mix(c["accent2"], c["accent"], i / 29))
        x = 14
        for i, t in enumerate(("Call", "Users", "App")):
            w = 16 + len(t) * fs * 0.75
            if i == 0:
                cv.create_rectangle(x, 56, x + w, 82, fill=c["panel"], width=0)
            cv.create_text(x + w / 2, 69, text=t, fill=c["accent"] if i == 0 else c["dim"], font=fb if i == 0 else f)
            x += w + 2
        cv.create_rectangle(14, 82, 316, 290, fill=c["panel"], width=0)
        cv.create_text(28, 100, text="In voice: Hangout", anchor="w", fill=c["fg"], font=f)
        cv.create_rectangle(28, 114, 302, 194, fill=c["field"], width=0)
        cv.create_rectangle(28, 140, 302, 166, fill=c["hover"], width=0)
        for j, (n, extra) in enumerate((("1. Alex  (you)", ""), ("2. Sam", "★ SM"), ("3. Someone", "Ban"))):
            y = 127 + j * 26
            cv.create_text(38, y, text=n, anchor="w", fill=c["fg"], font=f)
            if extra == "★ SM":
                cv.create_text(292, y, text=extra, anchor="e", fill=c["gold"], font=fb)
            elif extra:
                cv.create_rectangle(252, y - 10, 296, y + 10, fill=c["panel"], outline=c["border"])
                cv.create_text(274, y, text=extra, fill=c["danger"], font=f)
        cv.create_text(28, 212, text="Settings you can tweak", anchor="w", fill=c["dim"], font=(f[0], fs - 1))
        cv.create_rectangle(28, 226, 168, 252, fill=c["field"], outline=c["accent"])
        cv.create_text(36, 239, text="Typing here", anchor="w", fill=c["fg"], font=f)
        cv.create_rectangle(28, 260, 112, 284, fill=c["accent"], width=0)
        cv.create_text(70, 272, text="Reconnect", fill=c["accent_fg"], font=fb)
        cv.create_rectangle(120, 260, 210, 284, fill=c["field"], outline=c["border"])
        cv.create_text(165, 272, text="Re-authorize", fill=c["fg"], font=f)

    def _gather(self):
        out = dict(self.colors)
        out["font"] = self.font.get().strip() or "Segoe UI"
        out["font_bold"] = out["font"] + " Semibold" if out["font"] == "Segoe UI" else out["font"]
        try:
            out["font_size"] = int(self.size.get())
        except (tk.TclError, ValueError):
            out["font_size"] = 10
        return out

    def _save(self, use=False):
        name = self.name.get().strip()
        if not name:
            messagebox.showinfo("Theme editor", "Give the theme a name first.", parent=self.w)
            return
        thememod.save(name, self._gather())
        self.app._themes_changed(select=name)
        self.app.log(f"Saved theme {name}")
        self.w.destroy()
        if use:
            self.app.cfg.update("app", theme=name)
            self.app.ui_q.put(("restart", None, None))

    def _delete(self):
        name = self.name.get().strip()
        if not messagebox.askyesno("Theme editor", f"Delete the theme \"{name}\"?", parent=self.w):
            return
        thememod.delete(name)
        self.app._themes_changed()
        self.w.destroy()

"""Settings → Updates, the "update ready" bar under the header, and getting plugins from GitHub
(Settings → Plugins → More plugins). The work itself is in updater.py."""
import threading
import tkinter as tk
from tkinter import filedialog, messagebox, ttk
import webbrowser

from . import boot, updater
from .theme import T
from .ui_shell import S, Store

BG, PANEL, FIELD, FG, DIM, ACCENT = T["bg"], T["panel"], T["field"], T["fg"], T["dim"], T["accent"]
FONT, FONT_B, FS = T["font"], T["font_bold"], T["font_size"]


def human(n):
    for u in ("B", "KB", "MB"):
        if n < 1024:
            return f"{n:.0f} {u}" if u == "B" else f"{n:.1f} {u}"
        n /= 1024
    return f"{n:.1f} GB"


class UpdatesUI:
    def _updates_init(self):
        self._up_man = self._up_plan = None
        self._up_busy = False
        self._up_draws = []            # redraw functions of the places that show updates
        self._up_note = "Not checked yet."

    def _updates_started(self):
        """A few seconds after the window is up: this version works, and see what's new on GitHub."""
        self.root.after(4000, boot.confirm)
        self.root.after(1500, self._updates_failed_note)
        if self.cfg.get("app", "update_check"):
            self.root.after(6000, lambda: self.check_updates(quiet=True))

    def _updates_failed_note(self):
        try:
            with open(boot.FAILED_NOTE, encoding="utf-8") as f:
                what = f.read().strip()
            import os
            os.remove(boot.FAILED_NOTE)
        except OSError:
            return
        self.log(f"{what} didn't start properly, so the version from before was put back.")
        messagebox.showwarning("Callbox", f"{what} didn't start properly, so Callbox went back to the version you had. "
                                          "Everything you set up is still here.", parent=self.root)

    # ---- the bar under the header -------------------------------------------------------------------
    def _build_update_bar(self, after):
        self._up_bar = tk.Frame(self.root, bg=PANEL, padx=10, pady=6)
        self._up_bar_text = tk.Label(self._up_bar, bg=PANEL, fg=FG, font=(FONT, FS), anchor="w", justify="left")
        self._up_bar_text.pack(side="left", fill="x", expand=True)
        ttk.Button(self._up_bar, text="See what's new", style="Small.TButton",
                   command=lambda: self.goto("settings", "Updates")).pack(side="right")
        self._up_bar_after = after
        self._up_draws.append(self._draw_update_bar)

    def _draw_update_bar(self):
        ups = [i for i in (self._up_plan or {}).get("updates", [])]
        if ups:
            self._up_bar_text.configure(text="New in " + ", ".join(f"{i['name']} {i['version']}" for i in ups))
            self._up_bar.pack(fill="x", padx=12, pady=(0, 6), after=self._up_bar_after)
        else:
            self._up_bar.pack_forget()

    def _up_redraw(self):
        for fn in list(self._up_draws):
            try:
                fn()
            except tk.TclError:
                pass

    # ---- Settings → Updates ---------------------------------------------------------------------------
    def _sec_updates(self, s):
        from .config import DEFAULTS
        self.up_status = self.note(s.body, self._up_note)
        self.up_list = tk.Frame(s.body, bg=PANEL)
        self.up_list.pack(fill="x")
        fl = self.flow(s.body)
        self.up_check = ttk.Button(fl, text="Check for updates", command=self.check_updates)
        ttk.Button(fl, text="All releases", command=lambda: webbrowser.open(updater.PAGE))
        # progress: moved / speed / time left
        self.up_prog = tk.Frame(s.body, bg=PANEL)
        self.up_cv = tk.Canvas(self.up_prog, height=8, bg=FIELD, highlightthickness=0)
        self.up_cv.pack(fill="x", pady=(6, 0))
        self.up_fill = self.up_cv.create_rectangle(0, 0, 0, 8, fill=ACCENT, width=0)
        self.up_prog_text = tk.Label(self.up_prog, bg=PANEL, fg=DIM, font=(FONT, FS - 1), anchor="w")
        self.up_prog_text.pack(fill="x", pady=(3, 0))
        store = Store("cfg:app.updates", lambda k: self.cfg.get("app", k),
                      lambda k, v, final: self.cfg.update("app", **{k: v}), lambda k: DEFAULTS["app"].get(k))
        self.cards(s, store, (S("update_check", "Check when Callbox starts", "bool",
                                "Only looks. Nothing installs until you say so", words="automatic github version"),))
        self.index_item("settings", "Updates", "Check for updates", "", "version github new download")
        self._up_draws.append(self._draw_updates)
        self._draw_updates()

    def _draw_updates(self):
        self.up_status.configure(text=self._up_note)
        self.up_check.state(["disabled"] if self._up_busy else ["!disabled"])
        for w in self.up_list.winfo_children():
            w.destroy()
        ups = (self._up_plan or {}).get("updates", [])
        for it in ups:
            card = self._up_card(self.up_list, f"{it['name']} {it['version']}", f"you have {it['have']}")
            for ver, _day, lines in updater.news(it):
                for line in lines:
                    self._up_line(card, "•  " + line)
            if it["blocked"]:
                self._up_line(card, it["blocked"] + ".", T["gold"])
        ready = [i for i in ups if not i["blocked"]]
        if ready and not self._up_busy:
            ttk.Button(self.up_list, text="Update and restart", style="Accent.TButton",
                       command=lambda: self._install_items(ready)).pack(anchor="w", pady=(6, 2))
        if any(i["blocked"] == "Needs the new installer from GitHub" for i in ups):
            ttk.Button(self.up_list, text="Get the installer", command=lambda: webbrowser.open(updater.PAGE)
                       ).pack(anchor="w", pady=(6, 2))

    def _up_card(self, parent, title, dim=""):
        card = tk.Frame(parent, bg=FIELD, padx=12, pady=10)
        card.pack(fill="x", pady=4)
        head = tk.Frame(card, bg=FIELD)
        head.pack(fill="x")
        tk.Label(head, text=title, bg=FIELD, fg=FG, font=(FONT_B, FS + 1)).pack(side="left")
        if dim:
            tk.Label(head, text=dim, bg=FIELD, fg=DIM, font=(FONT, FS - 1)).pack(side="left", padx=(8, 0))
        return card

    def _up_line(self, card, text, color=DIM):
        lbl = tk.Label(card, text=text, bg=FIELD, fg=color, font=(FONT, FS - 1), anchor="w", justify="left")
        lbl.pack(fill="x", pady=(2, 0))
        card.bind("<Configure>", lambda e, l=lbl: l.configure(wraplength=max(150, e.width - 30)), add="+")

    # ---- More plugins (Settings → Plugins) --------------------------------------------------------------
    def _more_plugins(self, parent):
        """Plugins that are on GitHub but not in this copy, each with Add, plus adding one from a file."""
        self.more_box = tk.Frame(parent, bg=PANEL)
        self.more_box.pack(fill="x", pady=(10, 0))
        self._up_draws.append(self._draw_more)
        self.index_item("settings", "Plugins", "Add a plugin", "from GitHub or a file", "download install more")
        self._draw_more()

    def _draw_more(self):
        for w in self.more_box.winfo_children():
            w.destroy()
        more = (self._up_plan or {}).get("more", [])
        if more:
            self.row_label(self.more_box, "More plugins")
        for it in more:
            card = self._up_card(self.more_box, it["name"], f"v{it['version']} · {human(it['size'])}")
            self._up_line(card, it["description"])
            names = {p.id: p.name for p in self.plugins_all}
            need = [self._up_man["plugins"].get(r, {}).get("name", r) for r in it["requires"] if r not in names]
            if need:
                self._up_line(card, "Also adds " + ", ".join(need) + ", which it needs.")
            if it["blocked"]:
                self._up_line(card, it["blocked"] + ".", T["gold"])
            elif not self._up_busy:
                ttk.Button(card, text="Add", style="Field.Accent.TButton",
                           command=lambda i=it: self._add_plugin(i)).pack(anchor="w", pady=(6, 0))
        fl = self.flow(self.more_box)
        ttk.Button(fl, text="Look for more on GitHub", command=self.check_updates)
        ttk.Button(fl, text="Add from a file…", command=self._add_plugin_file)

    def _add_plugin(self, item):
        have = {p.id: p.version for p in self.plugins_all}
        try:
            ids = updater.with_needs([item["id"]], self._up_man, have)
        except updater.UpdateError as e:
            return messagebox.showerror("Callbox", str(e), parent=self.root)
        items = [dict(self._up_man["plugins"][i], id=i, have="", blocked="") for i in ids]
        self.goto("settings", "Updates")
        self._install_items(items, adding=True)

    def _add_plugin_file(self):
        p = filedialog.askopenfilename(parent=self.root, title="Plugin zip from the GitHub release",
                                       filetypes=[("Callbox plugin", "*.zip")])
        if not p:
            return
        try:
            info = updater.read_plugin_zip(p)
            have = {x.id for x in self.plugins_all}
            need = [r for r in info.get("requires") or [] if r not in have]
            if need:
                raise updater.UpdateError(f"{info.get('name')} needs this added first: {', '.join(need)}.")
            if not messagebox.askyesno("Add a plugin", f"Add {info.get('name')} {info.get('version')}?\n\nA plugin is a "
                                       "program that runs inside Callbox, so only add ones from somewhere you trust. "
                                       "Callbox restarts afterwards.", parent=self.root):
                return
            updater.apply([(info["id"], p)], f"{info.get('name')} {info.get('version')}")
        except updater.UpdateError as e:
            return messagebox.showerror("Callbox", str(e), parent=self.root)
        self._turn_on([info["id"]])
        self._restart()

    def _turn_on(self, ids):
        with self.cfg.lock:
            pl = self.cfg.data.setdefault("app", {}).setdefault("plugins", {})
            for i in ids:
                pl[i] = True
            self.cfg.save()

    # ---- checking and installing ------------------------------------------------------------------------
    def check_updates(self, quiet=False):
        if self._up_busy:
            return
        self._up_busy, self._up_note = True, "Checking GitHub…"
        self._up_redraw()

        def work():
            try:
                man = updater.fetch()
                res, err = updater.plan(man, {p.id: p.version for p in self.plugins_all}), ""
            except updater.UpdateError as e:
                man, res, err = None, None, str(e)
            except Exception as e:
                man, res, err = None, None, f"Checking for updates failed: {e}"
            self.ui_q.put(("call", self._checked, (man, res, err, quiet)))
        threading.Thread(target=work, daemon=True, name="update-check").start()

    def _checked(self, man, res, err, quiet):
        self._up_busy = False
        if err:
            self._up_note = err
            if not quiet:
                self.log("Updates: " + err)
        else:
            self._up_man, self._up_plan = man, res
            n = len(res["updates"])
            self._up_note = "Here's what's new:" if n else "You have everything that's out."
            if n:
                names = ", ".join(f"{i['name']} {i['version']}" for i in res["updates"])
                if quiet and self.cfg.get("app", "update_told") != names:
                    self.cfg.update("app", update_told=names)      # one popup per new version, not one per start
                    self.notify("New in Callbox", names + ". See Settings → Updates.")
        self._up_redraw()

    def _install_items(self, items, adding=False):
        if self._up_busy:
            return
        self._up_busy = True
        self._up_note = "Downloading…"
        self.up_prog.pack(fill="x", pady=(0, 6))
        self._up_redraw()
        man = self._up_man

        def step(done, total, speed, left):
            self.ui_q.put(("call", self._up_progress, (done, total, speed, left)))

        def work():
            try:
                zips = updater.download(man, items, step)
                updater.apply(zips, ", ".join(f"{i['name']} {i['version']}" for i in items))
                err = ""
            except updater.UpdateError as e:
                err = str(e)
            except Exception as e:
                err = f"That didn't work: {e}"
            self.ui_q.put(("call", self._installed, (items, adding, err)))
        threading.Thread(target=work, daemon=True, name="update").start()

    def _up_progress(self, done, total, speed, left):
        w = self.up_cv.winfo_width()
        self.up_cv.coords(self.up_fill, 0, 0, w * min(1, done / total if total else 0), 8)
        self.up_prog_text.configure(text=f"{human(done)} / {human(total)}   ·   {human(speed)}/s   ·   {left:.0f}s left")

    def _installed(self, items, adding, err):
        self._up_busy = False
        self.up_prog.pack_forget()
        if err:
            self._up_note = err
            self.log("Updates: " + err)
            self._up_redraw()
            messagebox.showerror("Callbox", err, parent=self.root)
            return
        if adding:
            self._turn_on([i["id"] for i in items])
        self._restart()

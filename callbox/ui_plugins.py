"""Plugins tab: turn plugins on/off (applies on restart), see versions, and What's new."""
import tkinter as tk
from tkinter import ttk

from .changelog import CORE_CHANGES
from .theme import T
from .ui_shell import shown

PANEL, FIELD, FG, DIM, ACCENT = T["panel"], T["field"], T["fg"], T["dim"], T["accent"]
FONT, FONT_B, FS = T["font"], T["font_bold"], T["font_size"]


class PluginsUI:
    def _sec_plugins(self, s):
        """Settings → Plugins (1.2.0 section)."""
        f = ttk.Frame(s.body, style="Panel.TFrame")
        f.pack(fill="x")
        f.columnconfigure(0, weight=1)
        self.wrap(ttk.Label(f, text="Plugins add features on top of the reactives. Turning one on or off needs a "
                                    "restart.", style="Dim.TLabel", justify="left"), 10).grid(row=0, column=0, sticky="w")
        self.index_item("settings", "Plugins", "Plugins on / off", "Venues, Fun, Remote", "restart")
        self.index_item("settings", "Plugins", "What's new", "changelog", "version update")
        self.plug_rows = ttk.Frame(f, style="Panel.TFrame")
        self.plug_rows.grid(row=1, column=0, sticky="nsew", pady=(10, 0))
        self.plug_rows.columnconfigure(1, weight=1)
        bar = ttk.Frame(f, style="Panel.TFrame")
        bar.grid(row=2, column=0, sticky="w", pady=(14, 0))
        self.plug_restart = ttk.Button(bar, text="Restart to apply", style="Accent.TButton", command=self._restart)
        ttk.Button(bar, text="What's new", command=lambda: self._show_changes(None)).pack(side="left")
        self.plug_note = ttk.Label(f, text="", style="Dim.TLabel")
        self.plug_note.grid(row=3, column=0, sticky="w", pady=(8, 0))
        self._plug_bar = bar
        self._more_plugins(s.body)
        self._plug_vars = {}
        self._draw_plugins()
        self.root.after(800, self._maybe_whats_new)

    def _plugins_wanted(self):
        return dict((self.cfg.data.get("app", {}) or {}).get("plugins") or {})

    def _draw_plugins(self):
        for w in self.plug_rows.winfo_children():
            w.destroy()
        wanted = self._plugins_wanted()
        running = {p.id for p in self.plugins_on}
        names = {p.id: p.name for p in self.plugins_all}
        for i, p in enumerate(self.plugins_all):
            var = self._plug_vars.get(p.id) or tk.BooleanVar(value=wanted.get(p.id, p.default_on))
            self._plug_vars[p.id] = var
            card = tk.Frame(self.plug_rows, bg=FIELD, padx=12, pady=10)
            card.grid(row=i, column=0, columnspan=2, sticky="ew", pady=4)
            card.columnconfigure(1, weight=1)
            ttk.Checkbutton(card, variable=var, command=lambda pid=p.id: self._toggle_plugin(pid)).grid(
                row=0, column=0, rowspan=2, sticky="n", padx=(0, 8))
            head = tk.Frame(card, bg=FIELD)
            head.grid(row=0, column=1, sticky="w")
            tk.Label(head, text=p.name, bg=FIELD, fg=FG, font=(FONT_B, FS + 1)).pack(side="left")
            tk.Label(head, text=f"v{p.version}", bg=FIELD, fg=DIM, font=(FONT, FS - 1)).pack(side="left", padx=(8, 0))
            if p.id in running:
                state, col = "running", "#4cd47a"
            elif p.id in self.plugins_off_why:
                state, col = "off: " + self.plugins_off_why[p.id].replace(
                    "needs ", "needs ").replace(",", ", "), T["danger"]
                for rid, nm in names.items():
                    state = state.replace(rid, nm)
            else:
                state, col = "off", DIM
            tk.Label(head, text=state, bg=FIELD, fg=col, font=(FONT, FS - 1)).pack(side="left", padx=(10, 0))
            desc = p.description
            if p.requires:
                desc += "  Needs: " + ", ".join(names.get(r, r) for r in p.requires) + "."
            dl = tk.Label(card, text=desc, bg=FIELD, fg=DIM, font=(FONT, FS - 1), justify="left", anchor="w")
            dl.grid(row=1, column=1, sticky="w", pady=(2, 0))
            card.bind("<Configure>", lambda e, dl=dl: shown(dl) and dl.configure(wraplength=max(150, e.width - 60)), add="+")
        self._show_restart_need()

    def _toggle_plugin(self, pid):
        with self.cfg.lock:
            app = self.cfg.data.setdefault("app", {})
            app.setdefault("plugins", {})[pid] = bool(self._plug_vars[pid].get())
            self.cfg.save()
        self._show_restart_need()

    def _show_restart_need(self):
        wanted = {pid: v.get() for pid, v in self._plug_vars.items()}
        running = {p.id for p in self.plugins_on}
        from .plugins import resolve
        will, _why = resolve(self.plugins_all, wanted)
        differs = {p.id for p in will} != running
        if differs:
            self.plug_restart.pack(side="left", padx=(8, 0))
            self.plug_note.configure(text="Changes apply after a restart.")
        else:
            self.plug_restart.pack_forget()
            self.plug_note.configure(text="")

    # ---- What's new -----------------------------------------------------------------------------
    def _all_changes(self):
        """[(title, version, date, lines)] newest first: Callbox itself, then each plugin."""
        out = [("Callbox", v, d, lines) for v, d, lines in CORE_CHANGES]
        for p in self.plugins_all:
            out += [(p.name, v, d, lines) for v, d, lines in p.changelog]
        out.sort(key=lambda e: e[2], reverse=True)
        return out

    def _seen_key(self):
        parts = [f"core:{CORE_CHANGES[0][0]}"] + [f"{p.id}:{p.version}" for p in self.plugins_all]
        return ",".join(parts)

    def _maybe_whats_new(self):
        app = self.cfg.data.setdefault("app", {})
        key = self._seen_key()
        if app.get("seen_versions") == key:
            return
        first = not app.get("seen_versions")
        with self.cfg.lock:
            app["seen_versions"] = key
            self.cfg.save()
        if first and not app.get("setup_done"):
            return                         # a fresh start gets the setup window instead
        self._show_changes("Welcome to Callbox" if first else "What's new")

    def _show_changes(self, title):
        w = tk.Toplevel(self.root)
        w.title(title or "What's new")
        w.configure(bg=PANEL)
        w.geometry("560x520")
        w.transient(self.root)
        txt = tk.Text(w, bg=PANEL, fg=FG, borderwidth=0, highlightthickness=0, wrap="word",
                      font=(FONT, FS), padx=18, pady=14)
        txt.pack(fill="both", expand=True)
        txt.tag_configure("h", font=(FONT_B, FS + 2), foreground=ACCENT, spacing1=10)
        txt.tag_configure("d", foreground=DIM, font=(FONT, FS - 1))
        for name, ver, date, lines in self._all_changes():
            txt.insert("end", f"{name} {ver}", "h")
            txt.insert("end", f"   {date}\n", "d")
            for line in lines:
                txt.insert("end", f"  •  {line}\n")
        txt.configure(state="disabled")
        ttk.Button(w, text="Close", command=w.destroy).pack(pady=10)

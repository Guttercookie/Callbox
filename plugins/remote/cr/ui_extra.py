"""Reusable windows: the look editor (built from a list of fields, so new
settings are one line each) and the What's new window."""
import tkinter as tk
from tkinter import colorchooser, font as tkfont, ttk

from . import changelog

from callbox.theme import T
BG, CARD, EDGE, AMBER, TEXT, DIM = T["field"], T["panel"], T["border"], T["accent"], T["fg"], T["dim"]


class LookEditor(tk.Toplevel):
    """fields: (key, label, kind, extra)
    kind: "num" extra=(min, max, step) · "color" · "choice" extra=[values] · "bool" · "text" · "font"
    """

    def __init__(self, parent, title, values, fields, on_change, on_preview=None):
        super().__init__(parent)
        self.title(title)
        self.configure(bg=BG)
        self.resizable(False, False)
        self.values, self.on_change = values, on_change
        f = tk.Frame(self, bg=CARD, highlightbackground=EDGE, highlightthickness=1)
        f.pack(fill="both", expand=True, padx=12, pady=12)
        f.columnconfigure(1, weight=1)
        for row, (key, label, kind, extra) in enumerate(fields):
            tk.Label(f, text=label, bg=CARD, fg=TEXT, font=("Segoe UI", 10)).grid(
                row=row, column=0, sticky="w", padx=(12, 10), pady=4)
            getattr(self, "_" + kind)(f, row, key, extra)
        b = tk.Frame(f, bg=CARD)
        b.grid(row=len(fields), column=0, columnspan=3, sticky="w", padx=12, pady=(10, 12))
        if on_preview:
            ttk.Button(b, text="Preview on cam", style="Accent.TButton", command=on_preview).pack(side="left")
        ttk.Button(b, text="Done", command=self.destroy).pack(side="left", padx=6)
        self.transient(parent)

    def _set(self, key, val):
        if self.values.get(key) != val:
            self.values[key] = val
            self.on_change()

    def _num(self, f, row, key, extra):
        lo, hi, step = extra
        v = tk.DoubleVar(value=float(self.values[key]))
        out = tk.Label(f, bg=CARD, fg=DIM, font=("Segoe UI", 9), width=6, anchor="e")
        out.grid(row=row, column=2, padx=(4, 12))
        whole = float(step).is_integer()

        def moved(_=None):
            x = round(round(v.get() / step) * step, 3)
            x = int(x) if whole else x
            out.configure(text=str(x))
            self._set(key, x)
        s = ttk.Scale(f, from_=lo, to=hi, variable=v, command=moved, length=220)
        s.grid(row=row, column=1, sticky="ew", pady=4)
        out.configure(text=str(self.values[key]))

    def _color(self, f, row, key, _extra):
        sw = tk.Label(f, bg=self.values[key], width=4, relief="flat", highlightbackground=EDGE, highlightthickness=1)
        sw.grid(row=row, column=2, padx=(4, 12))

        def pick():
            c = colorchooser.askcolor(self.values[key], parent=self)[1]
            if c:
                sw.configure(bg=c)
                self._set(key, c)
        ttk.Button(f, text="Pick…", command=pick).grid(row=row, column=1, sticky="w", pady=4)

    def _choice(self, f, row, key, extra):
        v = tk.StringVar(value=self.values[key])
        cb = ttk.Combobox(f, textvariable=v, values=list(extra), state="readonly", width=18)
        cb.grid(row=row, column=1, sticky="w", pady=4)
        cb.bind("<<ComboboxSelected>>", lambda _e: self._set(key, v.get()))

    def _font(self, f, row, key, _extra):
        fams = sorted({x for x in tkfont.families(self) if not x.startswith("@")})
        v = tk.StringVar(value=self.values[key])
        cb = ttk.Combobox(f, textvariable=v, values=fams, width=26)
        cb.grid(row=row, column=1, sticky="w", pady=4)
        cb.bind("<<ComboboxSelected>>", lambda _e: self._set(key, v.get()))
        cb.bind("<FocusOut>", lambda _e: self._set(key, v.get().strip() or self.values[key]))
        cb.bind("<Return>", lambda _e: self._set(key, v.get().strip() or self.values[key]))

    def _bool(self, f, row, key, _extra):
        v = tk.BooleanVar(value=bool(self.values[key]))
        ttk.Checkbutton(f, variable=v, command=lambda: self._set(key, v.get())).grid(row=row, column=1, sticky="w")

    def _text(self, f, row, key, _extra):
        v = tk.StringVar(value=self.values[key])
        e = ttk.Entry(f, textvariable=v, width=34)
        e.grid(row=row, column=1, columnspan=2, sticky="ew", pady=4, padx=(0, 12))
        for ev in ("<FocusOut>", "<Return>"):
            e.bind(ev, lambda _e: self._set(key, v.get()))


def show_changelog(parent, entries, title="What's new"):
    w = tk.Toplevel(parent)
    w.title(title)
    w.configure(bg=BG)
    w.geometry("520x460")
    tk.Label(w, text=title.upper(), bg=BG, fg=AMBER, font=("Segoe UI", 14, "bold")).pack(anchor="w", padx=16, pady=(14, 6))
    box = tk.Text(w, bg=CARD, fg=TEXT, relief="flat", wrap="word", font=("Segoe UI", 10), padx=14, pady=10,
                  highlightthickness=1, highlightbackground=EDGE)
    box.tag_configure("v", foreground=AMBER, font=("Segoe UI", 11, "bold"), spacing1=8)
    box.tag_configure("d", foreground=DIM, font=("Segoe UI", 9))
    box.tag_configure("i", lmargin1=6, lmargin2=20, spacing1=3)
    for ver, date, items in entries:
        box.insert("end", f"{ver}", "v")
        box.insert("end", f"   {date}\n", "d")
        for it in items:
            box.insert("end", f"•  {it}\n", "i")
    box.configure(state="disabled")
    b = tk.Frame(w, bg=BG)
    b.pack(side="bottom", fill="x", padx=16, pady=12)
    box.pack(fill="both", expand=True, padx=16)
    ttk.Button(b, text="Got it", style="Accent.TButton", command=w.destroy).pack(side="right")
    if entries != changelog.CHANGES:
        ttk.Button(b, text="Full history", command=lambda: (w.destroy(), show_changelog(
            parent, changelog.CHANGES, "Changelog"))).pack(side="right", padx=6)
    w.transient(parent)
    w.lift()
    return w

"""The 1.2.0 window shell: 6 tabs (Home, People, Look, Stage, Remote, Settings), one scrolling page per
tab with jump chips, setting cards built from data, sliders with live values, ⓘ tips, Advanced toggles,
a search box that filters every setting, changed-from-default dots with one-click reset, and a layout
that reflows down to about 340 px so Callbox fits beside the Discord window.

Pages are filled by *sections*: (tab, title, method, order[, options]). Core lists its own in
CORE_SECTIONS; plugins list theirs in Plugin.sections (old-style Plugin.tabs show up as Stage sections).
A section method gets the section's body frame. It may return a callable:
  - "home" tiles: called every second while Home is showing (refresh the tile)
  - "person" sections: called whenever a person's page opens (read self.person_uid)
  - anything else: called each time its tab is shown
Settings are data (see S() and Store): cards(), search and the changed-dots all read the same list.
"""
import tkinter as tk
from tkinter import colorchooser, ttk

from .theme import T, mix

BG, PANEL, FIELD, FG, DIM = T["bg"], T["panel"], T["field"], T["fg"], T["dim"]
ACCENT, HOVER, BORDER = T["accent"], T["hover"], T["border"]
FONT, FONT_B, FS = T["font"], T["font_bold"], T["font_size"]
TILE = mix(PANEL, FIELD, 0.6)

TABS = (("home", "⌂", "Home"), ("people", "☺", "People"), ("look", "◐", "Look"),
        ("stage", "✦", "Stage"), ("remote", "☏", "Remote"), ("settings", "⚙", "Settings"))
TAB_NAMES = {k: n for k, _i, n in TABS}
WIDE, MID, NARROW = "wide", "mid", "narrow"


def width_mode(w):
    """≥420: two Home columns, controls beside labels. 380–419: one column, controls under labels.
    <380: tabs show icons only."""
    return WIDE if w >= 420 else (MID if w >= 380 else NARROW)


# ---- setting definitions --------------------------------------------------------------------------------
def S(key, label, kind, line="", tip="", rng=None, adv=False, choices=None, step=None, fmt=None,
      build=None, words=""):
    """One setting. kind: bool | int | float | str | secret | choice | color | custom.
    rng=(lo, hi) turns a number into a slider (step rounds it, fmt(v) is the live value text).
    custom: build(parent) -> widget, shown as the card's control (no changed-dot)."""
    return {"key": key, "label": label, "kind": kind, "line": line, "tip": tip, "rng": rng, "adv": adv,
            "choices": choices, "step": step, "fmt": fmt, "build": build, "words": words}


def shown(w):
    """True when w is on screen. Wrapping is only adjusted then: a hidden page has no fixed width, so
    wrapping text there would keep widening its own box (an endless layout loop)."""
    try:
        return bool(w.winfo_viewable())
    except tk.TclError:
        return False


def H(title):
    """A small heading between cards inside a section."""
    return {"head": title}


class Store:
    """Where a group of settings lives. get/put/default are callables; put(key, value, final) where
    final=False means a slider is still being dragged (only called when live=True)."""

    def __init__(self, sid, get, put, default, live=False):
        self.id, self.get, self.put, self.default, self.live = sid, get, put, default, live


class Tip:
    """Hover text for any widget (text may be a callable)."""

    def __init__(self, widget, text, delay=350):
        self.w, self.text, self.delay = widget, text, delay
        self.top = self.job = None
        widget.bind("<Enter>", self._enter, add="+")
        widget.bind("<Leave>", self._leave, add="+")
        widget.bind("<ButtonPress>", self._leave, add="+")

    def _enter(self, _e=None):
        self._leave()
        self.job = self.w.after(self.delay, self._show)

    def _show(self):
        self.job = None
        text = self.text() if callable(self.text) else self.text
        if not text:
            return
        self.top = t = tk.Toplevel(self.w)
        t.wm_overrideredirect(True)
        t.attributes("-topmost", True)
        tk.Label(t, text=text, bg=FIELD, fg=FG, font=(FONT, FS - 1), justify="left", wraplength=280,
                 padx=8, pady=5, highlightbackground=BORDER, highlightthickness=1).pack()
        x, y = self.w.winfo_pointerx() + 12, self.w.winfo_pointery() + 16
        t.update_idletasks()
        sw = self.w.winfo_screenwidth()
        if x + t.winfo_width() > sw:
            x = max(0, sw - t.winfo_width() - 8)
        t.geometry(f"+{x}+{y}")

    def _leave(self, _e=None):
        if self.job:
            self.w.after_cancel(self.job)
            self.job = None
        if self.top:
            self.top.destroy()
            self.top = None


class Flow(tk.Frame):
    """Children laid out left to right, wrapping onto new rows (buttons and chips never push the
    window wider). Create children with this frame as parent and don't pack them."""

    def __init__(self, parent, bg=PANEL, padx=6, pady=6):
        super().__init__(parent, bg=bg, height=1)
        self.padx, self.pady = padx, pady
        self._job = None
        self._bound = set()
        self.bind("<Configure>", lambda _e: self.later())
        self.bind("<Map>", lambda _e: self.later(), add="+")
        self.later()

    def later(self):
        if not self._job:
            self._job = self.after_idle(self.relayout)

    def hide(self, w, hidden=True):
        w._flow_hidden = hidden
        if hidden:
            w.place_forget()
        self.later()

    def relayout(self):
        self._job = None
        try:
            w = self.winfo_width()
        except tk.TclError:
            return
        if w <= 1:
            if shown(self):
                self._job = self.after(50, self.relayout)
            return
        x = y = rowh = 0
        for c in self.winfo_children():
            if str(c) not in self._bound:
                self._bound.add(str(c))
                c.bind("<Configure>", lambda _e: self.later(), add="+")
            if getattr(c, "_flow_hidden", False):
                continue
            cw, ch = c.winfo_reqwidth(), c.winfo_reqheight()
            if x > 0 and x + cw > w:
                x, y, rowh = 0, y + rowh + self.pady, 0
            c.place(x=x, y=y)
            x += cw + self.padx
            rowh = max(rowh, ch)
        h = max(1, y + rowh)
        if int(self.cget("height")) != h:
            self.configure(height=h)


# ---- rounded look (1.2.1) ----------------------------------------------------------------------------------
SURFACES = {"": PANEL, "Tile.": TILE, "Field.": FIELD}


def round_styles(root, s):
    """Rounded buttons, text boxes, dropdowns and chips. The shapes are drawn once with Pillow as images
    (ttk image elements), so there's no per-frame cost. Each surface (page, Home tile, list rows) gets its
    own copy so the corners blend into whatever is behind them."""
    try:
        from PIL import Image, ImageDraw, ImageTk
    except ImportError:
        return
    keep = root._round_imgs = []

    def img(fill, edge, behind, r=8, size=30):
        k = 4
        S = size * k
        im = Image.new("RGBA", (S, S), behind)
        d = ImageDraw.Draw(im)
        d.rounded_rectangle((0, 0, S - 1, S - 1), radius=r * k, fill=edge)
        d.rounded_rectangle((k, k, S - 1 - k, S - 1 - k), radius=(r - 1) * k, fill=fill)
        ph = ImageTk.PhotoImage(im.resize((size, size), Image.LANCZOS))
        keep.append(ph)
        return ph

    lift = lambda c: mix(c, "#ffffff", 0.12)
    kinds = {   # style: (fill, hover, pressed, edge, radius)
        "TButton": (FIELD, HOVER, mix(HOVER, BG, 0.3), BORDER, 8),
        "Accent.TButton": (ACCENT, lift(ACCENT), mix(ACCENT, BG, 0.2), ACCENT, 8),
        "Chip.TButton": (FIELD, HOVER, mix(HOVER, BG, 0.3), FIELD, 11),
    }
    for pre, behind in SURFACES.items():
        for name, (fill, hov, prs, edge, r) in kinds.items():
            el = f"{pre}{name}.rb"
            dis = mix(fill, behind, 0.5)
            sz = 2 * r + 12                      # room for both corners plus a stretchable middle
            s.element_create(el, "image", img(fill, edge, behind, r, sz),
                             ("disabled", img(dis, dis, behind, r, sz)), ("pressed", img(prs, hov, behind, r, sz)),
                             ("active", img(hov, mix(edge, ACCENT, 0.35), behind, r, sz)),
                             border=r + 2, padding=(4, 2), sticky="nsew")
            s.layout(pre + name, [(el, {"sticky": "nsew", "children": [
                ("Button.padding", {"sticky": "nsew", "children": [("Button.label", {"sticky": "nsew"})]})]})])
            for sub in ("Small.", "Ban.") if name == "TButton" else ():
                s.layout(pre + sub + name, s.layout(pre + name))
        fe = f"{pre}field.rb"
        s.element_create(fe, "image", img(FIELD, BORDER, behind), ("focus", img(FIELD, ACCENT, behind)),
                         ("disabled", img(mix(FIELD, behind, 0.5), BORDER, behind)), border=8, padding=(4, 2),
                         sticky="nsew")
        s.layout(pre + "TEntry", [(fe, {"sticky": "nsew", "children": [
            ("Entry.padding", {"sticky": "nsew", "children": [("Entry.textarea", {"sticky": "nsew"})]})]})])
        s.layout(pre + "TCombobox", [(fe, {"sticky": "nsew", "children": [
            ("Combobox.downarrow", {"side": "right", "sticky": "ns"}),
            ("Combobox.padding", {"sticky": "nsew", "children": [("Combobox.textarea", {"sticky": "nsew"})]})]})])
        for st in ("TButton", "Small.TButton", "Ban.TButton", "Accent.TButton", "Chip.TButton", "TEntry", "TCombobox"):
            s.configure(pre + st, background=behind)
    for pre in SURFACES:
        s.configure(pre + "Chip.TButton", padding=(8, 2), font=(FONT, FS - 1))
    s.configure("TCombobox", arrowcolor=DIM)
    for pre in SURFACES:
        s.map(pre + "TCombobox", fieldbackground=[("readonly", FIELD)])


def on_surface(widget, prefix):
    """Gives every ttk button / box inside widget the rounded style for that surface ("Tile." or "Field.")."""
    for w in widget.winfo_children():
        try:
            cls = w.winfo_class()
            if cls in ("TButton", "TEntry", "TCombobox"):
                st = str(w.cget("style")) or cls
                if not st.startswith(tuple(p for p in SURFACES if p)):
                    w.configure(style=prefix + st)
        except tk.TclError:
            pass
        on_surface(w, prefix)


# ---- pages and sections -----------------------------------------------------------------------------------
class Section:
    def __init__(self, page, title, collapsed=None, chip=True):
        self.page, self.title = page, title
        self.collapsed = collapsed
        self.frame = tk.Frame(page.body, bg=PANEL)
        self.frame.pack(fill="x", padx=(14, 10), pady=(8, 6))
        head = tk.Frame(self.frame, bg=PANEL)
        head.pack(fill="x")
        self.head = tk.Label(head, bg=PANEL, fg=FG, font=(FONT_B, FS + 2), anchor="w")
        self.head.pack(side="left")
        self.adv_btn = tk.Label(head, text="Advanced ▸", bg=PANEL, fg=DIM, font=(FONT, FS - 1), cursor="hand2")
        self.adv_btn.bind("<Button-1>", lambda _e: self.toggle_adv())
        tk.Frame(self.frame, bg=BORDER, height=1).pack(fill="x", pady=(4, 2))
        self.body = tk.Frame(self.frame, bg=PANEL)
        self.adv = tk.Frame(self.frame, bg=PANEL)
        self.adv_on = False
        self.has_adv = False
        self.on_show = None
        if collapsed is not None:
            self.head.configure(cursor="hand2")
            self.head.bind("<Button-1>", lambda _e: self.toggle())
        self._draw_head()
        if not collapsed:
            self.body.pack(fill="x")

    def _draw_head(self):
        arrow = "" if self.collapsed is None else ("▸ " if self.collapsed else "▾ ")
        self.head.configure(text=arrow + self.title)

    def toggle(self, open_=None):
        if self.collapsed is None:
            return
        self.collapsed = (not self.collapsed) if open_ is None else (not open_)
        self._draw_head()
        if self.collapsed:
            self.body.pack_forget()
            self.adv.pack_forget()
            self.adv_btn.pack_forget()
        else:
            self.body.pack(fill="x")
            if self.has_adv:
                self.adv_btn.pack(side="right")
                if self.adv_on:
                    self.adv.pack(fill="x", after=self.body)

    def adv_body(self):
        """Frame for rarely used things; hidden until Advanced is switched on."""
        if not self.has_adv:
            self.has_adv = True
            if not self.collapsed:
                self.adv_btn.pack(side="right")
            tk.Label(self.adv, text="Advanced", bg=PANEL, fg=DIM, font=(FONT_B, FS - 1),
                     anchor="w").pack(fill="x", pady=(8, 0))
        return self.adv

    def toggle_adv(self, on=None):
        self.adv_on = (not self.adv_on) if on is None else on
        self.adv_btn.configure(text="Advanced ▾" if self.adv_on else "Advanced ▸",
                               fg=ACCENT if self.adv_on else DIM)
        if self.adv_on and not self.collapsed:
            self.adv.pack(fill="x", after=self.body)
        else:
            self.adv.pack_forget()


class Page:
    """One scrolling page: a row of jump chips on top, sections below."""

    def __init__(self, shell, parent, chips=True):
        self.shell = shell
        self.frame = tk.Frame(parent, bg=PANEL)
        self.top = tk.Frame(self.frame, bg=PANEL)
        self.top.pack(fill="x", padx=12, pady=(10, 2))
        self.chips = Flow(self.top, bg=PANEL, padx=5, pady=5)
        if chips:
            self.chips.pack(fill="x", side="bottom")
        holder = tk.Frame(self.frame, bg=PANEL)
        holder.pack(fill="both", expand=True)
        self.canvas = tk.Canvas(holder, bg=PANEL, highlightthickness=0, borderwidth=0, yscrollincrement=24)
        self.sb = ttk.Scrollbar(holder, orient="vertical", command=self.canvas.yview)
        self.body = tk.Frame(self.canvas, bg=PANEL)
        self.win = self.canvas.create_window(0, 0, window=self.body, anchor="nw", width=440)
        self.body.bind("<Configure>", lambda e: self.canvas.configure(scrollregion=(0, 0, e.width, e.height)))
        self.canvas.bind("<Configure>", lambda e: self.canvas.itemconfigure(self.win, width=e.width))
        self.canvas.configure(yscrollcommand=self.sb.set)
        self.sb.pack(side="right", fill="y")
        self.canvas.pack(side="left", fill="both", expand=True)
        self.sections = []

    def section(self, title, collapsed=None, chip=True):
        s = Section(self, title, collapsed, chip)
        self.sections.append(s)
        if chip:
            ttk.Button(self.chips, text=title, style="Chip.TButton", cursor="hand2",
                       command=lambda: self.scroll_to(s))
        return s

    def find(self, title):
        return next((s for s in self.sections if s.title == title), None)

    def scroll_to(self, s, widget=None):
        if s.collapsed:
            s.toggle(True)
        self.canvas.update_idletasks()
        h = max(1, self.body.winfo_height())
        y = s.frame.winfo_y()
        if widget is not None:
            try:
                y = widget.winfo_rooty() - self.body.winfo_rooty()
            except tk.TclError:
                pass
        self.canvas.yview_moveto(max(0, y - 6) / h)

    def top_(self):
        self.canvas.yview_moveto(0)


# ---- the shell mixin ----------------------------------------------------------------------------------------
class ShellUI:
    # (tab, title, method, order[, {"goto": (tab, section), "collapsed": bool}])
    CORE_SECTIONS = (
        ("home", "Call", "_tile_call", 10),
        ("home", "People", "_tile_people", 40, {"goto": ("people", None)}),
        ("home", "Connections", "_tile_connections", 50, {"goto": ("settings", "Discord")}),
        ("home", "Calm + spotlight", "_sec_calm", 100, {"collapsed": True}),
        ("home", "In the call", "_sec_call", 105),
        ("home", "Test people", "_sec_test_people", 110, {"collapsed": True}),
        ("home", "Log", "_sec_log", 120, {"collapsed": True}),
        ("people", "People", "_sec_people", 10),
        ("people", "Groups", "_sec_groups", 20),
        ("person", "Basics", "_person_basics", 10),
        ("person", "Pictures", "_person_pictures", 20),
        ("person", "Framing", "_person_framing", 30),
        ("person", "Motion override", "_person_motion", 40, {"collapsed": True}),
        ("person", "Moderation: ban + gifts", "_person_gifts", 50, {"collapsed": True}),
        ("look", "Layout", "_sec_layout", 10),
        ("look", "Names", "_sec_names", 20),
        ("look", "Framing", "_sec_framing", 30),
        ("look", "Edge effects", "_sec_effects", 40),
        ("look", "Motion override", "_sec_motion", 50, {"collapsed": True}),
        ("settings", "Discord", "_sec_discord", 10),
        ("settings", "OBS", "_sec_obs", 20),
        ("settings", "Plugins", "_sec_plugins", 30),
        ("settings", "Updates", "_sec_updates", 35),
        ("settings", "App", "_sec_app", 40),
    )

    # ---- building -------------------------------------------------------------------------------------
    def _build_shell(self):
        self.mode = width_mode(max(340, self.root.winfo_width() if self.root.winfo_width() > 1 else 480))
        self._mode_hooks = []
        self._cards = []                  # every card (for reflow)
        self._syncs = {}                  # (store id, key) -> [refresh fns]
        self._index = []                  # search entries
        self._search_cards = []
        self._fits = []                   # wrap fitters, re-run when a page is shown
        self.person_uid = None
        self._tab = None
        self._back, self._fwd, self._nav_lock = [], [], False
        self._tilt_at = 0.0

        # search box (always visible, above the tabs)
        sf = tk.Frame(self.root, bg=BG)
        sf.pack(fill="x", padx=12, pady=(0, 6))
        self.search_var = tk.StringVar()
        box = tk.Frame(sf, bg=FIELD, highlightbackground=BORDER, highlightthickness=1)
        box.pack(fill="x")
        tk.Label(box, text="⌕", bg=FIELD, fg=DIM, font=(FONT, FS + 1)).pack(side="left", padx=(8, 2))
        self.search_entry = tk.Entry(box, textvariable=self.search_var, bg=FIELD, fg=FG, insertbackground=FG,
                                     relief="flat", font=(FONT, FS), highlightthickness=0)
        self.search_entry.pack(side="left", fill="x", expand=True, ipady=4)
        self._search_clear = tk.Label(box, text="✕", bg=FIELD, fg=DIM, cursor="hand2", padx=8)
        self._search_clear.bind("<Button-1>", lambda _e: self.search_var.set(""))
        self._search_hint = tk.Label(box, text="Search settings", bg=FIELD, fg=DIM, font=(FONT, FS))
        self._search_hint.place(x=28, rely=0.5, anchor="w")
        self._search_hint.bind("<Button-1>", lambda _e: self.search_entry.focus_set())
        self.search_var.trace_add("write", lambda *_a: self._search_later())
        self.search_entry.bind("<Escape>", lambda _e: self.search_var.set(""))
        self._search_job = None

        # tab bar
        bar = tk.Frame(self.root, bg=BG)
        bar.pack(fill="x", padx=12)
        self.tab_btns = {}
        for i, (key, icon, name) in enumerate(TABS):
            bar.columnconfigure(i, weight=1, uniform="tabs")
            b = tk.Label(bar, bg=BG, fg=DIM, font=(FONT, FS), pady=7, cursor="hand2")
            b.grid(row=0, column=i, sticky="ew")
            b.bind("<Button-1>", lambda _e, k=key: self.goto(k))
            b.bind("<Enter>", lambda _e, b=b, k=key: k != self._tab and b.configure(fg=FG))
            b.bind("<Leave>", lambda _e, b=b, k=key: k != self._tab and b.configure(fg=DIM))
            Tip(b, lambda n=name: n if self.mode == NARROW else "")
            self.tab_btns[key] = b

        self.content = tk.Frame(self.root, bg=PANEL)
        self.content.pack(fill="both", expand=True, padx=12, pady=(0, 12))
        self.pages = {k: Page(self, self.content) for k, _i, _n in TABS}
        self.pages["person"] = Page(self, self.content)
        self.search_page = Page(self, self.content, chips=False)
        self._person_head()

        specs = self._all_sections()
        for tab in [k for k, _i, _n in TABS] + ["person"]:
            for spec in sorted((s for s in specs if s["tab"] == tab), key=lambda s: s["order"]):
                self._build_section(spec)
        for key in ("stage", "remote"):
            if not self.pages[key].sections:
                s = self.pages[key].section("Nothing here", chip=False)
                tk.Label(s.body, text="This tab is filled by plugins. Turn them on in Settings → Plugins.",
                         bg=PANEL, fg=DIM, font=(FONT, FS), justify="left", anchor="w",
                         wraplength=300).pack(fill="x")
        self._draw_tabs()
        self.goto("home")
        self.root.bind("<Configure>", self._shell_resized, add="+")
        self.root.bind_all("<MouseWheel>", self._wheel, add="+")
        # back / forward like Discord and browsers: mouse side buttons, or tilting the wheel
        for n, fn in ((4, self.nav_back), (5, self.nav_forward), (8, self.nav_back), (9, self.nav_forward)):
            try:
                self.root.bind_all(f"<Button-{n}>", lambda _e, fn=fn: fn(), add="+")
            except tk.TclError:
                pass
        self.root.bind_all("<Shift-MouseWheel>", self._tilt, add="+")
        self.root.bind_all("<Alt-Left>", lambda _e: self.nav_back(), add="+")
        self.root.bind_all("<Alt-Right>", lambda _e: self.nav_forward(), add="+")
        # the wheel over a dropdown scrolls the page instead of changing its value by accident
        self.root.bind_class("TCombobox", "<MouseWheel>", lambda e: (self._wheel(e), "break")[1])
        self.root.after(1000, self._home_tick)

    def _all_sections(self):
        out = []

        def add(spec, owner, order_base=0):
            tab, title, meth, order = spec[:4]
            opts = spec[4] if len(spec) > 4 else {}
            out.append({"tab": tab, "title": title, "meth": meth, "order": order + order_base,
                        "owner": owner, **opts})
        for spec in self.CORE_SECTIONS:
            add(spec, "Callbox")
        for p in self.plugins_on:
            for spec in getattr(p, "sections", None) or []:
                add(spec, p.name)
            for title, meth in getattr(p, "tabs", None) or []:      # old plugins: tabs become Stage sections
                out.append({"tab": "stage", "title": title, "meth": meth, "order": 900 + p.order,
                            "owner": p.name, "legacy": True})
        return out

    def _build_section(self, spec):
        tab = spec["tab"]
        if tab == "home" and spec["order"] < 100:
            return self._build_tile(spec)
        page = self.pages[tab]
        s = page.section(spec["title"], collapsed=spec.get("collapsed"))
        self._index.append({"tab": tab, "section": spec["title"], "label": spec["title"], "line": "",
                            "words": spec.get("words", ""), "def": None})
        try:
            if spec.get("legacy"):
                w = getattr(self, spec["meth"])(s.body)
                if w is not None:
                    w.pack(fill="x")
            else:
                s.on_show = getattr(self, spec["meth"])(s)
        except Exception as e:
            self.log(f"{spec['owner']}: the {spec['title']} section couldn't be built: {e}")
            import traceback
            self.log(traceback.format_exc().splitlines()[-2].strip())
        return s

    # ---- Home tiles -------------------------------------------------------------------------------------
    def _build_tile(self, spec):
        page = self.pages["home"]
        if not hasattr(self, "_tiles"):
            self._tiles = []
            self.tile_grid = tk.Frame(page.body, bg=PANEL)
            self.tile_grid.pack(fill="x", padx=(14, 10), pady=(10, 4))
            self._mode_hooks.append(self._regrid_tiles)
        t = tk.Frame(self.tile_grid, bg=TILE, padx=12, pady=10)
        head = tk.Frame(t, bg=TILE)
        head.pack(fill="x")
        tk.Label(head, text=spec["title"], bg=TILE, fg=FG, font=(FONT_B, FS + 1)).pack(side="left")
        goto = spec.get("goto")
        if goto:
            g = tk.Label(head, text="Go to →", bg=TILE, fg=ACCENT, font=(FONT, FS - 1), cursor="hand2")
            g.pack(side="right")
            g.bind("<Button-1>", lambda _e: self.goto(*goto))
        body = tk.Frame(t, bg=TILE)
        body.pack(fill="both", expand=True, pady=(6, 0))
        tile = {"frame": t, "refresh": None, "title": spec["title"]}
        try:
            tile["refresh"] = getattr(self, spec["meth"])(body)
        except Exception as e:
            self.log(f"{spec['owner']}: the {spec['title']} tile couldn't be built: {e}")
        on_surface(t, "Tile.")
        self._tiles.append(tile)
        self._index.append({"tab": "home", "section": None, "label": spec["title"] + " tile",
                            "line": "Home", "words": "", "def": None})
        self._regrid_tiles()

    def _regrid_tiles(self, *_a):
        cols = 2 if self.mode == WIDE else 1
        for c in range(2):
            self.tile_grid.columnconfigure(c, weight=1 if c < cols else 0, uniform="tiles" if c < cols else "")
        for i, t in enumerate(self._tiles):
            t["frame"].grid(row=i // cols, column=i % cols, sticky="nsew",
                            padx=(0 if i % cols == 0 else 6, 0), pady=(0, 6))

    def _home_tick(self):
        if self._tab == "home" and self.root.state() == "normal":
            for t in getattr(self, "_tiles", []):
                if t["refresh"]:
                    try:
                        t["refresh"]()
                    except Exception:
                        pass
        self.root.after(1000, self._home_tick)

    def tile_text(self, parent, text="", dim=False, var=None):
        lbl = tk.Label(parent, text=text, textvariable=var, bg=TILE, fg=DIM if dim else FG,
                       font=(FONT, FS - (1 if dim else 0)), anchor="w", justify="left")
        lbl.pack(fill="x")
        self.wrap(lbl, 60, half=True)
        return lbl

    # ---- tabs + navigation ------------------------------------------------------------------------------
    def _draw_tabs(self):
        for key, icon, name in TABS:
            b = self.tab_btns[key]
            sel = key == self._tab
            b.configure(text=icon if self.mode == NARROW else f"{icon} {name}",
                        bg=PANEL if sel else BG, fg=ACCENT if sel else DIM,
                        font=(FONT_B if sel else FONT, FS + (3 if self.mode == NARROW else 0)))

    def _show_page(self, page):
        for p in list(self.pages.values()) + [self.search_page]:
            if p is not page:
                p.frame.pack_forget()
        page.frame.pack(fill="both", expand=True)
        self.root.after_idle(self._refit)

    def _refit(self):
        for fn in list(self._fits):
            try:
                fn()
            except tk.TclError:
                self._fits.remove(fn)

    # ---- back / forward ----------------------------------------------------------------------------------
    def _where(self):
        return ("person", self.person_uid) if self.pages["person"].frame.winfo_ismapped() else (self._tab, None)

    def _remember(self, new):
        if self._nav_lock or self._tab is None:
            return
        cur = self._where()
        if cur != new:
            self._back.append(cur)
            del self._back[:-30]
            self._fwd.clear()

    def _go_to_place(self, place):
        self._nav_lock = True
        try:
            tab, uid = place
            if tab == "person" and uid:
                self.open_person(uid)
            else:
                self.goto(tab or "home")
        finally:
            self._nav_lock = False

    def nav_back(self):
        if self._back:
            self._fwd.append(self._where())
            self._go_to_place(self._back.pop())

    def nav_forward(self):
        if self._fwd:
            self._back.append(self._where())
            self._go_to_place(self._fwd.pop())

    def _tilt(self, e):
        """The wheel tilted sideways: left = back, right = forward (once per tilt, not per tick)."""
        import time as _t
        now = _t.time()
        if now - self._tilt_at < 0.6:
            return
        self._tilt_at = now
        (self.nav_back if e.delta > 0 else self.nav_forward)()

    def goto(self, tab, section=None, widget=None):
        """Show a tab (and scroll to one of its sections)."""
        if tab != "person":
            self._remember((tab, None))
        if self.search_var.get() and tab != "_search":
            self.search_var.set("")
        if tab == "person":
            page = self.pages["person"]
            self._tab = "people"
        else:
            self._tab = tab
            page = self.pages[tab]
            if tab == "people":
                self.person_uid = None
        self._draw_tabs()
        self._show_page(page)
        for s in page.sections:
            if s.on_show and tab not in ("home", "person"):
                try:
                    s.on_show()
                except Exception as e:
                    self.log(f"{s.title}: {e}")
        if section:
            s = page.find(section)
            if s:
                self.root.after(30, lambda: page.scroll_to(s, widget))

    # ---- person page --------------------------------------------------------------------------------------
    def _person_head(self):
        page = self.pages["person"]
        row = tk.Frame(page.top, bg=PANEL)
        row.pack(fill="x", side="top", pady=(0, 6))
        back = ttk.Button(row, text="← Back", style="Small.TButton", command=lambda: self.goto("people"))
        back.pack(side="left")
        self.person_title = tk.StringVar()
        lbl = tk.Label(row, textvariable=self.person_title, bg=PANEL, fg=FG, font=(FONT_B, FS + 3), anchor="w")
        lbl.pack(side="left", padx=10, fill="x", expand=True)

    def open_person(self, uid, section=None):
        if not uid:
            return
        self._remember(("person", uid))
        self.person_uid = uid
        me = self.last_snap.get("self_id")
        name = self.users.display_name(uid, self._discord_name(uid)) or uid
        self.person_title.set(name + ("  (you)" if uid == me else ""))
        self.goto("person", section)
        page = self.pages["person"]
        if not section:
            page.top_()
        for s in page.sections:
            if s.on_show:
                try:
                    s.on_show()
                except Exception as e:
                    self.log(f"{s.title}: {e}")

    # ---- reflow ---------------------------------------------------------------------------------------------
    def _shell_resized(self, e):
        if e.widget is not self.root:
            return
        m = width_mode(e.width)
        if m != self.mode:
            self.mode = m
            self._draw_tabs()
            for fn in list(self._mode_hooks):
                try:
                    fn(m)
                except Exception:
                    pass
            for c in list(self._cards):
                c["regrid"]()

    def wrap(self, label, margin=40, half=False):
        """Keep a label's text wrapped to the width it has (so nothing runs off the side)."""
        def fit(_e=None):
            if not shown(label):
                return
            try:
                w = label.master.winfo_width()
            except tk.TclError:
                return
            if w > 1:
                label.configure(wraplength=max(120, w - margin))
        label.master.bind("<Configure>", fit, add="+")
        self._fits.append(fit)
        return label

    def _wheel(self, e):
        """Mouse wheel scrolls the page under the pointer (lists and text boxes scroll themselves)."""
        w = e.widget
        try:
            cls = w.winfo_class()
        except (tk.TclError, AttributeError):
            return
        if cls in ("Text", "Listbox", "Treeview"):
            try:
                if tuple(w.yview()) != (0.0, 1.0):
                    return
            except Exception:
                pass
        if cls in ("TScale", "Scale"):
            return
        name = str(w)
        for p in list(self.pages.values()) + [self.search_page]:
            if p.frame.winfo_ismapped() and name.startswith(str(p.frame)):
                first, last = p.canvas.yview()
                if (first, last) != (0.0, 1.0):
                    p.canvas.yview_scroll(-1 if e.delta > 0 else 1, "units")
                return

    # ---- setting cards ----------------------------------------------------------------------------------
    def cards(self, section, store, defs, tab=None):
        """Builds one card per definition into section (Advanced ones under its Advanced toggle) and
        adds them to search. Returns {key: refresh fn}."""
        tab = tab or self._tab_of(section)
        out = {}
        for d in defs:
            if "head" in d:
                parent = section.body
                tk.Label(parent, text=d["head"], bg=PANEL, fg=ACCENT, font=(FONT_B, FS),
                         anchor="w").pack(fill="x", pady=(10, 0))
                continue
            parent = section.adv_body() if d["adv"] else section.body
            out[d["key"]] = self._card(parent, store, d)
            self._index.append({"tab": tab, "section": section.title, "label": d["label"], "line": d["line"],
                                "words": d.get("words", "") + " " + d.get("tip", ""), "def": d, "store": store,
                                "adv": d["adv"]})
        return out

    def _tab_of(self, section):
        for k, p in self.pages.items():
            if section.page is p:
                return k
        return "home"

    def _changed(self, store, d):
        if d["kind"] == "custom":
            return False
        try:
            return store.get(d["key"]) != store.default(d["key"])
        except Exception:
            return False

    def _card(self, parent, store, d, search=False):
        c = tk.Frame(parent, bg=PANEL)
        c.pack(fill="x")
        inner = tk.Frame(c, bg=PANEL, pady=7)
        inner.pack(fill="x")
        tk.Frame(c, bg=mix(PANEL, BORDER, 0.5), height=1).pack(fill="x")
        inner.columnconfigure(0, weight=1)
        top = tk.Frame(inner, bg=PANEL)
        title = tk.Label(top, text=d["label"], bg=PANEL, fg=FG, font=(FONT, FS), anchor="w", justify="left")
        title.pack(side="left")
        dot = tk.Label(top, text="●", bg=PANEL, fg=ACCENT, font=(FONT, FS - 2), cursor="hand2")
        Tip(dot, lambda: f"Changed from the default ({self._fmt_val(d, store.default(d['key']))}). Click to reset.")
        if d["tip"]:
            info = tk.Label(top, text="ⓘ", bg=PANEL, fg=DIM, font=(FONT, FS), cursor="question_arrow")
            info.pack(side="left", padx=(6, 0))
            Tip(info, d["tip"])
        line = None
        if d["line"]:
            line = tk.Label(inner, text=d["line"], bg=PANEL, fg=DIM, font=(FONT, FS - 1), anchor="w", justify="left")
        ctl, refresh = self._control(inner, store, d)
        k = d["kind"]
        small = k in ("bool",)

        def regrid():
            wide = self.mode == WIDE or small
            top.grid(row=0, column=0, sticky="w")
            if line is not None:
                line.grid(row=1, column=0, sticky="w")
            if wide:
                ctl.grid(row=0, column=1, rowspan=2, sticky="e", padx=(10, 0))
            else:
                ctl.grid(row=2, column=0, columnspan=2, sticky="ew" if k in ("str", "secret") or d["rng"] else "w",
                         pady=(4, 0))
            fit()

        def fit(_e=None):
            if line is None or not shown(inner):
                return
            w = inner.winfo_width()
            if w <= 1:
                return
            room = w - (ctl.winfo_reqwidth() + 16 if (self.mode == WIDE or small) else 0)
            line.configure(wraplength=max(120, room))
            title.configure(wraplength=max(100, room - 40))
        inner.bind("<Configure>", fit, add="+")
        self._fits.append(fit)

        def show_dot():
            if self._changed(store, d):
                dot.pack(side="left", padx=(6, 0), after=title)
            else:
                dot.pack_forget()

        def reset(_e=None):
            self._set(store, d, store.default(d["key"]))

        dot.bind("<Button-1>", reset)
        sync_key = (store.id, d["key"])

        def sync():
            try:
                refresh()
                show_dot()
            except tk.TclError:
                pass
        self._syncs.setdefault(sync_key, []).append(sync)
        if search:
            self._search_cards.append((sync_key, sync))
        rec = {"regrid": regrid, "frame": c}
        self._cards.append(rec)
        if search:
            rec["search"] = True
        regrid()
        show_dot()
        return sync

    def _fmt_val(self, d, v):
        if d["kind"] == "bool":
            return "on" if v else "off"
        if d["fmt"] and isinstance(v, (int, float)):
            return d["fmt"](v)
        return str(v) if v not in ("", None) else "blank"

    def _set(self, store, d, v, final=True):
        """Saves a value and refreshes every card showing it (the search copy too)."""
        try:
            store.put(d["key"], v, final)
        except Exception as e:
            self.log(f"Couldn't save {d['label']}: {e}")
        if final:
            for fn in list(self._syncs.get((store.id, d["key"]), [])):
                fn()

    def _control(self, parent, store, d):
        k, key = d["kind"], d["key"]
        cur = lambda: store.get(key)
        if k == "custom":
            w = d["build"](parent)
            return w, (lambda: None)
        if k == "bool":
            var = tk.BooleanVar(value=bool(cur()))
            w = ttk.Checkbutton(parent, variable=var, command=lambda: self._set(store, d, bool(var.get())))
            return w, lambda: var.set(bool(cur()))
        if k == "choice":
            var = tk.StringVar(value=str(cur()))
            w = ttk.Combobox(parent, textvariable=var, values=d["choices"], state="readonly",
                             width=max(8, max(len(str(c)) for c in d["choices"]) + 2))
            w.bind("<<ComboboxSelected>>", lambda _e: self._set(store, d, var.get()))
            return w, lambda: var.set(str(cur()))
        if k in ("int", "float") and d["rng"]:
            lo, hi = d["rng"]
            step = d["step"] or (1 if k == "int" else round((hi - lo) / 100, 4))
            fmt = d["fmt"] or (lambda v: f"{v:g}")
            f = tk.Frame(parent, bg=PANEL)
            var = tk.DoubleVar(value=float(cur() or 0))
            txt = tk.Label(f, bg=PANEL, fg=ACCENT, font=(FONT, FS - 1), width=7, anchor="e")
            txt.pack(side="right")
            sc = ttk.Scale(f, from_=lo, to=hi, variable=var, length=170)
            sc.pack(side="left", fill="x", expand=True)

            def val():
                v = round(round(float(var.get()) / step) * step, 4)
                v = max(lo, min(hi, v))
                return int(round(v)) if k == "int" else v

            def drag(_x=None):
                v = val()
                txt.configure(text=fmt(v))
                if store.live:
                    self._set(store, d, v, final=False)

            def release(_e=None):
                v = val()
                if v != cur():
                    self._set(store, d, v)

            def refresh():
                var.set(float(cur() or 0))
                txt.configure(text=fmt(cur() if cur() is not None else 0))
            sc.configure(command=drag)
            sc.bind("<ButtonRelease-1>", release)
            sc.bind("<KeyRelease>", release)
            refresh()
            return f, refresh
        if k == "color":
            f = tk.Frame(parent, bg=PANEL)
            var = tk.StringVar(value=str(cur()))
            sw = tk.Label(f, bg=str(cur()) if str(cur()).startswith("#") else FIELD, width=3, cursor="hand2",
                          highlightbackground=BORDER, highlightthickness=1)
            sw.pack(side="left", padx=(0, 6), fill="y")
            e = ttk.Entry(f, textvariable=var, width=9)
            e.pack(side="left")

            def typed(_e=None):
                v = var.get().strip()
                v = v if v.startswith("#") else "#" + v
                if len(v) == 7 and all(ch in "0123456789abcdefABCDEF" for ch in v[1:]):
                    if v.lower() != str(cur()).lower():
                        self._set(store, d, v.lower())
                else:
                    var.set(str(cur()))

            def pick(_e=None):
                c = colorchooser.askcolor(color=str(cur()), parent=self.root, title=d["label"])[1]
                if c:
                    self._set(store, d, c.lower())
            sw.bind("<Button-1>", pick)
            e.bind("<Return>", typed)
            e.bind("<FocusOut>", typed)

            def refresh():
                var.set(str(cur()))
                try:
                    sw.configure(bg=str(cur()))
                except tk.TclError:
                    pass
            return f, refresh
        # free text / numbers without a range
        var = tk.StringVar(value=str(cur()))
        w = ttk.Entry(parent, textvariable=var, show="•" if k == "secret" else "",
                      width=8 if k in ("int", "float") else 22)
        conv = {"int": int, "float": float}.get(k, str)

        def commit(_e=None):
            raw = var.get().strip()
            try:
                v = conv(raw) if (raw != "" or conv is str) else cur()
                if k == "int" and conv is int and raw and "." in raw:
                    v = int(float(raw))
            except ValueError:
                var.set(str(cur()))
                return
            if v != cur():
                self._set(store, d, v)
        w.bind("<Return>", commit)
        w.bind("<FocusOut>", commit)
        return w, lambda: var.set(str(cur()))

    # ---- search -------------------------------------------------------------------------------------------
    def index_item(self, tab, section, label, line="", words=""):
        """Lets search find a button or list that isn't a setting card (it jumps there)."""
        self._index.append({"tab": tab, "section": section, "label": label, "line": line, "words": words,
                            "def": None})

    def _search_later(self):
        q = self.search_var.get()
        if q:
            self._search_hint.place_forget()
            self._search_clear.pack(side="right")
        else:
            self._search_hint.place(x=28, rely=0.5, anchor="w")
            self._search_clear.pack_forget()
        if self._search_job:
            self.root.after_cancel(self._search_job)
        self._search_job = self.root.after(180, self._run_search)

    def _run_search(self):
        self._search_job = None
        q = self.search_var.get().strip().lower()
        page = self.search_page
        # forget the old search cards
        for key, fn in self._search_cards:
            lst = self._syncs.get(key, [])
            if fn in lst:
                lst.remove(fn)
        self._search_cards = []
        self._cards = [c for c in self._cards if not c.get("search")]
        for w in page.body.winfo_children():
            w.destroy()
        page.sections = []
        if not q:
            self.goto(self._tab or "home")
            return
        words = q.split()
        hits = []
        for e in self._index:
            hay = " ".join(str(x) for x in (e["label"], e["line"], e["section"] or "", e["words"],
                                            TAB_NAMES.get(e["tab"], e["tab"]))).lower()
            if all(w in hay for w in words):
                hits.append(e)
        self._draw_tabs_none()
        self._show_page(page)
        page.top_()
        if not hits:
            s = page.section(f"Nothing matches \"{q}\"", chip=False)
            return
        groups = {}
        for e in hits:
            where = TAB_NAMES.get(e["tab"], "People › a person" if e["tab"] == "person" else e["tab"])
            groups.setdefault(where + (f" › {e['section']}" if e["section"] and e["section"] != e["label"] else ""), []).append(e)
        for where, items in groups.items():
            s = page.section(where, chip=False)
            for e in items:
                if e["def"] is not None and e["tab"] != "person":
                    self._card(s.body, e["store"], e["def"], search=True)
                else:
                    r = tk.Frame(s.body, bg=PANEL, pady=6)
                    r.pack(fill="x")
                    r.columnconfigure(0, weight=1)
                    tk.Label(r, text=e["label"], bg=PANEL, fg=FG, font=(FONT, FS), anchor="w").grid(row=0, column=0, sticky="w")
                    if e["tab"] == "person":
                        txt = "Open someone in People"
                        cmd = lambda: self.goto("people")
                    else:
                        txt = "Go to →"
                        cmd = lambda e=e: self.goto(e["tab"], e["section"])
                    g = tk.Label(r, text=txt, bg=PANEL, fg=ACCENT, font=(FONT, FS - 1), cursor="hand2")
                    g.grid(row=0, column=1, sticky="e")
                    g.bind("<Button-1>", lambda _e, c=cmd: c())

    def _draw_tabs_none(self):
        for key, icon, name in TABS:
            self.tab_btns[key].configure(text=icon if self.mode == NARROW else f"{icon} {name}", bg=BG, fg=DIM,
                                         font=(FONT, FS + (3 if self.mode == NARROW else 0)))

    # ---- small helpers for section builders ----------------------------------------------------------------
    def flow(self, parent, bg=PANEL):
        f = Flow(parent, bg=bg)
        f.pack(fill="x", pady=(4, 2))
        return f

    def note(self, parent, text, bg=PANEL, var=None):
        lbl = tk.Label(parent, text=text, textvariable=var, bg=bg, fg=DIM, font=(FONT, FS - 1),
                       anchor="w", justify="left")
        lbl.pack(fill="x", pady=(2, 0))
        return self.wrap(lbl, 10)

    def slot(self, parent, label, var, browse, clear, test=None, line="", tab=None, section=None, words=""):
        """A file-picker slot: name, what it takes (formats + size), current file, Browse / Clear (/ Test)."""
        r = tk.Frame(parent, bg=PANEL, pady=4)
        r.pack(fill="x")
        tk.Label(r, text=label, bg=PANEL, fg=FG, font=(FONT, FS), anchor="w").pack(fill="x")
        if line:
            self.note(r, line)
        fl = Flow(r, bg=PANEL)
        fl.pack(fill="x", pady=(3, 0))
        tk.Label(fl, textvariable=var, bg=PANEL, fg=ACCENT, font=(FONT, FS - 1))
        ttk.Button(fl, text="Browse…", style="Small.TButton", command=browse)
        ttk.Button(fl, text="Clear", style="Small.TButton", command=clear)
        if test:
            ttk.Button(fl, text="Test", style="Small.TButton", command=test)
        if tab:
            self.index_item(tab, section, label, line, "file picture sound " + words)
        return r

    def row_label(self, parent, text, bg=PANEL):
        lbl = tk.Label(parent, text=text, bg=bg, fg=FG, font=(FONT, FS), anchor="w")
        lbl.pack(fill="x", pady=(8, 0))
        return lbl

    def cfg_store(self, sec, live=True, on_set=None):
        """Settings in config.json → sec."""
        from .config import DEFAULTS

        def put(key, val, final):
            self.cfg.update(sec, save=final, **{key: val})
            if on_set:
                on_set(key, final)
            else:
                self._on_setting(sec, key)
        return Store("cfg:" + sec, lambda k: self.cfg.get(sec, k), put,
                     lambda k: DEFAULTS.get(sec, {}).get(k), live=live)

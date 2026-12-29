"""Stage → Springy layout."""
import os
import threading
import time
import tkinter as tk
from tkinter import messagebox, ttk

from callbox.obs_setup import OBS, OBSError
from callbox.theme import T

SCRIPT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "flex-layout.lua")
REGION, ELEMENT = "flex_layout_region", "flex_layout_element"
PANEL, FIELD, FG, DIM = T["panel"], T["field"], T["fg"], T["dim"]
FONT, FS = T["font"], T["font_size"]

# what each choice sets on a source's Layout Element filter
ROLES = {
    "Leave alone": None,
    "Main (middle, always there)": {"priority": 1, "position": "center", "keep": True},
    "Right side": {"priority": 2, "position": "right"},
    "Left side": {"priority": 2, "position": "left"},
    "Top": {"priority": 3, "position": "top"},
    "Bottom": {"priority": 3, "position": "bottom"},
    "Call strip (bottom, edge to edge)": {"priority": 3, "position": "bottom", "span": "canvas", "match_browser": True},
}
READ_ONLY = ("width", "height", "sourceWidth", "sourceHeight")


def settable(tr):
    """A transform OBS will take back (it reports a few things that can't be set)."""
    out = {k: v for k, v in tr.items() if k not in READ_ONLY}
    if out.get("boundsType") == "OBS_BOUNDS_NONE":
        out.pop("boundsWidth", None)
        out.pop("boundsHeight", None)
    return out


def loaded(o):
    return REGION in o.req("GetSourceFilterKindList").get("sourceFilterKinds", [])


def look(o, scene):
    """(is it on this scene, [(source, is it arranged)]) front to back."""
    on = any(f["filterKind"] == REGION for f in o.req("GetSourceFilterList", sourceName=scene)["filters"])
    out, seen = [], set()
    for it in reversed(o.req("GetSceneItemList", sceneName=scene)["sceneItems"]):
        n = it["sourceName"]
        if n not in seen:
            seen.add(n)
            has = any(f["filterKind"] == ELEMENT for f in o.req("GetSourceFilterList", sourceName=n)["filters"])
            out.append((n, has))
    return on, out


def put_on(o, scene, picks):
    """picks: {source: role settings}. Adds the filters. Returns where everything was, for take_off()."""
    was = {}
    for it in o.req("GetSceneItemList", sceneName=scene)["sceneItems"]:
        if it["sourceName"] in picks:
            was[str(it["sceneItemId"])] = settable(it["sceneItemTransform"])
    for name, cfg in picks.items():
        old = [f for f in o.req("GetSourceFilterList", sourceName=name)["filters"] if f["filterKind"] == ELEMENT]
        if old:
            o.req("SetSourceFilterSettings", sourceName=name, filterName=old[0]["filterName"],
                  filterSettings=dict(cfg, active=True))
        else:
            o.req("CreateSourceFilter", sourceName=name, filterName="Layout Element", filterKind=ELEMENT,
                  filterSettings=cfg)
    if not any(f["filterKind"] == REGION for f in o.req("GetSourceFilterList", sourceName=scene)["filters"]):
        o.req("CreateSourceFilter", sourceName=scene, filterName="Layout Region", filterKind=REGION, filterSettings={})
    return was


def take_off(o, scene, was):
    """Removes the scene's Layout Region (which is what moves things), then puts everything back."""
    for f in o.req("GetSourceFilterList", sourceName=scene)["filters"]:
        if f["filterKind"] == REGION:
            o.req("RemoveSourceFilter", sourceName=scene, filterName=f["filterName"])
    time.sleep(0.3)
    here = {str(i["sceneItemId"]) for i in o.req("GetSceneItemList", sceneName=scene)["sceneItems"]}
    for iid, tr in (was or {}).items():
        if iid in here:
            o.req("SetSceneItemTransform", sceneName=scene, sceneItemId=int(iid), sceneItemTransform=tr)


class LayoutMixin:
    def _sec_layout_plugin(self, s):
        self.note(s.body, "Arranges a scene by itself: show or hide something and the rest slide over to use the space. "
                          "It takes over where things sit, so try it on a copy of your scene first.")
        self.row_label(s.body, "1. Load the script into OBS")
        self.note(s.body, "In OBS open Tools → Scripts, press +, paste the path below into the file name box and open it. "
                          "You only do this once.")
        fl = self.flow(s.body)
        ttk.Button(fl, text="Copy the script's path", command=lambda: self._copy(SCRIPT))
        ttk.Button(fl, text="Check OBS", style="Accent.TButton", command=self._ly_check)
        self.ly_status = self.note(s.body, "")
        self.ly_box = tk.Frame(s.body, bg=PANEL)
        self.ly_box.pack(fill="x")
        self.index_item("stage", "Springy layout", "Springy layout", "put it on a scene, take it off",
                        "flex arrange slide spring physics")

    def _ly_run(self, fn, done):
        """fn(OBS connection) off the window's thread, then done(result). Problems go to the status line."""
        args = [self.cfg.get("obs", k) for k in ("host", "port", "password")]
        self.ly_status.configure(text="Asking OBS…", fg=DIM)

        def work():
            try:
                with OBS(*args) as o:
                    res = fn(o)
                self.ui_q.put(("call", done, (res,)))
            except OBSError as e:
                self.ui_q.put(("call", self._ly_say, (str(e), T["gold"])))
        threading.Thread(target=work, daemon=True).start()

    def _ly_say(self, text, color=DIM):
        self.ly_status.configure(text=text, fg=color)

    def _ly_check(self):
        def done(r):
            ok, (names, live) = r
            for w in self.ly_box.winfo_children():
                w.destroy()
            if not ok:
                return self._ly_say("OBS doesn't have the script yet. Do step 1, then check again.", T["gold"])
            self._ly_say("✓ OBS has the script.", "#4cd47a")
            self.row_label(self.ly_box, "2. Pick a scene")
            self.ly_scene = tk.StringVar(value=live or (names[0] if names else ""))
            cb = ttk.Combobox(self.ly_box, textvariable=self.ly_scene, values=names, state="readonly")
            cb.pack(fill="x", pady=(4, 0))
            cb.bind("<<ComboboxSelected>>", lambda _e: self._ly_load())
            self.ly_rows = tk.Frame(self.ly_box, bg=PANEL)
            self.ly_rows.pack(fill="x", pady=(6, 0))
            self._ly_load()
        self._ly_run(lambda o: (loaded(o), o.scenes()), done)

    def _ly_load(self):
        scene = self.ly_scene.get()

        def done(r):
            on, sources = r
            for w in self.ly_rows.winfo_children():
                w.destroy()
            self._ly_say("It's on this scene." if on else "It isn't on this scene.")
            strip = self.cfg.get("obs", "source_name")
            self.ly_picks = {}
            for name, has in sources:
                row = tk.Frame(self.ly_rows, bg=FIELD, padx=10, pady=6)
                row.pack(fill="x", pady=2)
                tk.Label(row, text=name + ("  ·  arranged" if has else ""), bg=FIELD, fg=FG, font=(FONT, FS),
                         anchor="w").pack(fill="x")
                guess = "Call strip (bottom, edge to edge)" if name == strip and not has else "Leave alone"
                v = tk.StringVar(value=guess)
                ttk.Combobox(row, textvariable=v, values=list(ROLES), state="readonly").pack(fill="x", pady=(3, 0))
                self.ly_picks[name] = v
            self.note(self.ly_rows, "Backgrounds and overlays: leave alone. More settings are on each source in OBS: "
                                    "right-click → Filters → Layout Element.")
            fl = self.flow(self.ly_rows)
            ttk.Button(fl, text="Arrange this scene", style="Accent.TButton", command=self._ly_put_on)
            if on:
                ttk.Button(fl, text="Take it off", command=self._ly_take_off)
        self._ly_run(lambda o: look(o, scene), done)

    def _ly_saved(self):
        return self.cfg.data.setdefault("layout", {}).setdefault("before", {})

    def _ly_put_on(self):
        scene = self.ly_scene.get()
        picks = {n: ROLES[v.get()] for n, v in self.ly_picks.items() if ROLES[v.get()]}
        if not picks:
            return self._ly_say("Say where at least one source goes first.", T["gold"])
        if not messagebox.askyesno("Springy layout", f"Arrange \"{scene}\"? The {len(picks)} source"
                                   f"{'s' * (len(picks) != 1)} you picked will move. Callbox remembers where they are now, "
                                   "so Take it off can put them back.", parent=self.root):
            return

        def done(was):
            with self.cfg.lock:
                old = self._ly_saved().get(scene) or {}
                self._ly_saved()[scene] = {**was, **old}        # the first spot is the real one
                self.cfg.save()
            self._ly_load()
        self._ly_run(lambda o: put_on(o, scene, picks), done)

    def _ly_take_off(self):
        scene = self.ly_scene.get()
        was = self._ly_saved().get(scene)

        def done(_r):
            with self.cfg.lock:
                self._ly_saved().pop(scene, None)
                self.cfg.save()
            self._ly_load()
        self._ly_run(lambda o: take_off(o, scene, was), done)

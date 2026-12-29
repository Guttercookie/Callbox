"""Plugins: optional parts of Callbox that live in plugins/<id>/.

Each plugin folder has an __init__.py with `PLUGIN = Plugin(...)`. A plugin brings:
  - a mixin class: its methods become part of the app (so they can use self.cfg, self.users, ...)
  - sections: (tab, title, method name, order) entries that fill the window's 6 tabs (see ui_shell.py).
    Old-style tabs (title, method name) still work: they show up as a section on the Stage tab
  - hooks: hook name -> method name. Core calls hooks at fixed points (see HOOKS below), and plugins
    can call each other's hooks the same way, so nothing imports another plugin directly
  - web_dir + pages: files the core web server serves for it (OBS browser sources, the designer)
  - requires: plugin ids it can't work without (it's switched off if one of them is off)
  - changelog: [(version, date, [lines])], shown in What's new

Turning a plugin on or off takes a restart: the app is put together from the plugins that are on
when it starts. The Plugins tab does the restart for you.
"""
import importlib
import os
import sys
from dataclasses import dataclass, field

from .paths import PLUGINS_DIR, APP_DIR

# Every hook core calls, and what it's for. Plugins may define any of these (all optional).
HOOKS = {
    "init": "after core state exists, before the window is built",
    "started": "after the server, OBS and Discord have started",
    "publish": "(snap, members, byid, pics) -> dict merged into the page state (called under cfg.lock)",
    "local_api": "(method, path, query, body) -> (status, data) or None, for /api/... on this PC",
    "remote_api": "(uid, what, body, query) -> (status, data) or None, for phones (/api/remote/<what>)",
    "remote_me": "(uid, here, out) -> adds the plugin's part of what a phone sees",
    "sm_action": "(uid, actor, action, pid, body) -> (status, data) or None, Stage Manager actions",
    "media": "(key) -> file path or None, for /media/<key>",
    "scene": "(scene) -> the OBS program scene changed",
    "speaking": "(ids) -> who's talking changed",
    "pump": "(kind, a, b) -> a message on the UI queue core doesn't know (runs on the UI thread)",
    "call_menu": "(menu, uid) -> add items to the right-click menu in the Call tab",
    "ban_wait": "(pid) -> seconds to wait before a ban takes effect (e.g. for an animation)",
    "ban_swing": "(pid) -> play a ban animation",
    "show_prompt": "(text) -> show a QR/prompt on stream (Remote)",
    "remote_live": "() -> True if the phone remote is live right now",
    "obs_changed": "() -> the OBS connection settings changed",
    "shutdown": "the app is closing",
    "browser_sources": "(base) -> [(name, address)] OBS browser sources the plugin serves (Settings → OBS)",
    "obs_add": "(base) -> [source dicts] the setup window can add to a scene (see obs_setup.py)",
    "tray_items": "() -> [(label, action, checked fn or None, enabled fn or None)] for the tray menu",
    "discord_app_changed": "() -> the Discord app's client ID / secret changed (Settings → Discord)",
}


@dataclass
class Plugin:
    id: str
    name: str
    version: str
    description: str = ""
    mixin: type = object
    tabs: list = field(default_factory=list)       # old style: [(title, method name)], shown as Stage sections
    # 1.2.0: [(tab, title, method name, order[, {"goto": (tab, section), "collapsed": bool}])]
    # tab: home (a tile when order < 100) | people | person | look | stage | remote | settings.
    # The method gets the section (draw into section.body; section.adv_body() for Advanced things) and may
    # return a refresh callable (see callbox/ui_shell.py).
    sections: list = field(default_factory=list)
    hooks: dict = field(default_factory=dict)      # hook -> method name
    web_dir: str = ""
    pages: dict = field(default_factory=dict)      # "/venue" -> "venue.html"
    requires: list = field(default_factory=list)
    default_on: bool = True
    needs_core: str = "1.3.0"                      # oldest Callbox it works with (checked before an update)
    changelog: list = field(default_factory=list)  # [(version, date, [lines])]
    order: int = 50                                # where its tabs go (lower = further left)


def discover(log=print):
    """Every plugin folder that loads, sorted by name. A broken plugin is skipped (and logged)."""
    if APP_DIR not in sys.path:
        sys.path.insert(0, APP_DIR)
    found = []
    try:
        names = sorted(os.listdir(PLUGINS_DIR))
    except OSError:
        return found
    for name in names:
        if name.startswith(("_", ".")) or not os.path.isfile(os.path.join(PLUGINS_DIR, name, "__init__.py")):
            continue
        try:
            mod = importlib.import_module(f"plugins.{name}")
            p = getattr(mod, "PLUGIN", None)
            if isinstance(p, Plugin):
                found.append(p)
        except Exception as e:
            log(f"Plugin '{name}' couldn't load: {e}")
    found.sort(key=lambda p: (p.order, p.name))
    return found


def resolve(all_plugins, wanted):
    """Which plugins actually run: the ones switched on whose requirements are also on.
    wanted: {id: bool} from settings (missing = the plugin's default). Returns (on list, off reasons)."""
    on = {p.id: p for p in all_plugins if wanted.get(p.id, p.default_on)}
    why = {}
    changed = True
    while changed:
        changed = False
        for pid, p in list(on.items()):
            missing = [r for r in p.requires if r not in on]
            if missing:
                del on[pid]
                why[pid] = "needs " + ", ".join(missing)
                changed = True
    return [p for p in all_plugins if p.id in on], why


class HookMixin:
    """Gives the app self.hooks(name, ...) and self.hook_first(name, ...)."""
    plugins_on = []

    def hooks(self, name, *a, **k):
        out = []
        for p in self.plugins_on:
            m = p.hooks.get(name)
            if not m:
                continue
            try:
                out.append(getattr(self, m)(*a, **k))
            except Exception as e:
                self.log(f"{p.name}: {name} failed: {e}")
        return out

    def hook_first(self, name, *a, **k):
        for p in self.plugins_on:
            m = p.hooks.get(name)
            if not m:
                continue
            try:
                r = getattr(self, m)(*a, **k)
            except Exception as e:
                self.log(f"{p.name}: {name} failed: {e}")
                continue
            if r is not None:
                return r
        return None

    def plugin_on(self, pid):
        return any(p.id == pid for p in self.plugins_on)

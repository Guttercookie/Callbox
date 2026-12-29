"""Action types that effects.json can use.

Adding a new kind of action never needs this file changed: drop a .py file in
plugins/ with a register(actions) function (see plugins/example_plugin.py).
"""
import glob
import importlib.util
import os
import threading
import time

from . import config


class Actions:
    def __init__(self, obs, log):
        self.obs = obs
        self.log = log
        self.handlers = {}      # name -> fn(ctx, params)
        self.checkers = {}      # name -> fn(ctx, params) -> list of problems
        self.effects = {}
        self._busy = set()
        self._busy_lock = threading.Lock()
        self._register_builtins()
        self.load_plugins()

    # ------------------------------------------------------------ registry
    def add(self, name, handler, checker=None):
        self.handlers[name] = handler
        if checker:
            self.checkers[name] = checker

    def load_plugins(self):
        for f in sorted(glob.glob(config.path("plugins", "*.py"))):
            name = os.path.splitext(os.path.basename(f))[0]
            if name.startswith("_"):
                continue
            try:
                spec = importlib.util.spec_from_file_location(f"plugin_{name}", f)
                mod = importlib.util.module_from_spec(spec)
                spec.loader.exec_module(mod)
                mod.register(self)
                self.log(f"Plugin loaded: {name}")
            except Exception as e:
                self.log(f"Plugin {name} failed to load: {e}")

    def set_effects(self, effects):
        self.effects = {e["id"]: e for e in effects}

    # ------------------------------------------------------------ running
    def run_effect(self, effect_id, who="app"):
        """Runs an effect in the background. Returns False if it's already running."""
        eff = self.effects.get(effect_id)
        if not eff:
            self.log(f"Unknown effect: {effect_id}")
            return False
        with self._busy_lock:
            if effect_id in self._busy:
                return False
            self._busy.add(effect_id)

        def worker():
            try:
                self.log(f"▶ {eff['label']}  (by {who})")
                self.run_actions(eff["actions"], depth=0)
            except Exception as e:
                self.log(f"✖ {eff['label']} failed: {e}")
            finally:
                with self._busy_lock:
                    self._busy.discard(effect_id)

        threading.Thread(target=worker, daemon=True).start()
        return True

    def run_actions(self, actions, depth=0):
        if depth > 5:
            raise RuntimeError("effects call each other too deeply")
        ctx = {"obs": self.obs, "log": self.log, "actions": self, "depth": depth}
        for a in actions:
            t = a.get("type")
            fn = self.handlers.get(t)
            if not fn:
                raise RuntimeError(f"unknown action type '{t}'")
            fn(ctx, a)

    # ------------------------------------------------------------ setup check
    def check(self):
        """Returns {effect_id: [problems]} — empty lists mean ready to go."""
        report = {}
        ctx = {"obs": self.obs, "log": self.log, "actions": self}
        for eid, eff in self.effects.items():
            probs = []
            for a in eff["actions"]:
                t = a.get("type")
                if t not in self.handlers:
                    probs.append(f"unknown action type '{t}'")
                elif t in self.checkers:
                    try:
                        probs += self.checkers[t](ctx, a)
                    except Exception as e:
                        probs.append(str(e))
            report[eid] = probs
        return report

    # ------------------------------------------------------------ built-ins
    def _register_builtins(self):
        obs = self.obs

        def state_of(v):
            v = str(v).lower()
            return "toggle" if v == "toggle" else v in ("on", "show", "true", "1")

        # wait  {"ms": 1500}
        self.add("wait", lambda c, p: time.sleep(float(p.get("ms", 0)) / 1000))

        # scene  {"scene": "Be Right Back"}
        def scene(c, p):
            obs.call("set_current_program_scene", p["scene"])
        self.add("scene", scene,
                 lambda c, p: [] if p.get("scene") in obs.scene_names()
                 else [f"scene '{p.get('scene')}' not found"])

        # return_scene  {}  -> goes back to the scene before the last switch
        def return_scene(c, p):
            if obs.previous_scene:
                obs.call("set_current_program_scene", obs.previous_scene)
        self.add("return_scene", return_scene)

        # source  {"source": "Remote QR", "state": "show|hide|toggle", "scene": optional}
        def source(c, p):
            n = obs.set_source_visible(p["source"], state_of(p.get("state", "toggle")), p.get("scene"))
            if n == 0:
                raise RuntimeError(f"source '{p['source']}' isn't in any scene")
        self.add("source", source,
                 lambda c, p: [] if obs.items_for_source(p.get("source"), p.get("scene"))
                 else [f"source '{p.get('source')}' isn't in any scene"])

        # filter  {"source": "Main", "filter": "Zoom In", "state": "on|off|toggle"}
        #   Move-plugin filters animate when turned on, so "on" = play it.
        def filt(c, p):
            st = state_of(p.get("state", "on"))
            if st == "toggle":
                cur = obs.call("get_source_filter", p["source"], p["filter"]).filter_enabled
                st = not cur
            obs.call("set_source_filter_enabled", p["source"], p["filter"], st)
        self.add("filter", filt,
                 lambda c, p: [] if obs.filter_exists(p.get("source"), p.get("filter"))
                 else [f"filter '{p.get('filter')}' not found on '{p.get('source')}'"])

        # media  {"source": "Supernova FX", "action": "restart|play|pause|stop"}
        def media(c, p):
            act = "OBS_WEBSOCKET_MEDIA_INPUT_ACTION_" + p.get("action", "restart").upper()
            obs.call("trigger_media_input_action", p["source"], act)
        self.add("media", media,
                 lambda c, p: [] if obs.source_exists(p.get("source"))
                 else [f"media source '{p.get('source')}' not found"])

        # hotkey  {"name": "OBSBasic.StartVirtualCam"}
        self.add("hotkey", lambda c, p: obs.call("trigger_hotkey_by_name", p["name"]))

        # request  {"request": "SetInputSettings", "data": {...}}
        #   Escape hatch: any obs-websocket request, no code needed.
        self.add("request", lambda c, p: obs.raw(p["request"], p.get("data")))

        # effect  {"id": "zoom"}  -> run another effect's actions inline
        def effect(c, p):
            e = self.effects.get(p["id"])
            if not e:
                raise RuntimeError(f"no effect '{p['id']}'")
            self.run_actions(e["actions"], depth=c.get("depth", 0) + 1)
        self.add("effect", effect,
                 lambda c, p: [] if p.get("id") in self.effects else [f"no effect '{p.get('id')}'"])

        # log  {"text": "hello"}
        self.add("log", lambda c, p: self.log(str(p.get("text", ""))))

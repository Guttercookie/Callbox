"""Settings stored in data/config.json. New keys get defaults automatically,
so adding settings later never breaks an existing config file."""
import copy
import json
import os
import threading

from .paths import APP_DIR, DATA_DIR
PATH = os.path.join(DATA_DIR, "config.json")

DEFAULTS = {
    "discord": {
        "client_id": "",
        "client_secret": "",
        "redirect_uri": "http://localhost",
        "access_token": "",
        "refresh_token": "",
        "expires_at": 0,
    },
    "obs": {
        "host": "127.0.0.1",
        "port": 4455,
        "password": "",
        "source_name": "Call Strip",
    },
    "strip": {
        "port": 7781,
        # auto = show when you're in a call with at least `min_others` other people
        "mode": "auto",          # auto | show | hide
        "min_others": 1,
        "show_self": True,
        "max_size": 220,          # px, biggest a reactive gets
        "gap": 16,
        "padding": 16,
        "align": "left",          # left | center | even
        "duration_ms": 650,
        "overshoot": 1.25,        # 1.0 = no overshoot on slides
        "name_mode": "off",       # off | below | over | above
        "name_size": 18,          # px, before the strip shrinks to fit
        "name_fit": "cut",        # long names: cut (…) | shrink | widen | spill
    },
    # v0.4.0: everyone you've set up, by Discord user ID (nickname, priority, group,
    # blocked, looks), plus named groups. See core/users.py.
    "users": {
        "settings": {"default_priority": 3, "self_default_priority": 1,
                     "show_debounce_ms": 1500},
        "groups": {"main": {}},
        "people": {},
    },
    # How each reactive is framed. "self" is you, "default" is everyone else.
    # Per-person looks live on each person in "users" (v0.3.0's "people" is moved there).
    # scale = size vs. the others, zoom = crop-in, fx/fy = focus point (0..1 of the image)
    "looks": {
        "default": {"scale": 1.0, "zoom": 1.0, "fx": 0.5, "fy": 0.5},
        "self": {"scale": 1.0, "zoom": 1.0, "fx": 0.5, "fy": 0.5},
        "people": {},
    },
    # v0.5.0: venues (seat arrangements tied to OBS scenes) and the puppet look/motion.
    # Missing settings fall back to core/venues.py SETTINGS. See core/venues.py.
    "venues": {"settings": {}, "list": {}},
    # v0.11.0: the app itself (theme name from core/theme.py or themes/*.json)
    "app": {"theme": "Cookie Jar", "shortcuts_offered": False, "notify": True,
            "update_check": True,       # look for new versions on GitHub at startup (1.3.0)
            "setup_done": False},
    # Callbox 1.1: edge effects people pick on the remote. allowed = host on/off per option;
    # locks = what someone needs before an option unlocks (hours in VC with you, days using the remote).
    "effects": {"allowed": {}, "locks": {}},
    # Callbox 1.1: motion override for everyone (fields set here beat everyone's own picks)
    "motion": {"everyone": {}},
}


class Config:
    def __init__(self):
        self.lock = threading.RLock()
        self.data = self._load()

    def _load(self):
        data = copy.deepcopy(DEFAULTS)
        try:
            with open(PATH, encoding="utf-8") as f:
                saved = json.load(f)
            for sec, vals in saved.items():
                if isinstance(vals, dict):
                    data.setdefault(sec, {}).update(vals)
        except (FileNotFoundError, ValueError):
            pass
        return data

    def get(self, sec, key):
        with self.lock:
            return self.data.get(sec, {}).get(key, DEFAULTS.get(sec, {}).get(key))

    def section(self, sec):
        with self.lock:
            return dict(self.data.get(sec, {}))

    def update(self, sec, save=True, **vals):
        with self.lock:
            self.data.setdefault(sec, {}).update(vals)
            if save:
                self.save()

    def put(self, sec, key, val, save=True):
        """Set one key; works for key names update() can't take (like "self")."""
        with self.lock:
            self.data.setdefault(sec, {})[key] = val
            if save:
                self.save()

    def save(self):
        with self.lock:
            tmp = PATH + ".tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(self.data, f, indent=2)
            os.replace(tmp, PATH)

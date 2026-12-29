"""The Remote plugin's settings and files.

Settings live in Callbox's config.json under "remote" (bind() hooks this module up to it). Files that
belong to the person (effects.json, sounds, qr.png, link.txt, effect plugins) live in data/remote;
the plugin's own files (the phone page, overlays, cloudflared) live next to this package.
Missing settings get defaults, so adding settings later never breaks an existing config."""
import json
import os
import shutil

CODE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
try:
    from callbox.paths import data as _data
    APP_DIR = _data("remote")
except ImportError:                       # running on its own (tests)
    APP_DIR = os.path.join(CODE_DIR, "data")
os.makedirs(APP_DIR, exist_ok=True)
_STORE = {"get": None, "save": None}


def bind(get_section, save):
    """get_section() -> the dict in Callbox's config; save() writes Callbox's config."""
    _STORE["get"], _STORE["save"] = get_section, save

# A tiny static page: it reads which remote the sign-in came from and sends the person back there.
# It never sees a secret. bounce.html next to this package is the same page, to host your own.
BOUNCE_URL = "https://guttercookie.github.io/cam-login/"

DEFAULTS = {
    "obs": {"host": "localhost", "port": 4455, "password": ""},
    "server": {"port": 8765},
    "tunnel": {"mode": "cloudflare"},          # "cloudflare" = public link, "lan" = home wifi only
    "remote": {
        "new_link_each_session": True,
        "global_cooldown_seconds": 3,
        "per_person_cooldown_seconds": 8,
        "max_presses_per_minute_per_person": 8,
        "page_title": "Callbox Remote",
    },
    "auth": {
        "bounce_url": BOUNCE_URL,      # where Discord sends people back to (works for any Discord app)
        "client_id": "",               # Discord app (Developer Portal -> OAuth2)
        "client_secret": "",
        "min_account_age_days": 7,     # stops brand-new alt accounts; 0 = off
        "allowlist_only": False,
        "allowlist": {},               # discord id -> name
        "blocked": {},                 # old remote-only bans; 1.2.0 moves them into Callbox's one ban
        "powers": {},                  # discord id -> {"name", "cooldown": multiplier (0 = instant)}
    },
    "app": {"close_to_tray": True, "last_seen_version": ""},
    "qr": {
        "source_name": "Remote QR",
        "auto_show_seconds": 20,               # 0 = don't auto-show when the remote goes live
        "size_px": 600,
        "caption": "Scan me to mess with my camera",   # "" = plain QR, no caption
        "caption_font": "segoeuib.ttf",
    },
    "promo": {
        "enabled": True,
        "every_minutes": 10,
        "qr_seconds": 20,
        "text_with_qr": "Scan me to mess with my camera",
        # Callbox 1.1: rotate in lines about puppet effects, with an example puppet leaning in to show it off
        "rotate_fx": True,
        "lean_in": True,
        "fx_lines": [
            {"text": "Scan to give your puppet a boiling edge", "fx": {"motion": "boil"}},
            {"text": "Scan for an RGB edge on your puppet", "fx": {"color": "rgb"}},
            {"text": "Scan to make your puppet glow", "fx": {"color": "glow", "c1": "#40ffb0"}},
            {"text": "Scan for a torn-paper puppet", "fx": {"shape": "torn"}},
            {"text": "Scan to make your puppet sparkle", "fx": {"color": "pick", "c1": "#ffd24a", "flair": ["sparkles"]}},
        ],
    },
    "overlay": {"port": 8766},
    "ticker": {
        "speed_px_per_sec": 260,
        "passes": 1,
        "font": "Segoe UI",
        "font_weight": 800,
        "font_size_pct": 58,                   # % of the browser source's height
        "color_from": "#f5a040",
        "color_to": "#e0409a",
        "band_opacity": 0.72,
        "band_color": "#0d0b14",
        "edge_lines": True,
        "direction": "left",                   # left = text moves right->left; right = the other way
        "mode": "scroll",                      # scroll, or hold = slides in, sits centered, slides out
        "hold_seconds": 6,
    },
    "alerts": {
        "join_sound": True,
        "join_sound_file": "sounds/join.wav",
        "press_sound": False,
        "press_sound_file": "",
        "volume": 80,
        "popup_presses": True,
        "popup_joins": False,
    },
    "popups": {
        "position": "top-right",               # top-left, top-right, bottom-left, bottom-right
        "seconds": 5,
        "max_on_screen": 4,
        "show_avatars": True,
        "font": "Segoe UI",
        "font_weight": 700,
        "font_size_px": 30,
        "name_color": "#f5a040",
        "text_color": "#f3eee6",
        "card_color": "#0d0b14",
        "card_opacity": 0.82,
        "color_from": "#f5a040",
        "color_to": "#e0409a",
        "text_press": "{name} used {icon} {effect}",
        "text_join": "{name} joined the remote",
    },
}


def path(*parts):
    """A file that belongs to the person (data/remote/...)."""
    return os.path.join(APP_DIR, *parts)


def code_path(*parts):
    """One of the plugin's own files (web pages, cloudflared)."""
    return os.path.join(CODE_DIR, *parts)


def _merge(defaults, loaded):
    out = dict(defaults)
    for k, v in (loaded or {}).items():
        if isinstance(v, dict) and isinstance(defaults.get(k), dict):
            out[k] = _merge(defaults[k], v)
        else:
            out[k] = v
    return out


GONE = {("remote", "auto_start_with_virtual_cam"), ("auth", "required"), ("promo", "qr_only_with_sign_in"),
        ("promo", "text_without_qr"), ("popups", "anonymous_name")}   # 1.2.0: manual remote, sign-in always on


def load_config():
    if _STORE["get"]:
        sec = _STORE["get"]()
        merged = _merge(DEFAULTS, sec)
        for part, key in GONE:
            (merged.get(part) or {}).pop(key, None)
        sec.clear()
        sec.update(merged)          # the same dict stays in Callbox's config, now with every default
        _STORE["save"]()
        return sec
    p = path("config.json")
    loaded = {}
    if os.path.exists(p):
        with open(p, "r", encoding="utf-8") as f:
            loaded = json.load(f)
    return _merge(DEFAULTS, loaded)


def save_config(cfg):
    if _STORE["save"]:
        _STORE["save"]()
        return
    p = path("config.json")
    tmp = p + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(cfg, f, indent=2)
    os.replace(tmp, p)


def load_effects():
    if not os.path.exists(path("effects.json")):
        shutil.copyfile(code_path("effects.default.json"), path("effects.json"))
    with open(path("effects.json"), "r", encoding="utf-8") as f:
        data = json.load(f)
    effects = []
    for e in data.get("effects", []):
        if not e.get("id"):
            continue
        e.setdefault("label", e["id"])
        e.setdefault("icon", "")
        e.setdefault("cooldown", 10)
        e.setdefault("enabled", True)
        e.setdefault("remote", True)       # false = only usable from the app, not the link
        e.setdefault("actions", [])
        effects.append(e)
    return effects

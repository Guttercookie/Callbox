"""App themes (v0.11.0). Colors and fonts for the Callbox window, tray menu and icon tint.

Built-in themes live here; your own live as JSON files in `themes/` next to the app, so they can
be shared (send someone the file, they drop it in their themes folder). The active theme is
`app.theme` in config.json. It's read once when the app starts, so switching theme restarts
the app (the App tab does that for you).

Adding a new color later: add it to KEYS with a fallback key. Old theme files without it
just borrow the fallback, so nothing breaks.
"""
import json
import os
import re

from .paths import APP_DIR, DATA_DIR
THEMES_DIR = os.path.join(DATA_DIR, "themes")
CONFIG = os.path.join(DATA_DIR, "config.json")
DEFAULT = "Cookie Jar"

# key -> (label in the editor, fallback key when a theme doesn't set it)
KEYS = {
    "bg":        ("Window background", None),
    "panel":     ("Panels / tabs", "bg"),
    "field":     ("Inputs and lists", "panel"),
    "hover":     ("Hover / selected", "field"),
    "border":    ("Borders", "hover"),
    "fg":        ("Text", None),
    "dim":       ("Secondary text", "fg"),
    "accent":    ("Accent", None),
    "accent2":   ("Second accent", "accent"),
    "accent_fg": ("Text on accent", "bg"),
    "danger":    ("Ban / warning text", "accent2"),
    "gold":      ("Stage Manager star", "accent"),
}
FONT_KEYS = {"font": "Segoe UI", "font_bold": "Segoe UI Semibold", "font_mono": "Consolas"}

BUILTIN = {
    # purple base, orange accent, magenta from the border gradient
    "Cookie Jar": {
        "bg": "#170f22", "panel": "#21162f", "field": "#2c1f3e", "hover": "#3c2a54", "border": "#4a3566",
        "fg": "#f3ecfb", "dim": "#a898bd", "accent": "#ff8a3d", "accent2": "#e0457b",
        "accent_fg": "#1d0f12", "danger": "#ffb3b8", "gold": "#ffd08a",
    },
    # what CallStrip looked like up to v0.10
    "Classic": {
        "bg": "#16141b", "panel": "#201d27", "field": "#2a2633", "hover": "#3a3346", "border": "#3a3346",
        "fg": "#ebe8f2", "dim": "#9a94a8", "accent": "#ff8a3d", "accent2": "#e0457b",
        "accent_fg": "#1a1014", "danger": "#ffb3b8", "gold": "#ffd08a",
    },
    "Slate": {
        "bg": "#1b1d22", "panel": "#24272e", "field": "#2e323a", "hover": "#3b404a", "border": "#454b57",
        "fg": "#e8eaee", "dim": "#959ba8", "accent": "#6e8cff", "accent2": "#4fc3c8",
        "accent_fg": "#0e1222", "danger": "#ff9a9a", "gold": "#f3cf6b",
    },
    "Ocean": {
        "bg": "#0c1a22", "panel": "#12242f", "field": "#183040", "hover": "#214055", "border": "#2b4f68",
        "fg": "#e4f3f8", "dim": "#89a9b8", "accent": "#36c6c0", "accent2": "#3d8bff",
        "accent_fg": "#06171a", "danger": "#ff9e9e", "gold": "#ffd37a",
    },
    "Daylight": {
        "bg": "#eceaf1", "panel": "#f8f7fb", "field": "#ffffff", "hover": "#e2ddef", "border": "#cfc8de",
        "fg": "#221b2e", "dim": "#6e6680", "accent": "#e8691c", "accent2": "#c9306a",
        "accent_fg": "#ffffff", "danger": "#c22b3a", "gold": "#b47a00",
    },
}

_SAFE = re.compile(r"[^0-9A-Za-z _.()'-]")
_HEX = re.compile(r"^#[0-9a-fA-F]{6}$")


def _file(name):
    return os.path.join(THEMES_DIR, _SAFE.sub("", name).strip() + ".json")


def custom_names():
    try:
        return sorted(f[:-5] for f in os.listdir(THEMES_DIR) if f.lower().endswith(".json"))
    except OSError:
        return []


def names():
    """Built-ins first, then your own (a custom theme with a built-in's name replaces it)."""
    own = custom_names()
    return [n for n in BUILTIN if n not in own] + own


def is_builtin(name):
    return name in BUILTIN and name not in custom_names()


def complete(t):
    """Fill missing keys from their fallbacks (then from Cookie Jar), drop anything that isn't a color."""
    base = BUILTIN[DEFAULT]
    out = {}
    for k, (_label, fb) in KEYS.items():
        v = t.get(k)
        out[k] = v if isinstance(v, str) and _HEX.match(v) else None
    for k, (_label, fb) in KEYS.items():
        if out[k] is None:
            out[k] = out.get(fb) if fb and out.get(fb) else base[k]
    for k, d in FONT_KEYS.items():
        v = t.get(k)
        out[k] = v if isinstance(v, str) and v.strip() else d
    try:
        out["font_size"] = max(8, min(14, int(t.get("font_size", 10))))
    except (TypeError, ValueError):
        out["font_size"] = 10
    return out


def load(name):
    if name in custom_names():
        try:
            with open(_file(name), encoding="utf-8") as f:
                return complete(json.load(f))
        except (OSError, ValueError):
            pass
    return complete(BUILTIN.get(name) or BUILTIN[DEFAULT])


def save(name, colors):
    os.makedirs(THEMES_DIR, exist_ok=True)
    data = {k: colors[k] for k in list(KEYS) + list(FONT_KEYS) + ["font_size"] if k in colors}
    with open(_file(name), "w", encoding="utf-8") as f:
        json.dump(data, f, indent=2)


def delete(name):
    try:
        os.remove(_file(name))
    except OSError:
        pass


def active_name():
    try:
        with open(CONFIG, encoding="utf-8") as f:
            n = (json.load(f).get("app") or {}).get("theme")
        if n in names():
            return n
    except (OSError, ValueError, AttributeError):
        pass
    return DEFAULT


def mix(a, b, t):
    """Blend two #rrggbb colors (t=0 → a, 1 → b)."""
    pa = [int(a[i:i + 2], 16) for i in (1, 3, 5)]
    pb = [int(b[i:i + 2], 16) for i in (1, 3, 5)]
    return "#" + "".join(f"{round(x + (y - x) * t):02x}" for x, y in zip(pa, pb))


def is_light(c):
    r, g, b = (int(c[i:i + 2], 16) for i in (1, 3, 5))
    return (0.299 * r + 0.587 * g + 0.114 * b) > 150


# The theme this run of the app uses (read once at start; switching restarts the app).
NAME = active_name()
T = load(NAME)

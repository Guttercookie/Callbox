"""Edge effects for reactives: the paper edge as its own layer, with a shape, a color and optional motion.

Everyone picks (from the phone):
  motion: still | boil              (boil = the edge wobbles like a hand-drawn animation; the picture doesn't)
  shape:  clean | torn | crayon | double | pixel
  color:  white | pick | gradient | rgb | glow
  flair:  any of pulse, sparkles, holo        (drawn by the pages on top)
  c1, c2: colors for pick / gradient / glow / double

The edge is baked ONCE per person per picture (Pillow only, no numpy). Boil bakes a few wobbling
frames into an animated WebP. Color that changes over time (rgb, glow pulsing, pulse on talk) is done
by the pages with cheap CSS on the edge layer only.

The host can switch any option off (Looks tab); anyone using a switched-off option falls back to the
default for that part. Some options can be locked until someone has earned them (see unlocks()).
"""
from __future__ import annotations

import random

from PIL import Image, ImageChops, ImageDraw, ImageFilter

MOTIONS = ("still", "boil")
SHAPES = ("clean", "none", "torn", "crayon", "double", "pixel")
COLORS = ("white", "pick", "gradient", "rgb", "glow")
FLAIRS = ("pulse", "sparkles", "holo")
OPEN = ("still", "clean", "none", "white")   # always available (none = their art already has its own edge)
ALL_OPTIONS = tuple(o for o in MOTIONS + SHAPES + COLORS + FLAIRS if o not in OPEN)   # host can switch off/lock

LABELS = {
    "still": "Still", "boil": "Edge boil",
    "clean": "Clean cut", "none": "No border", "torn": "Torn paper", "crayon": "Crayon", "double": "Double outline", "pixel": "Pixel",
    "white": "White", "pick": "Your color", "gradient": "Two-color", "rgb": "RGB", "glow": "Glow",
    "pulse": "Pulse on talk", "sparkles": "Sparkles", "holo": "Holo sheen",
}

# Starting locks (the host changes these in the Looks tab). 0 = open to everyone.
LOCK_DEFAULTS = {
    "boil": {"hours": 0, "days": 0}, "torn": {"hours": 0, "days": 0}, "crayon": {"hours": 0, "days": 0},
    "double": {"hours": 0, "days": 0}, "pixel": {"hours": 0, "days": 0},
    "pick": {"hours": 0, "days": 0}, "gradient": {"hours": 1, "days": 0}, "rgb": {"hours": 3, "days": 0},
    "glow": {"hours": 0, "days": 2}, "pulse": {"hours": 0, "days": 0}, "sparkles": {"hours": 2, "days": 0},
    "holo": {"hours": 5, "days": 3},
}


def lock_of(opt, locks):
    return dict(LOCK_DEFAULTS.get(opt, {"hours": 0, "days": 0}), **(locks or {}).get(opt, {}))


def unlocked_for(rec: dict | None, locks: dict, is_host: bool = False) -> set:
    """Options this person has: open ones, earned ones (hours in VC / days on the remote), gifts."""
    if is_host:
        return set(ALL_OPTIONS)
    rec = rec or {}
    st = rec.get("stats") or {}
    hours = float(st.get("vc_seconds", 0)) / 3600
    days = len(st.get("remote_days") or [])
    gifts = set(rec.get("gifts") or [])
    out = set()
    for o in ALL_OPTIONS:
        lk = lock_of(o, locks)
        if o in gifts or (hours >= float(lk.get("hours", 0)) and days >= int(lk.get("days", 0))):
            out.add(o)
    return out


def lock_text(opt, locks, rec):
    """'2 more hours in VC' / '1 more day on the remote' for a locked option ('' if open)."""
    lk = lock_of(opt, locks)
    st = (rec or {}).get("stats") or {}
    need = []
    h = float(lk.get("hours", 0)) - float(st.get("vc_seconds", 0)) / 3600
    d = int(lk.get("days", 0)) - len(st.get("remote_days") or [])
    if h > 0:
        hh = max(1, round(h))
        need.append(f"{hh} more hour{'s' * (hh != 1)} in VC")
    if d > 0:
        need.append(f"{d} more day{'s' * (d != 1)} on the remote")
    return " and ".join(need)


DEFAULT = {"motion": "still", "shape": "clean", "color": "white", "flair": [], "c1": "#ff6ad5", "c2": "#6ad5ff"}
BOIL_FRAMES = 4                  # drawings; played 1-2-3-4-3-2
BOIL_MS = 170
RGB_BASE = "#ff3b3b"             # rgb edges are baked red; the page spins the hue


def _hex(color: str, alpha=255):
    c = (color or "#ffffff").lstrip("#")
    try:
        return (int(c[0:2], 16), int(c[2:4], 16), int(c[4:6], 16), alpha)
    except (ValueError, IndexError):
        return (255, 255, 255, alpha)


def _color_ok(c):
    c = str(c or "")
    return len(c) == 7 and c[0] == "#" and all(ch in "0123456789abcdefABCDEF" for ch in c[1:])


def clean(fx: dict | None, allowed=None, unlocked=None) -> dict:
    """A tidy, valid effect set. Options the host switched off, or that this person hasn't unlocked,
    fall back to the default for that part."""
    fx = dict(fx or {})
    out = dict(DEFAULT)
    ok = lambda k: (allowed is None or allowed.get(k, True)) and (unlocked is None or k in unlocked)
    if fx.get("motion") in MOTIONS and (fx["motion"] == "still" or ok(fx["motion"])):
        out["motion"] = fx["motion"]
    if fx.get("shape") in SHAPES and (fx["shape"] in OPEN or ok(fx["shape"])):
        out["shape"] = fx["shape"]
    if fx.get("color") in COLORS and (fx["color"] == "white" or ok(fx["color"])):
        out["color"] = fx["color"]
    out["flair"] = [f for f in FLAIRS if f in (fx.get("flair") or []) and ok(f)]
    for k in ("c1", "c2"):
        if _color_ok(fx.get(k)):
            out[k] = fx[k].lower()
    return out


def bake_key(fx: dict) -> tuple:
    """The parts that change the baked files (flair and rgb spinning are done by the page)."""
    color = fx["color"]
    cols = ()
    if color in ("pick", "glow"):
        cols = (fx["c1"],)
    elif color == "gradient":
        cols = (fx["c1"], fx["c2"])
    if fx["shape"] == "double":
        cols = cols + ("d", fx["c2"])
    glow = color == "glow" or "pulse" in fx["flair"]
    return (fx["motion"], fx["shape"], color, cols, glow)


# ---- shapes ------------------------------------------------------------------------------------------
def _noise(size, cell, seed, lo=0, hi=255):
    """Smooth random field (grayscale), Pillow only: a small random image blown up smoothly."""
    rnd = random.Random(seed)
    w, h = max(2, size // cell + 2), max(2, size // cell + 2)
    small = Image.new("L", (w, h))
    small.putdata([rnd.randint(lo, hi) for _ in range(w * h)])
    return small.resize((size + cell * 2, size + cell * 2), Image.BICUBIC).crop((cell, cell, cell + size, cell + size))


def _grow(alpha: Image.Image, e: float) -> Image.Image:
    """The shape grown by about e px with rounded corners (same as the classic paper edge)."""
    hard = alpha.point(lambda v: 255 if v > 40 else 0)
    if e <= 0:
        return hard
    reach = hard.filter(ImageFilter.GaussianBlur(e * 0.63))
    return reach.point(lambda v: 255 if v > 14 else 0).filter(ImageFilter.GaussianBlur(1.0))


def edge_mask(alpha: Image.Image, e: float, shape: str, seed: int = 1) -> Image.Image:
    """The edge's silhouette (everything the paper covers, art included) for a shape."""
    size = alpha.width
    hard = alpha.point(lambda v: 255 if v > 40 else 0)
    if e <= 0:
        return hard
    if shape == "torn":
        # the edge reaches further where the noise is low: ragged, fibrous, never speckled away from it
        reach = hard.filter(ImageFilter.GaussianBlur(e * 1.05))
        rough = _noise(size, max(3, int(size / 70)), seed, 0, 85)
        fine = _noise(size, 2, seed + 7, 0, 45)
        jag = ImageChops.subtract(ImageChops.subtract(reach, rough), fine)
        m = jag.point(lambda v: 255 if v > 6 else 0)
        return ImageChops.lighter(m, hard).filter(ImageFilter.GaussianBlur(0.6))
    if shape == "crayon":
        reach = hard.filter(ImageFilter.GaussianBlur(e * 0.8))
        wob = _noise(size, max(3, int(size / 60)), seed, 0, 55)
        m = ImageChops.subtract(reach, wob).point(lambda v: 255 if v > 8 else 0)
        m = ImageChops.lighter(m, hard)
        grain = _noise(size, 2, seed + 3, 190, 255)            # waxy streaks inside the stroke
        return ImageChops.multiply(m, grain).filter(ImageFilter.GaussianBlur(0.5))
    if shape == "pixel":
        g = _grow(alpha, e)
        block = max(4, int(size / 64))
        small = g.resize((size // block, size // block), Image.BOX).point(lambda v: 255 if v > 90 else 0)
        return ImageChops.lighter(small.resize((size, size), Image.NEAREST), hard)
    return _grow(alpha, e)


def _paint(mask: Image.Image, fx: dict) -> Image.Image:
    """Color the edge silhouette."""
    size = mask.width
    color = fx["color"]
    if color == "gradient":
        top, bot = _hex(fx["c1"]), _hex(fx["c2"])
        col = Image.new("RGBA", (1, 256))
        col.putdata([tuple(int(top[i] + (bot[i] - top[i]) * y / 255) for i in range(4)) for y in range(256)])
        paper = col.resize((size, size), Image.BILINEAR)
    else:
        c = {"white": "#ffffff", "pick": fx["c1"], "glow": fx["c1"], "rgb": RGB_BASE}.get(color, "#ffffff")
        paper = Image.new("RGBA", (size, size), _hex(c))
    paper.putalpha(mask)
    return paper


def edge_layer(alpha: Image.Image, e: float, fx: dict, seed: int = 1) -> Image.Image:
    """The colored edge (RGBA), before any boil. "none" = nothing (their art brings its own edge)."""
    if fx["shape"] == "none":
        return Image.new("RGBA", alpha.size, (0, 0, 0, 0))
    mask = edge_mask(alpha, e, fx["shape"], seed)
    out = _paint(mask, fx)
    if fx["shape"] == "double":
        # thin second line outside the first, in color 2
        outer = _grow(alpha, e * 1.55)
        ring = Image.new("RGBA", out.size, _hex(fx["c2"]))
        ring.putalpha(outer)
        ring.alpha_composite(out)
        out = ring
    return out


# ---- boil -------------------------------------------------------------------------------------------
def wobble(img: Image.Image, seed: int, amp: float, grid: int = 14) -> Image.Image:
    """Warp a picture a little, smoothly (a mesh of quads whose corners are nudged)."""
    size = img.width
    rnd = random.Random(seed)
    step = size / grid
    pts = [[(x * step + rnd.uniform(-amp, amp) if 0 < x < grid else x * step,
             y * step + rnd.uniform(-amp, amp) if 0 < y < grid else y * step)
            for x in range(grid + 1)] for y in range(grid + 1)]
    mesh = []
    for y in range(grid):
        for x in range(grid):
            box = (int(x * step), int(y * step), int((x + 1) * step), int((y + 1) * step))
            nw, sw, se, ne = pts[y][x], pts[y + 1][x], pts[y + 1][x + 1], pts[y][x + 1]
            mesh.append((box, (*nw, *sw, *se, *ne)))
    return img.transform(img.size, Image.MESH, mesh, resample=Image.BILINEAR)


def boil_frames(edge: Image.Image, seed: int = 1):
    """Wobbling versions of the edge, in the order they play (1-2-3-4-3-2)."""
    amp = edge.width * 0.006
    frames = [wobble(edge, seed * 31 + i, amp) for i in range(BOIL_FRAMES)]
    return frames + frames[-2:0:-1]


def glow_layer(mask_alpha: Image.Image, e: float, fx: dict) -> Image.Image:
    """Soft halo around the edge, for glow and pulse-on-talk (the page fades it in and out)."""
    size = mask_alpha.width
    halo = _grow(mask_alpha, e * 1.8).filter(ImageFilter.GaussianBlur(max(2, e * 0.9)))
    c = fx["c1"] if fx["color"] in ("pick", "glow", "gradient") else ("#ffffff" if fx["color"] == "white" else RGB_BASE)
    out = Image.new("RGBA", (size, size), _hex(c))
    out.putalpha(halo.point(lambda v: min(255, int(v * 1.25))))
    return out


def shadow_layer(mask: Image.Image, size: int) -> Image.Image:
    sh = mask.filter(ImageFilter.GaussianBlur(size * 0.018)).point(lambda v: int(v * 0.38))
    shade = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    shade.putalpha(sh)
    out = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    out.alpha_composite(shade, (0, int(size * 0.02)))
    return out


def preview_swatch(fx: dict, size: int = 160) -> Image.Image:
    """A small circle with the effect, for previews (Looks tab / tests)."""
    art = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    ImageDraw.Draw(art).ellipse((size * 0.2, size * 0.2, size * 0.8, size * 0.8), fill=(90, 110, 160, 255))
    e = size * 0.045
    out = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    out.alpha_composite(edge_layer(art.getchannel("A"), e, fx))
    out.alpha_composite(art)
    return out

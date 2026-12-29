"""Puppet pictures (v0.6.0). Replaces Fugitech.

Every person gets a picture: their own upload if they have one (pictures/<discord id>/idle.*
and optional talk.* / mute.* / deaf.*), otherwise their Discord profile picture cropped to a circle. Each picture
gets its white paper edge (and optional shadow) drawn ONCE here with Pillow and is cached as a
PNG, so the OBS pages just show plain images: no per-frame filters, no Fugitech webpages.

Pages get URLs like /media/pic/<file>. Only files in the cache folder are ever served.
"""
from __future__ import annotations

import hashlib
import os
import queue
import re
import threading
import time
import urllib.request

from PIL import Image, ImageChops, ImageDraw, ImageFilter, ImageSequence

from .paths import DATA_DIR
from . import effects as fxm

CACHE_DIR = os.path.join(DATA_DIR, "cache", "pictures")
UPLOAD_DIR = os.path.join(DATA_DIR, "pictures")
OUT = 512                      # baked pictures are OUT x OUT
UPLOAD_MAX_SIDE = 1024
PIC_EXT = (".png", ".webp", ".jpg", ".jpeg", ".gif")
SLOTS = ("idle", "talk", "mute", "deaf")
SAFE_NAME = re.compile(r"^[0-9A-Za-z_.-]+\.(png|webp)$")
ANIM_MAX_FRAMES = 60           # animated uploads: at most this many frames ...
ANIM_MAX_MS = 6000             # ... and this long; longer ones are cut
ANIM_MIN_MS = 20
CDN = "https://cdn.discordapp.com"


UPLOAD_FORMATS = ("PNG", "JPEG", "WEBP", "GIF")
UPLOAD_MAX_PIXELS = 6000 * 6000     # a small file can unpack into a gigantic picture


def read_frames(im: Image.Image, side=None):
    """All frames of an animated picture as RGBA, with their durations (ms). Long or busy animations
    are trimmed to ANIM_MAX_MS and thinned to ANIM_MAX_FRAMES (frames merged, speed kept).
    A still picture gives one frame. side: shrink each frame to this as it's read."""
    frames, durs, total = [], [], 0
    for fr in ImageSequence.Iterator(im):
        d = max(ANIM_MIN_MS, int(fr.info.get("duration", im.info.get("duration", 100)) or 100))
        f = fr.convert("RGBA")
        if side:
            f.thumbnail((side, side), Image.LANCZOS)
        frames.append(f)
        durs.append(d)
        total += d
        if total >= ANIM_MAX_MS:
            break
    if len(frames) > ANIM_MAX_FRAMES:
        step = -(-len(frames) // ANIM_MAX_FRAMES)
        frames = frames[::step]
        durs = [sum(durs[i:i + step]) for i in range(0, len(durs), step)]
    return frames, durs


def save_anim(frames, durs, dest):
    frames[0].save(dest, save_all=True, append_images=frames[1:], duration=durs, loop=0,
                   quality=88, method=4, background=(0, 0, 0, 0))


def _hash(*parts) -> str:
    return hashlib.sha1("|".join(str(p) for p in parts).encode()).hexdigest()[:12]


def _hex(color: str, alpha=255):
    c = (color or "#ffffff").lstrip("#")
    try:
        return (int(c[0:2], 16), int(c[2:4], 16), int(c[4:6], 16), alpha)
    except (ValueError, IndexError):
        return (255, 255, 255, alpha)


def circle(im: Image.Image) -> Image.Image:
    """Square crop from the middle, then a smooth circle mask."""
    im = im.convert("RGBA")
    s = min(im.size)
    l, t = (im.width - s) // 2, (im.height - s) // 2
    im = im.crop((l, t, l + s, t + s)).resize((OUT, OUT), Image.LANCZOS)
    big = Image.new("L", (OUT * 4, OUT * 4), 0)
    ImageDraw.Draw(big).ellipse((0, 0, OUT * 4 - 1, OUT * 4 - 1), fill=255)
    mask = big.resize((OUT, OUT), Image.LANCZOS)
    im.putalpha(ImageChops.multiply(im.getchannel("A"), mask))
    return im


def bake(im: Image.Image, edge: float, color: str, shadow: bool) -> Image.Image:
    """Fit the picture inside OUT x OUT with room for the edge, draw the edge around its
    shape (works for circles and for transparent cut-out art), and an optional soft shadow."""
    im = im.convert("RGBA")
    e = max(0, int(round(edge)))
    pad = e + (int(OUT * 0.04) if shadow else 0) + 2
    room = OUT - 2 * pad
    k = min(room / im.width, room / im.height)
    im = im.resize((max(1, round(im.width * k)), max(1, round(im.height * k))), Image.LANCZOS)
    layer = Image.new("RGBA", (OUT, OUT), (0, 0, 0, 0))
    layer.paste(im, ((OUT - im.width) // 2, (OUT - im.height) // 2), im)
    alpha = layer.getchannel("A")
    out = Image.new("RGBA", (OUT, OUT), (0, 0, 0, 0))
    grown = alpha
    if e > 0:
        # grow the shape by about e px with rounded corners: blur the shape, keep anything the
        # blur reached, then soften the new edge a touch so it isn't jagged
        hard = alpha.point(lambda v: 255 if v > 40 else 0)
        reach = hard.filter(ImageFilter.GaussianBlur(e * 0.63))
        grown = reach.point(lambda v: 255 if v > 14 else 0).filter(ImageFilter.GaussianBlur(1.0))
    if shadow:
        sh = grown.filter(ImageFilter.GaussianBlur(OUT * 0.018)).point(lambda v: int(v * 0.38))
        shade = Image.new("RGBA", (OUT, OUT), (0, 0, 0, 0))
        shade.putalpha(sh)
        out.alpha_composite(shade, (0, int(OUT * 0.02)))
    if e > 0:
        paper = Image.new("RGBA", (OUT, OUT), _hex(color))
        paper.putalpha(grown)
        out.alpha_composite(paper)
    out.alpha_composite(layer)
    return out


def fit(im: Image.Image, edge: float, shadow: bool, fx=None):
    """Where the art goes inside OUT x OUT (leaving room for the edge, shadow and any glow): (size, pos).
    Plain edges keep the classic size; shapes that reach further get a little more room."""
    e = max(0, int(round(edge)))
    fx = fx or fxm.DEFAULT
    reach = 1.0
    if fx["shape"] in ("double", "torn"):
        reach = 1.6
    if fx["color"] == "glow" or "pulse" in fx["flair"]:
        reach = 2.6
    pad = int(e * reach) + (int(OUT * 0.04) if shadow else 0) + 2
    room = OUT - 2 * pad
    k = min(room / im.width, room / im.height)
    w, h = max(1, round(im.width * k)), max(1, round(im.height * k))
    return (w, h), ((OUT - w) // 2, (OUT - h) // 2)


def place(im: Image.Image, size, pos) -> Image.Image:
    layer = Image.new("RGBA", (OUT, OUT), (0, 0, 0, 0))
    im = im.convert("RGBA").resize(size, Image.LANCZOS)
    layer.paste(im, pos, im)
    return layer


def edge_set(alpha: Image.Image, edge: float, fx: dict, shadow: bool, seed: int):
    """The edge layer for one picture: a list of frames (1 = still; boil = several) and the
    durations, plus the glow halo (or None). Shadow sits under the edge."""
    still = fxm.edge_layer(alpha, edge, fx, seed)
    frames = fxm.boil_frames(still, seed) if fx["motion"] == "boil" and fx["shape"] != "none" else [still]
    if shadow and fx["shape"] != "none":
        sh = fxm.shadow_layer(fxm.edge_mask(alpha, edge, "clean"), OUT)
        out = []
        for f in frames:
            base = sh.copy()
            base.alpha_composite(f)
            out.append(base)
        frames = out
    glow = fxm.glow_layer(alpha, edge, fx) if fxm.bake_key(fx)[4] else None
    return frames, [fxm.BOIL_MS] * len(frames), glow


RED = (224, 66, 75, 255)


def _badge(kind: str) -> Image.Image:
    """Small round badge (muted mic / deafened headphones, with a slash), drawn at 4x then shrunk."""
    S = 4 * int(OUT * 0.30)
    im = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    d = ImageDraw.Draw(im)
    d.ellipse((0, 0, S - 1, S - 1), fill=(255, 255, 255, 255))
    m = S * 0.07
    d.ellipse((m, m, S - 1 - m, S - 1 - m), fill=RED)
    W = (255, 255, 255, 255)
    lw = int(S * 0.07)
    c = S / 2
    if kind == "mute":
        d.rounded_rectangle((c - S * 0.11, S * 0.22, c + S * 0.11, S * 0.55), radius=S * 0.11, fill=W)
        d.arc((c - S * 0.2, S * 0.3, c + S * 0.2, S * 0.66), 0, 180, fill=W, width=lw)
        d.line((c, S * 0.66, c, S * 0.76), fill=W, width=lw)
        d.line((c - S * 0.12, S * 0.77, c + S * 0.12, S * 0.77), fill=W, width=lw)
    else:
        d.arc((c - S * 0.24, S * 0.24, c + S * 0.24, S * 0.72), 180, 360, fill=W, width=lw)
        d.rounded_rectangle((c - S * 0.27, S * 0.46, c - S * 0.14, S * 0.7), radius=S * 0.04, fill=W)
        d.rounded_rectangle((c + S * 0.14, S * 0.46, c + S * 0.27, S * 0.7), radius=S * 0.04, fill=W)
    # slash with a red gap so it reads over the icon
    d.line((S * 0.24, S * 0.24, S * 0.76, S * 0.76), fill=RED, width=int(lw * 2.4))
    d.line((S * 0.24, S * 0.24, S * 0.76, S * 0.76), fill=W, width=lw)
    return im.resize((S // 4, S // 4), Image.LANCZOS)


def status_variant(baked: Image.Image, kind: str) -> Image.Image:
    """Muted/deafened without their own picture: the idle picture dimmed. Since v0.11.0 the badge is
    NOT baked in (zoom/focus would crop it); the pages draw it on top, outside the crop."""
    out = baked.copy()
    rgb = out.convert("RGB").point(lambda v: int(v * 0.55))
    dim = rgb.convert("RGBA")
    dim.putalpha(out.getchannel("A"))
    return dim


BADGE_FILES = {"mute": "badge-mute.png", "deaf": "badge-deaf.png"}


def ensure_badges() -> dict:
    """The muted/deafened badges as their own small pictures in the cache (made once)."""
    os.makedirs(CACHE_DIR, exist_ok=True)
    out = {}
    for kind, name in BADGE_FILES.items():
        path = os.path.join(CACHE_DIR, name)
        if not os.path.isfile(path):
            _badge(kind).save(path)
        out[kind] = f"/media/pic/{name}"
    return out


def badge_image(kind: str) -> Image.Image:
    return _badge(kind)


def demo_picture(uid: str, name: str) -> Image.Image:
    """Test people: a colored circle with their number (no network)."""
    n = int(re.sub(r"\D", "", uid) or 0)
    import colorsys
    r, g, b = colorsys.hls_to_rgb(((n * 67) % 360) / 360, 0.55, 0.65)
    im = Image.new("RGBA", (OUT, OUT), (int(r * 255), int(g * 255), int(b * 255), 255))
    d = ImageDraw.Draw(im)
    txt = re.sub(r"\D", "", name or "") or "?"
    try:
        from PIL import ImageFont
        font = ImageFont.truetype("segoeuib.ttf", 200)
    except Exception:
        try:
            from PIL import ImageFont
            font = ImageFont.truetype("DejaVuSans-Bold.ttf", 200)
        except Exception:
            font = None
    d.text((OUT / 2, OUT / 2), txt, fill="white", anchor="mm", font=font)
    return circle(im)


def uploads_for(uid: str) -> dict:
    """{'idle': path, 'talk': path} for whatever this person has uploaded."""
    folder = os.path.join(UPLOAD_DIR, re.sub(r"\D", "", uid) or "_")
    found = {}
    if os.path.isdir(folder):
        for f in os.listdir(folder):
            stem, ext = os.path.splitext(f)
            if stem in SLOTS and ext.lower() in PIC_EXT:
                found[stem] = os.path.join(folder, f)
    return found


def save_upload(uid: str, which: str, src_path: str) -> str:
    """Copy a picture in as someone's idle/talk picture, shrunk to a sane size. Returns the path."""
    if which not in SLOTS:
        raise ValueError(which)
    folder = os.path.join(UPLOAD_DIR, re.sub(r"\D", "", uid) or "_")
    os.makedirs(folder, exist_ok=True)
    with Image.open(src_path, formats=UPLOAD_FORMATS) as im:
        if im.width * im.height > UPLOAD_MAX_PIXELS:
            raise ValueError("that picture is too large")
        frames, durs = read_frames(im, UPLOAD_MAX_SIDE if getattr(im, "n_frames", 1) == 1 else OUT)
    for f in os.listdir(folder):            # the new one is fine: now the old one can go
        if os.path.splitext(f)[0] == which:
            os.remove(os.path.join(folder, f))
    if len(frames) > 1:                 # animated: keep it moving
        dest = os.path.join(folder, f"{which}.webp")
        save_anim(frames, durs, dest)
    else:
        dest = os.path.join(folder, f"{which}.png")
        frames[0].save(dest)
    return dest


def clear_uploads(uid: str) -> None:
    folder = os.path.join(UPLOAD_DIR, re.sub(r"\D", "", uid) or "_")
    if os.path.isdir(folder):
        for f in os.listdir(folder):
            try:
                os.remove(os.path.join(folder, f))
            except OSError:
                pass


class PictureStore:
    """Bakes pictures in the background and remembers which are ready.

    get(member) -> {"pic": url, "talk": url or ""} once ready, else None (and it gets queued).
    on_ready() is called (from the worker thread) whenever new pictures finish.
    """

    def __init__(self, settings, log, on_ready, fx_of=None):
        self.settings = settings        # () -> {"outline_px", "outline_color", "shadow"}
        self.fx_of = fx_of or (lambda uid: dict(fxm.DEFAULT))   # uid -> that person's edge effects (cleaned)
        self.log, self.on_ready = log, on_ready
        self.ready = {}                 # job key -> {"pic", "talk"}
        self.last = {}                  # uid -> their newest finished pictures (shown while a new set bakes)
        self.pending = set()
        self.failed = {}                # job key -> time of failure (retry after a while)
        self.lock = threading.Lock()
        self.q = queue.Queue()
        os.makedirs(CACHE_DIR, exist_ok=True)
        self._prune()
        self.badges = ensure_badges()   # {"mute": url, "deaf": url}
        threading.Thread(target=self._work, daemon=True, name="pictures").start()

    # ---- public -----------------------------------------------------------------------
    def style_key(self):
        st = self.settings()
        return (round(float(st.get("outline_px", 5)), 1), st.get("outline_color", "#ffffff"), bool(st.get("shadow", True)))

    def get(self, m: dict, fx_override=None):
        uid = str(m["id"])
        ups = uploads_for(uid)
        base = ("demo", m.get("name")) if m.get("demo") else ("av", m.get("avatar") or "default")
        src = ("up", tuple(sorted((k, int(os.path.getmtime(p))) for k, p in ups.items())),
               None if "idle" in ups else base) if ups else base
        fx = fxm.clean(fx_override) if fx_override else self.fx_of(uid)
        key = _hash(uid, src, self.style_key(), fxm.bake_key(fx), "cb1.1")
        stale = None if fx_override else self.last.get(uid)
        with self.lock:
            if key in self.ready:
                return self.ready[key]
            if key in self.pending or time.time() - self.failed.get(key, 0) < 60:
                return dict(stale, baking=True) if stale else None
            self.pending.add(key)
        self.q.put((key, uid, dict(m), ups, fx, bool(fx_override)))
        return dict(stale, baking=True) if stale else None

    def path_for(self, name: str):
        if not SAFE_NAME.match(name or ""):
            return None
        p = os.path.join(CACHE_DIR, name)
        return p if os.path.isfile(p) else None

    def forget_person(self, uid: str):
        """After an upload/reset, the next get() rebuilds (the key changes anyway; this frees memory)."""
        with self.lock:
            self.ready = {k: v for k, v in self.ready.items() if not v.get("uid") == uid}

    # ---- worker ---------------------------------------------------------------------
    def _work(self):
        while True:
            key, uid, m, ups, fx, example = self.q.get()
            try:
                res = self._make(key, uid, m, ups, fx)
                with self.lock:
                    self.ready[key] = res
                    if not example:
                        self.last[uid] = res
                    self.pending.discard(key)
                self.on_ready()
            except Exception as e:
                with self.lock:
                    self.pending.discard(key)
                    self.failed[key] = time.time()
                self.log(f"Picture for {m.get('name') or uid} failed: {e}")

    def _make(self, key, uid, m, ups, fx):
        """Bakes every picture slot as layers (art, edge, glow) plus a flat copy (edge + art in one
        picture) for anything that doesn't draw layers. Pages that do (strip, venue) put the edge
        behind the art, so effects only ever touch the edge."""
        edge_px, color, shadow = self.style_key()
        edge = edge_px * OUT / 240          # outline_px is at a 240 px puppet
        if fx == fxm.DEFAULT or (fx["shape"] == "clean" and fx["color"] == "white"):
            fx = dict(fx, color="pick", c1=color) if color.lower() != "#ffffff" else fx   # host's edge color
        out = {"uid": uid, "pic": "", "talk": "", "mute": "", "deaf": "", "badge_mute": False, "badge_deaf": False,
               "art": "", "art_talk": "", "art_mute": "", "art_deaf": "", "edge": "", "edge_talk": "",
               "glow": "", "glow_talk": ""}
        flat_field = {"idle": "pic", "talk": "talk", "mute": "mute", "deaf": "deaf"}
        art_field = {"idle": "art", "talk": "art_talk", "mute": "art_mute", "deaf": "art_deaf"}
        firsts = {}                     # slot -> (flat first frame, art first frame)

        def write(name, frames, durs):
            if len(frames) > 1:
                fn = f"{key}-{name}.webp"
                save_anim(frames, durs, os.path.join(CACHE_DIR, fn))
            else:
                fn = f"{key}-{name}.png"
                frames[0].save(os.path.join(CACHE_DIR, fn))
            return f"/media/pic/{fn}"

        def do_slot(which, frames, durs, seed):
            size, pos = fit(frames[0], edge, shadow, fx)
            arts = [place(f, size, pos) for f in frames]
            alpha = arts[0].getchannel("A")
            for a in arts[1:]:                       # animated: the edge hugs every frame's shape
                alpha = ImageChops.lighter(alpha, a.getchannel("A"))
            edges, edurs, glow = edge_set(alpha, edge, fx, shadow, seed)
            out[art_field[which]] = write(f"{which}-art", arts, durs)
            if which in ("idle", "talk"):
                out["edge" if which == "idle" else "edge_talk"] = write(f"{which}-edge", edges, edurs)
                if glow is not None:
                    out["glow" if which == "idle" else "glow_talk"] = write(f"{which}-glow", [glow], None)
            flats = []
            for i, a in enumerate(arts):
                f = edges[0].copy()
                f.alpha_composite(a)
                flats.append(f)
            out[flat_field[which]] = write(which, flats, durs)
            firsts[which] = (flats[0], arts[0])

        seeds = {"idle": 1, "talk": 2, "mute": 3, "deaf": 4}
        for which, path in ups.items():
            with Image.open(path) as im:
                frames, durs = read_frames(im)
            # opaque uploads (a photo, a square drawing) get the circle treatment like avatars
            if frames[0].getchannel("A").getextrema()[0] == 255:
                frames = [circle(f) for f in frames]
            do_slot(which, frames, durs, seeds[which])
        if "idle" not in firsts:
            art = demo_picture(uid, m.get("name")) if m.get("demo") else \
                circle(self._download_avatar(uid, m.get("avatar")))
            do_slot("idle", [art], [100], 1)
        for kind in ("mute", "deaf"):
            if kind not in firsts:
                flat, art = firsts["idle"]
                out[flat_field[kind]] = write(kind, [status_variant(flat, kind)], None)
                out[art_field[kind]] = write(f"{kind}-art", [status_variant(art, kind)], None)
                out["badge_" + kind] = True        # the page draws the badge on top
        # what the pages do live (rgb spin, glow pulse, flair)
        out["fx"] = {"color": fx["color"], "flair": list(fx["flair"]), "c1": fx["c1"], "c2": fx["c2"]}
        return out

    def _download_avatar(self, uid, avatar):
        if avatar:
            url = f"{CDN}/avatars/{uid}/{avatar}.png?size=512"   # .png = still frame of animated ones
        else:
            try:
                idx = (int(uid) >> 22) % 6
            except ValueError:
                idx = 0
            url = f"{CDN}/embed/avatars/{idx}.png"
        req = urllib.request.Request(url, headers={"User-Agent": "Callbox"})
        with urllib.request.urlopen(req, timeout=10) as r:
            data = r.read()
        import io
        return Image.open(io.BytesIO(data))

    def _prune(self):
        """Drop baked pictures nobody has used in 30 days."""
        cutoff = time.time() - 30 * 86400
        for f in os.listdir(CACHE_DIR):
            p = os.path.join(CACHE_DIR, f)
            if f in BADGE_FILES.values():
                continue
            try:
                if os.path.getmtime(p) < cutoff:
                    os.remove(p)
            except OSError:
                pass

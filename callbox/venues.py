"""Venues (v0.5.0, seating reworked in v0.6.0): themed seat arrangements tied to OBS scenes.

Each venue has the OBS scenes it belongs to, an optional backdrop/foreground, row layers,
and seats. Seats come from **rows** (a line with N evenly spaced seats: y, x0..x1, n, size)
plus **free seats** placed one by one. Every seat has a stable id, so picked seats survive
edits (a row keeps ids <row>.0 .. <row>.<n-1>). Seat positions are fractions of the canvas
(x, y = where the bottom middle of the puppet card sits).

Seat numbers / fill order come from position: front row first (or back row first), left to right.

Seating per venue:
  lineup = people fill seats in lineup order (priority, then join)
  picked = people sit where they (friends) or the host/Stage Managers put them; remembered per
           venue in "assign" {discord id: seat id}. Anyone without a seat goes to the spill lane,
           or isn't shown when the spill lane is off.

Storage-agnostic like UserStore: wraps the "venues" config dict, calls on_change().

Config shape:
    venues = {
        "settings": {...puppet look and motion, see SETTINGS...},
        "list": {"<name>": {"scenes": ["Theater"], "background": "C:/...png", "foreground": "",
                            "size": 240, "spill": True, "fill": "front", "seating": "lineup",
                            "rows": [{"id": "r1", "y": 0.75, "x0": 0.1, "x1": 0.9, "n": 6, "s": 1.0}],
                            "seats": [{"id": "s1", "x": 0.2, "y": 0.7, "s": 1.0}],   # free seats
                            "layers": [{"path": "C:/front-row.png", "depth": 0.8}],
                            "assign": {"<discord id>": "r1.3"}}},
    }
    Row layers are pictures between rows. Since v0.7.2 each row / free seat says which layer it's
    behind ("behind": layer index, or None = in front of every layer). Behind layer i also means
    behind every layer after it (layers are listed back to front). The old "depth" line on a layer
    is converted once into these switches.
"""

from __future__ import annotations

import os
import uuid
from typing import Callable, Iterable

from .fun import FUN_SETTINGS, clean_throwables

# puppet look + motion, shared by every venue (Puppets tab)
SETTINGS = {
    "show_self": True,
    "afk_minutes": 10,         # quiet this long -> their puppet slumps with a Zzz (0 = never)
    "hop_mode": "bounce",      # bounce = hop the whole time they talk | once = one hop per sentence | off
    "hop_height": 0.10,        # fraction of the puppet's size
    "hop_ms": 340,
    "float_px": 6,             # idle bob, px at 1080p
    "sway_deg": 2.0,           # idle tilt around the hand holding the stick
    "float_s": 3.2,            # seconds per bob
    "turn_mode": "seated",     # seated = only toward talkers in numbered seats | all | off
    "turn_min_ms": 500,        # must talk this long before heads turn (coughs, "yeah")
    "turn_near": 0.0,          # 0 = off, else only turn toward talkers within this fraction of the width
    "turn_deg": 32,
    "turn_linger_ms": 1600,    # keep facing the last speaker this long after they stop
    "move_ms": 900,            # walk between seats / venues
    "carry_lift": 0.35,        # arc height while moving, fraction of size
    "enter_from": "below",     # below | right | left
    "outline_px": 5,           # paper edge, drawn into each picture once (0 = none)
    "outline_color": "#ffffff",
    "shadow": True,
    "stick_len": 0.75,         # fraction of the puppet's size
    "stick_thick": 1.0,        # 1 = the stick picture's own proportions
    "stick_image": "",         # optional PNG; default is the bundled popsicle stick
    "name_mode": "off",        # off | below | above
    "name_size": 22,
    "show_fps": False,
    "ban_hammer": True,        # a hammer smashes a puppet when its person is banned
    "hammer_size": 1.0,
    "hammer_image": "",        # optional upright hammer PNG (head at the top); default is the 🔨 emoji
    "joystick_up": 1.3,        # up/down reach relative to side to side
    "joystick_range": 0.6,     # how far a waved puppet can move, fraction of its size
    "joystick_strip": True,    # joystick also moves people in the bottom strip (smaller)
    "join_bubbles": True,      # "X joined / X left" speech bubble at the entrance side
    "overflow_y": 0.97,
    "overflow_scale": 0.6,
}
SETTINGS.update(FUN_SETTINGS)
VENUE_DEFAULTS = {"scenes": [], "background": "", "foreground": "", "size": 240, "seats": [], "rows": [],
                  "layers": [], "spill": True, "fill": "front", "seating": "lineup", "assign": {},
                  "joystick": True,   # people can wave their puppet from the remote here
                  "prompt": "",       # picked seats: text flashed with the QR when switching in
                  "throwables": None}  # fun items people can throw here (None = guessed from the name)
SEAT_MIN, SEAT_MAX = 0.2, 4.0
ROW_MAX = 40
HOLD_SECONDS = 5 * 60     # a friend's seat is held from non-friends this long after they leave
ROW_TOLERANCE = 0.035     # seats this close in height count as one row for numbering
IMAGE_EXT = {".png", ".jpg", ".jpeg", ".webp", ".gif"}
VIDEO_EXT = {".webm", ".mp4", ".mov"}


def media_kind(path: str) -> str:
    ext = os.path.splitext(path or "")[1].lower()
    return "video" if ext in VIDEO_EXT else "image" if ext in IMAGE_EXT else ""


def _f(v, d):
    try:
        return float(v)
    except (TypeError, ValueError):
        return d


def _new_id(prefix: str) -> str:
    return prefix + uuid.uuid4().hex[:6]


def _clean_layer(l: dict) -> dict:
    """A picture between rows: seats higher up than `depth` sit behind it, lower ones in front."""
    return {"path": str(l.get("path") or ""), "depth": round(min(1.3, max(0.0, _f(l.get("depth"), 0.8))), 4)}


def _behind(v):
    try:
        return None if v is None or v == "" else max(0, int(v))
    except (TypeError, ValueError):
        return None


def _clean_seat(s: dict) -> dict:
    return {"id": str(s.get("id") or _new_id("s")), "behind": _behind(s.get("behind")),
            "x": round(min(1.2, max(-0.2, _f(s.get("x"), 0.5))), 4),
            "y": round(min(1.3, max(-0.2, _f(s.get("y"), 0.8))), 4),
            "s": round(min(SEAT_MAX, max(SEAT_MIN, _f(s.get("s"), 1.0))), 3)}


def _clean_row(r: dict) -> dict:
    x0, x1 = _f(r.get("x0"), 0.15), _f(r.get("x1"), 0.85)
    return {"id": str(r.get("id") or _new_id("r")), "behind": _behind(r.get("behind")),
            "y": round(min(1.3, max(-0.2, _f(r.get("y"), 0.8))), 4),
            "x0": round(min(1.2, max(-0.2, min(x0, x1))), 4),
            "x1": round(min(1.2, max(-0.2, max(x0, x1))), 4),
            "n": int(min(ROW_MAX, max(1, _f(r.get("n"), 5)))),
            "s": round(min(SEAT_MAX, max(SEAT_MIN, _f(r.get("s"), 1.0))), 3),
            # seats pulled out of the row (moved by hand or deleted); ids of the rest don't change
            "skip": sorted({int(k) for k in r.get("skip") or [] if str(k).isdigit()})}


def row_seats(r: dict) -> list[dict]:
    n = r["n"]
    out = []
    skip = set(r.get("skip") or [])
    for k in range(n):
        if k in skip:
            continue
        x = (r["x0"] + r["x1"]) / 2 if n == 1 else r["x0"] + (r["x1"] - r["x0"]) * k / (n - 1)
        out.append({"id": f"{r['id']}.{k}", "x": round(x, 4), "y": r["y"], "s": r["s"], "row": r["id"],
                    "behind": r.get("behind")})
    return out


def ordered_seats(rows: list[dict], free: list[dict], fill: str = "front") -> list[dict]:
    """Every seat, numbered: front (or back) row first, left to right inside a row."""
    seats = [dict(x) for r in rows for x in row_seats(r)] + [dict(x, row=None) for x in free]
    seats.sort(key=lambda x: x["y"])
    groups = []
    for x in seats:
        if groups and abs(groups[-1][-1]["y"] - x["y"]) <= ROW_TOLERANCE:
            groups[-1].append(x)
        else:
            groups.append([x])
    if fill != "back":
        groups.reverse()
    out = [x for g in groups for x in sorted(g, key=lambda x: x["x"])]
    for i, x in enumerate(out, 1):
        x["num"] = i
    return out


class VenueStore:
    def __init__(self, data: dict | None = None, on_change: Callable[[], None] | None = None):
        self.data = data if data is not None else {}
        self.data.setdefault("settings", {})
        st = self.data["settings"]
        if st.get("hammer_sound"):                       # v0.10.0: moved into the Fun tab's sound slots
            st.setdefault("sfx_hammer", st["hammer_sound"])
        st.pop("hammer_sound", None)
        self.data.setdefault("list", {})
        self._on_change = on_change or (lambda: None)
        # give every stored seat/row a lasting id (older configs had none)
        changed = False
        for v in self.data["list"].values():
            for key, clean in (("seats", _clean_seat), ("rows", _clean_row)):
                for item in v.get(key) or []:
                    if not item.get("id"):
                        item["id"] = clean(item)["id"]
                        changed = True
            # v0.7.2: the depth line on each layer becomes a "behind" switch on rows/seats
            layers = v.get("layers") or []
            if layers and not v.get("_behind_v072"):
                def first_behind(y):
                    for i, l in enumerate(layers):
                        if y < _f(l.get("depth"), 0.8):
                            return i
                    return None
                for item in (v.get("rows") or []) + (v.get("seats") or []):
                    if "behind" not in item:
                        item["behind"] = first_behind(_f(item.get("y"), 0.8))
                v["_behind_v072"] = True
                changed = True
        if changed:
            self._on_change()

    # ---------- settings ----------
    def settings(self) -> dict:
        return {**SETTINGS, **self.data["settings"]}

    def set_setting(self, key: str, value) -> None:
        self.data["settings"][key] = value
        self._on_change()

    # ---------- venues ----------
    def names(self) -> list[str]:
        return list(self.data["list"].keys())

    def get(self, name: str) -> dict:
        """The venue with cleaned rows/free seats, plus "seats_all" = every seat in fill order."""
        v = self.data["list"].get(name)
        if v is None:
            return {}
        rows = [_clean_row(r) for r in v.get("rows") or []]
        free = [_clean_seat(x) for x in v.get("seats") or []]
        out = {**VENUE_DEFAULTS, **v, "rows": rows, "seats": free,
               "layers": [_clean_layer(l) for l in v.get("layers") or []],
               "assign": dict(v.get("assign") or {})}
        out["seats_all"] = ordered_seats(rows, free, out.get("fill", "front"))
        out["throwables"] = clean_throwables(v.get("throwables"), name)
        return out

    def add(self, name: str) -> None:
        name = name.strip()
        if not name or name in self.data["list"]:
            raise ValueError(f"bad or duplicate venue name: {name!r}")
        self.data["list"][name] = {**VENUE_DEFAULTS, "scenes": [], "seats": [], "rows": [], "layers": [], "assign": {}}
        self._on_change()

    def rename(self, old: str, new: str) -> None:
        new = new.strip()
        if not new or new in self.data["list"]:
            raise ValueError(f"bad or duplicate venue name: {new!r}")
        self.data["list"] = {(new if k == old else k): v for k, v in self.data["list"].items()}
        self._on_change()

    def delete(self, name: str) -> None:
        if self.data["list"].pop(name, None) is not None:
            self._on_change()

    def update(self, name: str, save: bool = True, **vals) -> None:
        v = self.data["list"].setdefault(name, dict(VENUE_DEFAULTS))
        for k, val in vals.items():
            if k == "seats":
                val = [_clean_seat(x) for x in val]
            elif k == "rows":
                val = [_clean_row(r) for r in val]
            elif k == "layers":
                val = [_clean_layer(l) for l in val]
            elif k == "scenes":
                val = [x for x in dict.fromkeys(val) if x]
            elif k in ("spill", "joystick"):
                val = bool(val)
            elif k == "prompt":
                val = str(val or "")[:120]
            elif k == "fill":
                val = "back" if val == "back" else "front"
            elif k == "seating":
                val = "picked" if val == "picked" else "lineup"
            elif k == "size":
                val = max(40, min(1200, int(val)))
            elif k == "assign":
                val = {str(a): str(b) for a, b in (val or {}).items() if b}
            v[k] = val
        if "scenes" in vals:
            # a scene belongs to one venue: taking it here removes it elsewhere
            for other, ov in self.data["list"].items():
                if other != name:
                    ov["scenes"] = [x for x in ov.get("scenes") or [] if x not in v["scenes"]]
        if "layers" in vals:
            n = len(v["layers"])
            for item in (v.get("rows") or []) + (v.get("seats") or []):
                if item.get("behind") is not None and item["behind"] >= n:
                    item["behind"] = None
        if "rows" in vals or "seats" in vals:
            # forget picks for seats that no longer exist
            ids = {x["id"] for x in self.get(name)["seats_all"]}
            v["assign"] = {p: sid for p, sid in (v.get("assign") or {}).items() if sid in ids}
        if save:
            self._on_change()

    def for_scene(self, scene: str | None) -> str | None:
        if not scene:
            return None
        for name, v in self.data["list"].items():
            if scene in (v.get("scenes") or []):
                return name
        return None

    # ---------- picked seats ----------
    def owner_of(self, name: str, seat_id: str) -> str | None:
        for pid, sid in (self.data["list"].get(name, {}).get("assign") or {}).items():
            if sid == seat_id:
                return pid
        return None

    def can_take(self, name: str, seat_id: str, pid: str, actor: str, present: set,
                 friends: set, left_at: dict, now: float) -> tuple[bool, str]:
        """Can pid sit in seat_id? actor = admin | sm | friend | everyone.
        admin/sm: always. friend: only if nobody who's here sits there (otherwise ask to swap).
        Anyone else: also not while a friend's seat is still held for them."""
        v = self.get(name)
        if not v or seat_id not in {x["id"] for x in v["seats_all"]}:
            return False, "no such seat"
        if actor in ("admin", "sm"):
            return True, ""
        owner = self.owner_of(name, seat_id)
        if owner is None or owner == pid:
            return True, ""
        if owner in present:
            return False, "taken"
        held = owner in friends and now - left_at.get(owner, 0) < HOLD_SECONDS
        if held and actor != "friend":
            return False, "held"
        return True, ""

    def assign(self, name: str, pid: str, seat_id: str | None) -> None:
        """Put pid in seat_id (None = no seat). Whoever had that seat loses it."""
        v = self.data["list"].get(name)
        if v is None:
            return
        a = {p: sid for p, sid in (v.get("assign") or {}).items() if p != pid and sid != seat_id}
        if seat_id:
            a[str(pid)] = seat_id
        v["assign"] = a
        self._on_change()

    # ---------- seating ----------
    def seat(self, name: str, ids: Iterable[str]) -> list[dict]:
        """[{id, x, y, s, seat, seat_id}] for everyone shown. seat = number, 0 = spill lane.
        ids = people present, in lineup order."""
        v = self.get(name)
        seats = v.get("seats_all") or []
        ids = list(ids)
        st = self.settings()
        out = []
        if v.get("seating") == "picked":
            byid = {x["id"]: x for x in seats}
            taken, extra = set(), []
            for pid in ids:
                sid = v["assign"].get(pid)
                x = byid.get(sid)
                if x and sid not in taken:
                    taken.add(sid)
                    out.append(self._placed(pid, x))
                else:
                    extra.append(pid)
        else:
            for pid, x in zip(ids, seats):
                out.append(self._placed(pid, x))
            extra = ids[len(seats):]
        if not v.get("spill", True):
            extra = []
        n = len(extra)
        for j, pid in enumerate(extra):
            out.append({"id": pid, "x": round((j + 1) / (n + 1), 4), "y": float(st["overflow_y"]),
                        "s": float(st["overflow_scale"]), "seat": 0, "seat_id": "", "behind": None})
        return out

    @staticmethod
    def _placed(pid, x):
        return {"id": pid, "x": x["x"], "y": x["y"], "s": x["s"], "seat": x["num"], "seat_id": x["id"],
                "behind": x.get("behind")}

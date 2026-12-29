"""Per-user records and lineup logic for Call Strip v0.4.0.

Storage-agnostic: UserStore wraps a plain dict (the "users" section of the
app config) and calls on_change() after every edit so the app can save and
push fresh state over SSE.

Config shape:
    users = {
        "settings": {"default_priority": 3, "self_default_priority": 1},
        "groups": {"main": {...}, "duo": {"min_members": 2,
                                          "follow_source": "My Cam",
                                          "others_needed": 1}},
        "people": {"<discord id>": {"nickname": "", "priority": 3,
                                    "group": "main", "blocked": False,
                                    "name": "<last discord name>",
                                    "looks": {"scale": 1, "zoom": 1,
                                              "fx": 0.5, "fy": 0.5}}},
    }
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Callable, Iterable

MAIN = "main"
PRIORITY_MIN, PRIORITY_MAX = 1, 5

GROUP_DEFAULTS = {
    "min_members": 1,       # present members needed or they fall back to main
    "follow_source": "",    # OBS source this group rides on; hidden -> fall back
    "others_needed": 1,     # others (not you) needed to open this group's source
    "source_name": "",      # OBS browser source for this group (main uses the OBS tab's name)
    "strip": {},            # strip settings that differ from the Strip tab (blank = same)
}
MAIN_DEFAULTS = {"min_members": 1, "follow_source": "", "others_needed": 1,
                 "source_name": "", "strip": {}}
NEW_GROUP_DEFAULTS = {"min_members": 2, "follow_source": "", "others_needed": 1,
                      "source_name": "", "strip": {}}

PERSON_FIELDS = ("nickname", "priority", "group", "blocked", "name", "looks", "mic_ignore", "role",
                 # Callbox 1.1: edge effects, earned/gifted unlocks, own motion (+ overrides), outfits,
                 # touch actions (kiss permission + no-consent list, people whose pokes are muted)
                 "fx", "stats", "gifts", "motion", "motion_override", "outfits", "kiss", "kiss_list", "poke_muted")
# roles (v0.6.0): "" = everyone, friend = picks own seat, sm = Stage Manager (moves anyone, resets
# pictures, bans non-friends, switches venue). The host is admin and needs no role.
ROLES = ("", "friend", "sm")


def _clamp_priority(p) -> int:
    try:
        p = int(p)
    except (TypeError, ValueError):
        return 3
    return max(PRIORITY_MIN, min(PRIORITY_MAX, p))


@dataclass
class Member:
    """Someone currently in the call, as the roster sees them."""
    id: str
    join_seq: int
    discord_name: str = ""
    is_self: bool = False


@dataclass
class Lineup:
    groups: dict[str, list[str]] = field(default_factory=dict)   # group -> ordered ids
    open: dict[str, bool] = field(default_factory=dict)          # group -> show source?
    placed_in: dict[str, str] = field(default_factory=dict)      # id -> group used
    fell_back: set[str] = field(default_factory=set)             # ids moved to main


class UserStore:
    def __init__(self, data: dict | None = None,
                 on_change: Callable[[], None] | None = None):
        self.data = data if data is not None else {}
        self.data.setdefault("settings", {})
        self.data.setdefault("groups", {})
        self.data.setdefault("people", {})
        self.data["groups"].setdefault(MAIN, dict(MAIN_DEFAULTS))
        self._on_change = on_change or (lambda: None)

    # ---------- settings ----------
    @property
    def default_priority(self) -> int:
        return _clamp_priority(self.data["settings"].get("default_priority", 3))

    @property
    def self_default_priority(self) -> int:
        return _clamp_priority(self.data["settings"].get("self_default_priority", 1))

    def set_setting(self, key: str, value) -> None:
        self.data["settings"][key] = value
        self._on_change()

    # ---------- people ----------
    def person(self, uid: str) -> dict | None:
        return self.data["people"].get(str(uid))

    def saved_ids(self) -> list[str]:
        return list(self.data["people"].keys())

    def update_person(self, uid: str, **vals) -> dict:
        uid = str(uid)
        rec = self.data["people"].setdefault(uid, {})
        for k, v in vals.items():
            if k not in PERSON_FIELDS:
                raise KeyError(f"unknown person field: {k}")
            if k == "priority":
                v = _clamp_priority(v)
            elif k == "group":
                v = v if v in self.data["groups"] else MAIN
            elif k in ("blocked", "mic_ignore"):
                v = bool(v)
            elif k == "nickname":
                v = (v or "").strip()
            elif k == "role":
                v = v if v in ROLES else ""
            rec[k] = v
        self._on_change()
        return rec

    def forget_person(self, uid: str) -> None:
        if self.data["people"].pop(str(uid), None) is not None:
            self._on_change()

    def remember_name(self, uid: str, discord_name: str, avatar=None) -> None:
        """Keep the last-seen Discord name (and profile picture id) for saved people, so their
        picture can still be shown when they're not in the call."""
        rec = self.person(uid)
        if rec is None:
            return
        changed = False
        if discord_name and rec.get("name") != discord_name:
            rec["name"] = discord_name
            changed = True
        if avatar is not None and rec.get("avatar") != avatar:
            rec["avatar"] = avatar
            changed = True
        if changed:
            self._on_change()

    def priority_of(self, uid: str, is_self: bool = False) -> int:
        rec = self.person(uid)
        if rec and "priority" in rec:
            return _clamp_priority(rec["priority"])
        return self.self_default_priority if is_self else self.default_priority

    def group_of(self, uid: str) -> str:
        rec = self.person(uid)
        g = (rec or {}).get("group", MAIN)
        return g if g in self.data["groups"] else MAIN

    def is_blocked(self, uid: str) -> bool:
        return bool((self.person(uid) or {}).get("blocked", False))

    def role_of(self, uid: str) -> str:
        return (self.person(uid) or {}).get("role", "") or ""

    def is_friend(self, uid: str) -> bool:
        """Friends and Stage Managers both count as friends (protected from Stage Manager bans)."""
        return self.role_of(uid) in ("friend", "sm")

    def is_sm(self, uid: str) -> bool:
        return self.role_of(uid) == "sm"

    def friend_ids(self) -> set:
        return {pid for pid, rec in self.data["people"].items() if rec.get("role") in ("friend", "sm")}

    def mic_ignored(self, uid: str) -> bool:
        """Their mic reads as always talking: no hops, nobody turns toward them."""
        return bool((self.person(uid) or {}).get("mic_ignore", False))

    def venue_order(self, members: Iterable[Member]) -> list[str]:
        """Everyone not blocked, by priority then join (groups don't matter in venues)."""
        present = [m for m in members if not self.is_blocked(m.id)]
        present.sort(key=lambda m: (self.priority_of(m.id, m.is_self), m.join_seq))
        return [m.id for m in present]

    def display_name(self, uid: str, discord_name: str = "") -> str:
        """Custom nickname wins; otherwise whatever Discord gives
        (the roster already resolves server nick > global name > username)."""
        rec = self.person(uid) or {}
        return rec.get("nickname") or discord_name or rec.get("name", "")

    def looks_of(self, uid: str) -> dict | None:
        rec = self.person(uid)
        return dict(rec["looks"]) if rec and rec.get("looks") else None

    # ---------- groups ----------
    def groups(self) -> list[str]:
        return list(self.data["groups"].keys())

    def group_cfg(self, name: str) -> dict:
        base = MAIN_DEFAULTS if name == MAIN else GROUP_DEFAULTS
        return {**base, **self.data["groups"].get(name, {})}

    def add_group(self, name: str, **cfg) -> None:
        name = name.strip()
        if not name or name in self.data["groups"]:
            raise ValueError(f"bad or duplicate group name: {name!r}")
        self.data["groups"][name] = {**NEW_GROUP_DEFAULTS, **cfg}
        self._on_change()

    def update_group(self, name: str, **cfg) -> None:
        self.data["groups"].setdefault(name, {}).update(cfg)
        self._on_change()

    def rename_group(self, old: str, new: str) -> None:
        new = new.strip()
        if old == MAIN:
            raise ValueError("main can't be renamed")
        if not new or new in self.data["groups"]:
            raise ValueError(f"bad or duplicate group name: {new!r}")
        g = self.data["groups"]
        self.data["groups"] = {(new if k == old else k): v for k, v in g.items()}
        for rec in self.data["people"].values():
            if rec.get("group") == old:
                rec["group"] = new
        self._on_change()

    def delete_group(self, name: str) -> None:
        if name == MAIN:
            raise ValueError("main can't be deleted")
        self.data["groups"].pop(name, None)
        for rec in self.data["people"].values():
            if rec.get("group") == name:
                rec["group"] = MAIN
        self._on_change()

    # ---------- lineup ----------
    def lineup(self, members: Iterable[Member],
               hidden_sources: Iterable[str] = (),
               main_others_needed: int | None = None) -> Lineup:
        hidden = set(hidden_sources)
        present = [m for m in members if not self.is_blocked(m.id)]

        wanted: dict[str, list[Member]] = {g: [] for g in self.groups()}
        for m in present:
            wanted[self.group_of(m.id)].append(m)

        out = Lineup()
        final: dict[str, list[Member]] = {g: [] for g in self.groups()}
        for g, ms in wanted.items():
            cfg = self.group_cfg(g)
            fall_back = g != MAIN and (
                len(ms) < int(cfg["min_members"])
                or (cfg["follow_source"] and cfg["follow_source"] in hidden)
            )
            target = MAIN if fall_back else g
            final[target].extend(ms)
            if fall_back:
                out.fell_back.update(m.id for m in ms)

        for g, ms in final.items():
            ms.sort(key=lambda m: (self.priority_of(m.id, m.is_self), m.join_seq))
            out.groups[g] = [m.id for m in ms]
            for m in ms:
                out.placed_in[m.id] = g
            others = sum(1 for m in ms if not m.is_self)
            need = int(self.group_cfg(g)["others_needed"])
            if g == MAIN and main_others_needed is not None:
                need = int(main_others_needed)
            out.open[g] = bool(ms) and others >= max(1, need)
        return out

    # ---------- migration ----------
    def migrate_looks_people(self, looks_people: dict) -> int:
        """Fold v0.3.0 looks.people[<id>] into per-user records. Returns count."""
        n = 0
        for uid, lk in (looks_people or {}).items():
            lk = dict(lk)
            name = lk.pop("name", "")
            rec = self.data["people"].setdefault(str(uid), {})
            rec.setdefault("looks", lk)
            if name:
                rec.setdefault("name", name)
            n += 1
        if n:
            self._on_change()
        return n

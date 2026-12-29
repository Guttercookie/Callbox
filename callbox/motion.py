"""How each person's puppet moves: their own picks from the phone, with overrides on top.

Fields (all relative to the host's Puppets settings, so 1.0 = "as set in Callbox"):
  float  0..2   idle bob/drift
  sway   0..2   idle tilt
  hop    default | bounce | once | off    talking hop style ("default" = the host's setting)
  hop_h  0..2   hop height
  turn   true/false   turn toward whoever's talking

Who wins: the person's own pick < a per-person override (host or Stage Manager)
< an "everyone" override. Overrides only cover the fields they set; clearing one hands control back.
"""
DEFAULT = {"float": 1.0, "sway": 1.0, "hop": "default", "hop_h": 1.0, "turn": True}
HOPS = ("default", "bounce", "once", "off")
RANGES = {"float": (0.0, 2.0), "sway": (0.0, 2.0), "hop_h": (0.0, 2.0)}


def clean(m, partial=False):
    """Valid values only. partial=True keeps only the fields given (for overrides)."""
    m = m if isinstance(m, dict) else {}
    out = {} if partial else dict(DEFAULT)
    for k, (lo, hi) in RANGES.items():
        if k in m:
            try:
                out[k] = round(max(lo, min(hi, float(m[k]))), 2)
            except (TypeError, ValueError):
                pass
    if m.get("hop") in HOPS:
        out["hop"] = m["hop"]
    if "turn" in m:
        out["turn"] = bool(m["turn"])
    return out


def effective(own, person_override=None, everyone_override=None):
    """(values, which fields are locked by an override)."""
    out = clean(own)
    locked = set()
    for ov in (person_override, everyone_override):
        ov = clean(ov, partial=True)
        out.update(ov)
        locked |= set(ov)
    return out, sorted(locked)

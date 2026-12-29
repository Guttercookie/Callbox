"""Fun stuff people do from the phone (v0.10.0): reactions, poke / high-five, throwing things.

Throwables come from one catalog so new ones are a few lines here (plus optional pictures picked in
the Fun tab). Each item says how it flies and what happens when it lands:
  path:  "lob" (arcs up and over) | "glide" (floats with a little wave, nose first)
  hit:   what happens to a puppet it hits: "bonk" (wobble + stars) | "splat" (wobble + a splat that
         sticks to them for a bit) | "catch" (they hop happily)
  cam:   what happens when it's thrown at the cam: "splat" (sticks, slides down, fades) | "bonk"
         (bounces off and drops) | "drop" (lands and falls away)
"""
from __future__ import annotations

ITEMS = {
    "plane":   {"label": "Paper airplane", "emoji": "✈️", "path": "glide", "hit": "bonk",  "cam": "bonk"},
    "spitwad": {"label": "Spitwad",        "emoji": "",   "path": "lob",   "hit": "splat", "cam": "splat",
                "blob": "#e9e6dc"},
    "rose":    {"label": "Rose",           "emoji": "🌹", "path": "lob",   "hit": "catch", "cam": "drop"},
    "tomato":  {"label": "Tomato",         "emoji": "🍅", "path": "lob",   "hit": "splat", "cam": "splat",
                "blob": "#d8322a"},
}

# which throwables a venue gets until it's set in the Fun tab (guessed from the venue's name)
GUESS = (("class", ["plane", "spitwad"]), ("school", ["plane", "spitwad"]),
         ("theat", ["rose", "tomato"]), ("stage", ["rose", "tomato"]), ("show", ["rose", "tomato"]))

REACTIONS = "👏 😂 😮 💀 ❤️ 🔥"

# sound slots (Fun tab). Silent until a file is picked. Phones with the remote open play them;
# the Call Venue source plays them too when "sfx_stream" is on.
SOUNDS = [("throw", "Throw (whoosh)"), ("splat", "Splat"), ("bonk", "Bonk"), ("catch", "Catch (rose)"),
          ("poke", "Poke"), ("high5", "High-five"), ("hug", "Hug"), ("kiss", "Kiss"), ("react", "Reaction pop"), ("ovation", "Standing ovation"),
          ("hammer", "Ban hammer"), ("join", "Someone joined"), ("leave", "Someone left")]
FLIGHT_MS = 900          # how long a throw flies (venue page + sound timing)
CONTACT_MS = 450         # poke / high-five: when they touch
HAMMER_MS = 676          # when the ban hammer lands
HIT_SOUND = {"splat": "splat", "bonk": "bonk", "catch": "catch", "drop": "catch"}

FUN_SETTINGS = {
    "fun_on": True,              # the phone's Fun tab
    "reactions": REACTIONS,      # space-separated emoji people can pop over their puppet
    "cd_react": 1.5,             # seconds between reactions, per person
    "cd_poke": 8.0,              # ... pokes / high-fives
    "cd_throw": 5.0,             # ... throws
    "poke_limit": 4,             # this many pokes from one person within poke_window s -> "mute their pokes?"
    "poke_window": 30,
    "touch_wait": 6,             # seconds to high-five back / answer a hug
    "cd_sign": 20.0,             # seconds between signs, per person
    "sign_seconds": 10,          # how long a sign stays up
    "sign_block": "",            # comma-separated words a sign can't contain (links are never allowed)
    "cam_throws": True,          # things can be thrown at the host's cam source (drawn by the Call Splats source)
    "cam_source": "",            # which OBS source is the cam ("" = guess: first with "cam"/"obsbot" in its name)
    "splat_seconds": 8.0,        # how long a splat stays on the cam (slides down, then fades)
    "fun_log": True,
    "sfx_stream": False,         # also play the sounds from the Call Venue source in OBS
    "sfx_volume": 0.8,             # throws and pokes show in the Call Log
    "ovation": True,             # lots of 👏 at once -> everyone bounces
    "ovation_people": 3,         # at least this many different people ...
    "ovation_share": 0.5,        # ... and at least this share of the people in the call
    "ovation_window": 4.0,       # within this many seconds
}


def guess_throwables(name: str) -> list:
    n = (name or "").lower()
    for word, items in GUESS:
        if word in n:
            return list(items)
    return []


def clean_throwables(val, name: str) -> list:
    if val is None:
        return guess_throwables(name)
    return [k for k in val if k in ITEMS]


def reaction_list(st: dict) -> list:
    return [e for e in str(st.get("reactions", REACTIONS)).split() if e][:12]

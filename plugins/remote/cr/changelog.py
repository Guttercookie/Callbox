"""What changed in each version. Newest first. Every update adds one entry at the
top; the app shows anything newer than the version you last opened."""

CHANGES = [
    ("1.5.0", "2026-11-21", [
        "Fun tab on the phone: reactions, throwing things at people or the cam, poke and high-five (needs Call Strip 0.10.0).",
        "Sound effects: phones with the remote open play the sounds you pick in Call Strip's Fun tab.",
        "My puppet is now called Puppet.",
    ]),
    ("1.4.1", "2026-11-21", [
        "Animated GIF/WebP pictures play on stream (needs Call Strip 0.8.1).",
    ]),
    ("1.4.0", "2026-11-21", [
        "Linked to Call Strip: the phone page now has My puppet, Seat and Stage tabs (keep both apps open).",
        "My puppet: a joystick that waves your puppet on stream live, and Normal/Talking/Muted/Deafened picture uploads.",
        "Seat: friends pick their own seat or ask someone to swap (requests expire after 30 seconds).",
        "Stage: Stage Managers switch venues, move seats, reset pictures and ban.",
        "When the venue switches to one with picked seats, the QR pops up with \"Scan here to pick your seat\".",
    ]),
    ("1.3.0", "2026-11-20", [
        "What's new: this window pops up once after an update, and the What's new button brings it back.",
        "Ticker look: size, colors, background, font, speed, scroll direction, scroll or hold, and passes "
        "(Promo tab → Ticker look…).",
        "Alerts tab: a sound on your PC when someone joins the remote, with your own .wav and a volume setting.",
        "On-cam popups: \"Name used Effect\" (and optionally \"Name joined\") slide in on screen. Add the popup "
        "Browser source from the Alerts tab. Popup look… changes them.",
        "Friend powers: in People, give someone faster, slower or instant cooldowns. It's saved by Discord ID, "
        "so it carries over to every session.",
    ]),
    ("1.2.0", "2026-11-20", [
        "Promo: every 10 minutes a ticker scrolls across the top and the QR pops up with a caption.",
        "If sign-in is off, the ticker says to ask for the QR and the QR stays hidden.",
        "Promo tab: interval, QR time, texts, speed, Show now, Copy ticker address.",
    ]),
    ("1.1.0", "2026-11-19", [
        "Discord sign-in, with blocking, an allowlist and a minimum account age.",
        "Closing the window hides it to the tray. Only one copy runs at a time.",
    ]),
    ("1.0.0", "2026-11-19", [
        "First version: link + QR remote, effects.json buttons, spam limits.",
    ]),
]


def _v(s):
    try:
        return tuple(int(x) for x in s.split("."))
    except Exception:
        return (0,)


def since(last_seen):
    """Entries newer than last_seen (all of them if last_seen is empty is too much,
    so a blank last_seen shows just the newest)."""
    if not last_seen:
        return CHANGES[:1]
    return [c for c in CHANGES if _v(c[0]) > _v(last_seen)]

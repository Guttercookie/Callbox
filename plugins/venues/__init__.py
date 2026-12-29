"""Venues: popsicle-stick puppets in OBS scenes (seats, the designer, turning, the ban hammer)."""
import os

from callbox.plugins import Plugin
from .ui_venues import VenuesMixin

HERE = os.path.dirname(os.path.abspath(__file__))

PLUGIN = Plugin(
    id="venues",
    name="Venues",
    version="1.2.1",
    description="Popsicle-stick puppets that sit in your OBS scenes. Seats, the venue designer, "
                "heads turning toward whoever's talking, seat picking from the remote, and the ban hammer.",
    mixin=VenuesMixin,
    sections=[("stage", "Venues", "_sec_venues", 10), ("stage", "Puppets", "_sec_puppets", 20),
              ("home", "Stage", "_tile_stage", 30, {"goto": ("stage", "Venues")})],
    hooks={
        "init": "_venues_init",
        "publish": "_venues_publish",
        "local_api": "_venues_local_api",
        "remote_api": "_venues_remote_api",
        "remote_me": "_venues_remote_me",
        "sm_action": "_venues_sm_action",
        "media": "_venues_media",
        "scene": "_venues_scene",
        "pump": "_venues_pump",
        "call_menu": "_venues_call_menu",
        "ban_wait": "_venues_ban_wait",
        "ban_swing": "_venues_ban_swing",
        "browser_sources": "_venues_sources",
        "obs_add": "_venues_obs_add",
    },
    web_dir=os.path.join(HERE, "web"),
    pages={"/venue": "venue.html", "/designer": "designer.html"},
    order=10,
    changelog=[("1.2.1", "2026-12-29", ["The setup window can add this plugin's OBS source for you."]),
               ("1.2.0", "2026-11-30", ["Venues and Puppets are sections of the Stage tab now. Puppet settings "
                                        "are sliders, with the timings under Advanced.",
                                        "Home has a Stage tile: which venue is showing, Open designer, Preview.",
                                        "Test people moved to Home (with talk at random, mute one, deafen one)."]),
               ("1.1.0", "2026-11-29", ['Puppets wear their edge effects (boil, shapes, colors, glow, sparkles, holo).', 'Per-person motion, mic bounce, AFK droop with Zzz, spotlight dimming, signs, hugs and kisses on stage.']), ("1.0.0", "2026-11-29", [
        "Venues is its own plugin now: everything from Call Strip 0.11 (puppets, seats, designer, ban hammer).",
    ])],
)

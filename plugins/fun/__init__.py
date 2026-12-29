"""Fun: reactions, pokes, high-fives and throwing things at puppets or your cam from the phone."""
import os

from callbox.plugins import Plugin
from .ui_fun import FunMixin

HERE = os.path.dirname(os.path.abspath(__file__))

PLUGIN = Plugin(
    id="fun",
    name="Fun",
    version="1.2.1",
    description="The phone's Fun tab: emoji reactions, pokes and high-fives, standing ovations, and "
                "throwing things at puppets or at your cam (Call Splats).",
    mixin=FunMixin,
    sections=[("stage", "Fun", "_sec_fun", 30), ("person", "Kisses", "_person_kisses", 60, {"collapsed": True})],
    hooks={"init": "_fun_init", "remote_api": "_fun_remote_api", "remote_me": "_fun_remote_me",
           "sm_action": "_fun_sm_action",
           "browser_sources": "_fun_sources", "obs_add": "_fun_obs_add"},
    web_dir=os.path.join(HERE, "web"),
    pages={"/splat": "splat.html"},
    requires=["venues"],
    order=20,
    changelog=[("1.2.1", "2026-12-29", ["The setup window can add this plugin's OBS source for you."]),
               ("1.2.0", "2026-11-30", ["Fun is a section of the Stage tab now; cooldowns and thresholds are under "
                                        "Advanced.", "Kisses moved to each person's page (People)."]),
               ("1.1.1", "2026-11-29", ['Fun works outside venues: with no venue showing, you can poke/high-five/hug/kiss/react with anyone on the strip.']), ("1.1.0", "2026-11-29", ['Touch actions: pokes (anyone can mute someone who keeps poking), high-fives only when both press, hugs as an offer to accept, kisses only for people a Stage Manager or you turned on (Fun tab → Kisses).', 'Signs: hold up a short cardboard sign (cooldown, blocked words, no links).']), ("1.0.0", "2026-11-29", [
        "Fun is its own plugin now: reactions, pokes, high-fives, throws and Call Splats from Call Strip 0.11.",
    ])],
)

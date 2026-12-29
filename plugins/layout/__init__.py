"""Springy layout: an OBS script that keeps a scene arranged on its own. Show or hide something and the rest
slide and resize to use the space. The script works without Callbox; this plugin ships it, helps load it, and
puts its filters on a scene. Nothing else in Callbox needs it."""
from callbox.plugins import Plugin
from .ui_layout import LayoutMixin

PLUGIN = Plugin(
    id="layout",
    name="Springy layout",
    version="1.0.0",
    description="Optional. An OBS script that arranges a scene for you: hide your cam and your main window slides "
                "over to fill the gap, with springs. It takes over where things sit in the scenes you put it on.",
    mixin=LayoutMixin,
    sections=[("stage", "Springy layout", "_sec_layout_plugin", 40)],
    order=40,
    changelog=[("1.0.0", "2026-12-29", ["The Flex Layout script (0.4.0) as a plugin, with help loading it into OBS and "
                                        "putting it on a scene, and a way to take it off again."])],
)

"""Remote: the phone remote. A link/QR people open to press effect buttons on your cam,
change their picture, steer their puppet, pick seats and use Fun stuff. Includes the promo ticker,
on-cam popups, alerts and Discord sign-in."""
import os

from callbox.plugins import Plugin
from callbox.theme import T

HERE = os.path.dirname(os.path.abspath(__file__))


class RemoteMixin:
    def _remote_plugin_init(self):
        from .cr import config as rconfig
        self.remote = None
        sec = self.cfg.data.setdefault("remote", {})

        def save():
            with self.cfg.lock:
                self.cfg.save()
        rconfig.bind(lambda: sec, save)
        # one set of OBS connection settings: Callbox's (Settings → OBS)
        sec.setdefault("obs", {}).update(host=self.cfg.get("obs", "host"), port=self.cfg.get("obs", "port"),
                                         password=self.cfg.get("obs", "password"))
        # 1.2.0: one Discord app for the call and the remote's sign-in (Settings → Discord)
        auth = sec.setdefault("auth", {})
        for k in ("client_id", "client_secret"):
            if self.cfg.get("discord", k):
                auth[k] = self.cfg.get("discord", k)
        # 1.2.0: one ban. People the remote had blocked are banned from Callbox now.
        old = auth.get("blocked") or {}
        if old:
            with self.cfg.lock:
                for uid, name in old.items():
                    if str(uid).isdigit():
                        self.users.update_person(str(uid), blocked=True, **({"name": name} if name else {}))
                auth["blocked"] = {}
                self.cfg.save()

    def _remote_comp(self):
        """The remote's working part, made the first time a section needs it."""
        if self.remote is None:
            from .component import RemoteComponent
            self.remote = RemoteComponent(self)
            self.remote.auth.banned = self.users.is_blocked
        return self.remote

    # ---- sections (1.2.0) -------------------------------------------------------------------------
    def _rsec_live(self, s):
        self._remote_comp().build_live(s)

    def _rsec_fx(self, s):
        self._remote_comp().build_fx(s)

    def _rsec_activity(self, s):
        self._remote_comp().build_activity(s)

    def _rsec_login(self, s):
        self._remote_comp().build_login(s)

    def _rsec_promo(self, s):
        self._remote_comp().build_promo(s)

    def _rsec_alerts(self, s):
        self._remote_comp().build_alerts(s)

    def _rtile(self, body):
        return self._remote_comp().tile(body)

    def _rperson(self, s):
        return self._remote_comp().person_section(s)

    def _remote_tray(self):
        def toggle():
            self.ui_q.put(("call", self._remote_comp().toggle_live, ()))

        def chrome():
            self.ui_q.put(("call", self._remote_comp().open_chrome, ()))
        live = lambda: bool(self.remote and self.remote.live)
        return [("Remote on", toggle, live, None),
                ("Open remote in Chrome", chrome, None, lambda: bool(self.remote and self.remote.live and self.remote.link))]

    def _remote_sources(self, base):
        out = []
        if self.remote:
            out += [("Remote Ticker", self.remote.overlay.url("ticker")),
                    ("Remote Popups", self.remote.overlay.url("popups"))]
        return out + [("Callbox Promo", base + "/promo")]

    def _remote_obs_add(self, base):
        from .cr import qr
        r = self._remote_comp()
        return [{"name": r.cfg["qr"]["source_name"], "image": qr.QR_PNG, "place": "corner", "hidden": True, "on": True,
                 "why": "The code people scan. Callbox shows and hides it."},
                {"name": "Remote Ticker", "url": r.overlay.url("ticker"), "place": "top", "height": 90, "on": True,
                 "why": "A line across the top now and then, telling people they can scan."},
                {"name": "Remote Popups", "url": r.overlay.url("popups"), "place": "full", "on": True,
                 "why": "Says who pressed what."}]

    def _remote_discord_changed(self):
        if self.remote:
            self.remote.update_login_status()

    def _remote_started(self):
        self._remote_comp().start()
    def _remote_show_prompt(self, text):
        if not self.remote:
            return None
        self.remote.post(self.remote.venue_prompt, text)
        return True

    def _remote_is_live(self):
        return bool(self.remote and self.remote.live) if self.remote else None

    def _remote_shutdown(self):
        if self.remote:
            self.remote.stop()

    def _remote_obs_changed(self):
        """Callbox's OBS settings changed: the remote's own OBS link follows."""
        if not self.remote:
            return
        self.remote.cfg["obs"].update(host=self.cfg.get("obs", "host"), port=self.cfg.get("obs", "port"),
                                      password=self.cfg.get("obs", "password"))
        self.remote.obs._drop()          # it reconnects with the new settings on its own


PLUGIN = Plugin(
    id="remote",
    name="Remote",
    version="1.3.1",
    description="The phone remote: a link and QR people use to press effect buttons on "
                "your cam, change their picture, steer their puppet and pick seats. Promo ticker, on-cam "
                "popups, alerts and Discord sign-in included.",
    mixin=RemoteMixin,
    sections=[("remote", "Live", "_rsec_live", 10), ("remote", "Effects", "_rsec_fx", 20),
              ("remote", "Activity", "_rsec_activity", 30), ("remote", "Sign-in", "_rsec_login", 40),
              ("remote", "Promo", "_rsec_promo", 50), ("remote", "Alerts", "_rsec_alerts", 60),
              ("home", "Remote", "_rtile", 20, {"goto": ("remote", "Live")}),
              ("person", "Remote cooldowns", "_rperson", 70, {"collapsed": True})],
    web_dir=os.path.join(HERE, "promo_web"),
    pages={"/promo": "promo.html"},
    hooks={"init": "_remote_plugin_init", "started": "_remote_started", "show_prompt": "_remote_show_prompt",
           "remote_live": "_remote_is_live", "shutdown": "_remote_shutdown", "obs_changed": "_remote_obs_changed",
           "tray_items": "_remote_tray", "browser_sources": "_remote_sources",
           "obs_add": "_remote_obs_add",
           "discord_app_changed": "_remote_discord_changed"},
    order=30,
    changelog=[("1.3.1", "2026-12-29", [
        "With a new Discord app, the first Go Live shows the one address to add to it, so setup is shorter."]),
        ("1.3.0", "2026-12-29", [
        "The sign-in page's address is filled in already, so a new setup only needs the client ID and secret.",
        "Harder to abuse: limits on how fast one person can send things or upload pictures, a cap on open "
        "connections, and nobody can send mic levels for someone else.",
        "Only the tunnel can reach the remote now, not other devices on your network."]),
        ("1.2.0", "2026-11-30", [
        "The remote is manual now: the virtual cam no longer starts it, and nothing stops it on its own. Turn it on "
        "and off on the Remote tab, on Home, or from the tray (Remote on ✓).",
        "Open remote in Chrome: on the Remote tab, Home and the tray (the default browser if Chrome isn't there).",
        "Remote tab sections: Live, Effects, Activity, Sign-in, Promo, Alerts. Client ID / secret live only in "
        "Settings → Discord (it's one app).",
        "Discord sign-in is always on: the old sign-in-off settings are gone, and the remote won't go live until "
        "sign-in is set up.",
        "Block is now Ban from Callbox (one ban for everything). Cooldown speed and the allowlist are on each "
        "person's page."]),
        ("1.1.2", "2026-11-29", ['Phone: the edge color picker stays open while you pick a color (it used to close right away).', 'Logging in on the remote page no longer disconnects the call strip from Discord (it was revoking the whole app permission).']), ("1.1.1", "2026-11-29", ['Promo puppet fixed: a random person in the call, wearing the effect, leans in from off-screen right and lands just above your QR. It waits until their picture is baked. Callbox adds a "Callbox Promo" browser source to the scenes that have your QR.']), ("1.1.0", "2026-11-29", ['Phone: Edge effects picker with locks, How your puppet moves (+ Defaults), Mic bounce, Outfits, signs, hugs/kisses, high-five-back and hug offers, mute-their-pokes popup.', 'Stage Managers: calm mode, spotlight, motion overrides, kisses per person.', 'Promo: rotates lines about puppet effects, and your puppet wearing that effect leans in from the side (on the Remote Popups source). Toggles on the Promo tab.']), ("1.0.0", "2026-11-29", [
        "Cam Remote 1.5 is the Remote plugin now, in Callbox's Remote tab, in Callbox's theme.",
        "Settings moved into Callbox (OBS connection comes from the OBS tab). Your effects, sounds and "
        "sign-in setup were copied over.",
        "Phone tabs follow your plugins: Seat/Stage only show with Venues on, Fun only with Fun on.",
    ])],
)

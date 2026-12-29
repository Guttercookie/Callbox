"""Shows/hides the strip sources in OBS through obs-websocket v5, and watches the
sources groups ride on (like the cam), so a group can fall back to the main strip.

It only flips sources' visibility (the eye). The flex-layout engine sees that like a
Stream Deck toggle and does the lane opening/closing animation itself.

Watching: a followed source counts as shown when it's enabled in the current program
scene (inside enabled groups). flex-layout turns a hidden element back on until its
exit animation finishes, so "shown again" only counts after it stays on for
show_debounce_ms. Hiding counts right away.
"""
import base64
import hashlib
import json
import threading
import time
import uuid

from .miniws import WebSocket

EVENTS_SCENES, EVENTS_SCENE_ITEMS = 1 << 2, 1 << 7
WATCH_EVENTS = {"CurrentProgramSceneChanged", "SceneItemEnableStateChanged",
                "SceneItemCreated", "SceneItemRemoved", "SceneListChanged"}


class OBSLink(threading.Thread):
    def __init__(self, cfg, log, status, on_watch=None, on_scene=None):
        super().__init__(daemon=True, name="obs")
        self.cfg, self.log, self.status = cfg, log, status
        self.on_watch = on_watch or (lambda hidden: None)
        # v0.5.0: venues follow the program scene
        self.on_scene = on_scene or (lambda scene: None)
        self.program_scene = None
        self.scenes = []          # every scene name, for the Venues tab
        self.canvas = (1920, 1080)
        self.want_scene = None    # v0.8.0: Stage Managers switch venues from the remote
        # v0.10.0: where the cam source is on screen, so things thrown at it land on it
        self.cam_name = ""        # "" = guess (first source with "cam" or "obsbot" in its name)
        self.cam_rect = None      # (x, y, w, h) as fractions of the canvas, or None if not showing
        self.cam_found = ""       # the source it found
        self.sources_here = []    # source names in the program scene (for picking the cam)
        self._cam_at = 0.0
        self.ws = None
        self.lock = threading.Lock()
        self.want = {}            # source name -> desired visibility
        self.watch = set()        # source names groups ride on
        self.raw = {}             # watched name -> enabled in program scene right now
        self.reported = {}        # watched name -> what we last told the app
        self.since = {}           # watched name -> when it turned back on
        self.dirty = threading.Event()
        self.recheck = threading.Event()
        self._stop = threading.Event()
        self._restart = threading.Event()

    def set_wants(self, wants):
        """wants: {source name: visible}. Only changed names cause OBS calls."""
        with self.lock:
            changed = any(self.want.get(k) != v for k, v in wants.items())
            self.want.update(wants)
        if changed:
            self.dirty.set()

    def set_watch(self, names):
        names = {n for n in names if n}
        with self.lock:
            if names == self.watch:
                return
            self.watch = names
        self.recheck.set()

    def hidden(self):
        with self.lock:
            return {n for n in self.watch if not self.reported.get(n, False)}

    def restart(self):
        self._restart.set()
        self.dirty.set()

    def stop(self):
        self._stop.set()
        self.dirty.set()

    # ---- connection --------------------------------------------------------------
    def _connect(self):
        o = self.cfg.section("obs")
        self.status("connecting", "Connecting to OBS…")
        ws = WebSocket(o.get("host") or "127.0.0.1", o.get("port") or 4455, "obswebsocket.json")
        hello = json.loads(ws.recv())
        auth = (hello.get("d") or {}).get("authentication")
        ident = {"rpcVersion": 1, "eventSubscriptions": EVENTS_SCENES | EVENTS_SCENE_ITEMS}
        if auth:
            pw = o.get("password") or ""
            secret = base64.b64encode(hashlib.sha256((pw + auth["salt"]).encode()).digest()).decode()
            ident["authentication"] = base64.b64encode(
                hashlib.sha256((secret + auth["challenge"]).encode()).digest()).decode()
        ws.send(json.dumps({"op": 1, "d": ident}))
        try:
            reply = json.loads(ws.recv())
        except Exception:
            raise ConnectionError("OBS refused the login (check the WebSocket password)")
        if reply.get("op") != 2:
            raise ConnectionError(f"Unexpected OBS reply: {reply}")
        self.ws = ws
        self.status("ok", "Connected to OBS")
        self.log("OBS: connected")

    def _req(self, rtype, data=None):
        rid = str(uuid.uuid4())
        self.ws.send(json.dumps({"op": 6, "d": {"requestType": rtype, "requestId": rid,
                                                 "requestData": data or {}}}))
        while True:
            msg = json.loads(self.ws.recv())
            d = msg.get("d") or {}
            if msg.get("op") == 5:
                self._on_event(d)
                continue
            if msg.get("op") == 7 and d.get("requestId") == rid:
                st = d.get("requestStatus") or {}
                if not st.get("result"):
                    raise RuntimeError(f"{rtype}: {st.get('comment') or st.get('code')}")
                return d.get("responseData") or {}

    def _on_event(self, d):
        if d.get("eventType") in WATCH_EVENTS:
            self.recheck.set()

    # ---- walking scenes ---------------------------------------------------------------
    def _items(self, scene):
        try:
            return self._req("GetSceneItemList", {"sceneName": scene}).get("sceneItems", [])
        except RuntimeError:
            return self._req("GetGroupSceneItemList", {"sceneName": scene}).get("sceneItems", [])

    def _walk(self, scene, parent_on=True, seen=None):
        """Yields (container, item, effectively_on) for a scene and its groups."""
        seen = seen if seen is not None else set()
        if scene in seen:
            return
        seen.add(scene)
        for it in self._items(scene):
            on = parent_on and bool(it.get("sceneItemEnabled"))
            yield scene, it, on
            if it.get("isGroup"):
                yield from self._walk(it["sourceName"], on, seen)

    # ---- applying -----------------------------------------------------------------
    def _apply(self, wants):
        found = {n: 0 for n in wants}
        seen = set()
        for sc in self._req("GetSceneList").get("scenes", []):
            for container, it, _on in self._walk(sc["sceneName"], True, seen):
                name = it.get("sourceName")
                if name in wants:
                    found[name] += 1
                    if bool(it.get("sceneItemEnabled")) != wants[name]:
                        self._req("SetSceneItemEnabled", {"sceneName": container,
                                                          "sceneItemId": it["sceneItemId"],
                                                          "sceneItemEnabled": wants[name]})
        missing = [n for n, c in found.items() if not c]
        main = self.cfg.get("obs", "source_name")
        if missing:
            self.status("warn", "Not in any scene: " + ", ".join(f'"{n}"' for n in missing))
        else:
            mv = wants.get(main)
            extra = sum(1 for n, v in wants.items() if v and n != main)
            txt = f"Strip {'shown' if mv else 'hidden'}" if mv is not None else "Strips updated"
            self.status("ok", txt + (f" + {extra} group strip{'s' * (extra != 1)}" if extra else ""))

    # ---- watching -----------------------------------------------------------------
    def _check_scene(self):
        data = self._req("GetCurrentProgramScene")
        scene = data.get("currentProgramSceneName") or data.get("sceneName")
        names = [s.get("sceneName") for s in self._req("GetSceneList").get("scenes", [])]
        names.reverse()   # OBS lists bottom-up; show them in the dock's order
        with self.lock:
            self.scenes = [n for n in names if n]
        if scene != self.program_scene:
            self.program_scene = scene
            self.on_scene(scene)
        return scene

    def _check_watch(self, immediate=False):
        scene = self._check_scene()
        with self.lock:
            watch = set(self.watch)
        if not watch:
            return
        raw = {n: False for n in watch}
        for _c, it, on in self._walk(scene):
            if it.get("sourceName") in raw and on:
                raw[it["sourceName"]] = True
        now = time.time()
        with self.lock:
            for n, v in raw.items():
                if v:
                    self.since.setdefault(n, now)
                else:
                    self.since.pop(n, None)
            self.raw = raw
        self._settle(immediate)

    def _settle(self, immediate=False):
        delay = max(0, int(self.cfg.get("users", "settings").get("show_debounce_ms", 1500))) / 1000
        now = time.time()
        changed = False
        with self.lock:
            for n in self.watch:
                v = self.raw.get(n, False)
                if v and not immediate and n in self.reported and now - self.since.get(n, now) < delay:
                    v = self.reported.get(n, False)   # not settled yet: keep last answer
                if self.reported.get(n) != v:
                    self.reported[n] = v
                    changed = True
            hidden = {n for n in self.watch if not self.reported.get(n, False)}
        if changed:
            self.on_watch(hidden)

    # ---- the cam on screen (v0.10.0) -----------------------------------------------------
    @staticmethod
    def _rect(tr):
        """Top-left x, y and size of what an item actually draws (alignment, crop and bounds aware).
        With a bounding box, the picture is fitted inside the box (scale inner, to width, ...),
        so the drawn area can be narrower than the box itself."""
        f = lambda k, d=0.0: float(tr.get(k) or d)
        x, y = f("positionX"), f("positionY")
        al = int(tr.get("alignment", 5))
        bt = tr.get("boundsType", "OBS_BOUNDS_NONE") or "OBS_BOUNDS_NONE"
        if bt == "OBS_BOUNDS_NONE":
            w, h = f("width"), f("height")
            x -= w if al & 2 else 0 if al & 1 else w / 2
            y -= h if al & 8 else 0 if al & 4 else h / 2
            return x, y, w, h
        bw, bh = f("boundsWidth"), f("boundsHeight")
        bx = x - (bw if al & 2 else 0 if al & 1 else bw / 2)
        by = y - (bh if al & 8 else 0 if al & 4 else bh / 2)
        sw = f("sourceWidth") - f("cropLeft") - f("cropRight")
        sh = f("sourceHeight") - f("cropTop") - f("cropBottom")
        if sw <= 0 or sh <= 0 or bt == "OBS_BOUNDS_STRETCH":
            return bx, by, bw, bh
        rx, ry = bw / sw, bh / sh
        sc = {"OBS_BOUNDS_SCALE_INNER": min(rx, ry), "OBS_BOUNDS_SCALE_OUTER": max(rx, ry),
              "OBS_BOUNDS_SCALE_TO_WIDTH": rx, "OBS_BOUNDS_SCALE_TO_HEIGHT": ry,
              "OBS_BOUNDS_MAX_ONLY": min(1.0, rx, ry)}.get(bt, min(rx, ry))
        w, h = sw * sc, sh * sc
        ba = int(tr.get("boundsAlignment", 0))
        x0 = bx + ((bw - w) if ba & 2 else 0 if ba & 1 else (bw - w) / 2)
        y0 = by + ((bh - h) if ba & 8 else 0 if ba & 4 else (bh - h) / 2)
        # keep it inside the box (scale outer / to width can spill past it)
        x1, y1 = max(x0, bx), max(y0, by)
        x2, y2 = min(x0 + w, bx + bw), min(y0 + h, by + bh)
        return x1, y1, max(0.0, x2 - x1), max(0.0, y2 - y1)

    def _check_cam(self):
        scene = self.program_scene
        if not scene:
            return
        names, hits = [], []

        def walk(sc, ox, oy, sx, sy, on, seen):
            if sc in seen:
                return
            seen.add(sc)
            for it in self._items(sc):
                name = it.get("sourceName") or ""
                en = on and bool(it.get("sceneItemEnabled"))
                tr = it.get("sceneItemTransform") or {}
                x, y, w, h = self._rect(tr)
                ax, ay, aw, ah = ox + x * sx, oy + y * sy, w * sx, h * sy
                if name not in names:
                    names.append(name)
                if en and aw > 1 and ah > 1:
                    hits.append((name, (ax, ay, aw, ah)))
                if it.get("isGroup"):
                    walk(name, ax, ay, sx * float(tr.get("scaleX") or 1), sy * float(tr.get("scaleY") or 1), en, seen)

        walk(scene, 0.0, 0.0, 1.0, 1.0, True, set())
        want = self.cam_name
        pick = next((h for h in hits if h[0] == want), None) if want else \
            next((h for h in hits if any(k in h[0].lower() for k in ("cam", "obsbot"))
                  and not h[0].lower().startswith("call ")), None)
        cw, ch = self.canvas
        with self.lock:
            self.sources_here = [n for n in names if n]
            if pick:
                x, y, w, h = pick[1]
                self.cam_rect = (round(x / cw, 4), round(y / ch, 4), round(w / cw, 4), round(h / ch, 4))
                self.cam_found = pick[0]
            else:
                self.cam_rect, self.cam_found = None, ""

    def set_scene(self, name):
        """Switch OBS's program scene (done on the OBS thread)."""
        self.want_scene = name
        self.dirty.set()

    def run(self):
        backoff = 3
        while not self._stop.is_set():
            try:
                if self._restart.is_set() and self.ws:
                    self.ws.close()
                    self.ws = None
                self._restart.clear()
                first = False
                if not self.ws:
                    self._connect()
                    backoff = 3
                    first = True
                    try:
                        v = self._req("GetVideoSettings")
                        self.canvas = (int(v.get("baseWidth") or 1920), int(v.get("baseHeight") or 1080))
                    except Exception:
                        pass
                    self.dirty.set()   # re-apply after every (re)connect
                    self.recheck.set()
                    beat = time.time()
                if self.dirty.is_set():
                    self.dirty.clear()
                    with self.lock:
                        wants = dict(self.want)
                    if wants and not self._stop.is_set():
                        self._apply(wants)
                if self.want_scene:
                    scene, self.want_scene = self.want_scene, None
                    self._req("SetCurrentProgramScene", {"sceneName": scene})
                    self.recheck.set()
                if self.recheck.is_set():
                    self.recheck.clear()
                    self._check_watch(immediate=first)
                self._settle()
                if time.time() - self._cam_at > (0.5 if self.cam_name else 2.0):
                    self._cam_at = time.time()
                    self._check_cam()
                if self.ws.pending(0.2):
                    msg = json.loads(self.ws.recv())
                    if msg.get("op") == 5:
                        self._on_event(msg.get("d") or {})
                elif time.time() - beat > 5:
                    self._req("GetVersion")   # heartbeat so a closed OBS is noticed
                    beat = time.time()
            except Exception as e:
                if self.ws:
                    self.ws.close()
                self.ws = None
                if self._stop.is_set():
                    break
                self.status("error", f"OBS: {e}")
                end = time.time() + backoff
                while time.time() < end and not self._stop.is_set() and not self._restart.is_set():
                    time.sleep(0.2)
                backoff = min(backoff * 2, 30)

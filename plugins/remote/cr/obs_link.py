"""Connection to OBS through its built-in WebSocket server (Tools -> WebSocket Server Settings).
Reconnects on its own, and reports virtual cam on/off and OBS closing."""
import base64
import hashlib
import json
import re
import threading
import time
import uuid

from callbox.miniws import WebSocket

EVENTS = (1 << 0) | (1 << 2) | (1 << 6)      # general (OBS closing), scenes, outputs (virtual cam)

# what call() takes by position, by request (keywords always work: source_name="Cam")
ARGS = {
    "set_current_program_scene": ("sceneName",),
    "get_scene_item_list": ("sceneName",),
    "get_scene_item_enabled": ("sceneName", "sceneItemId"),
    "set_scene_item_enabled": ("sceneName", "sceneItemId", "sceneItemEnabled"),
    "get_scene_item_id": ("sceneName", "sourceName"),
    "get_source_filter": ("sourceName", "filterName"),
    "set_source_filter_enabled": ("sourceName", "filterName", "filterEnabled"),
    "trigger_media_input_action": ("inputName", "mediaAction"),
    "trigger_hotkey_by_name": ("hotkeyName",),
    "get_input_settings": ("inputName",),
    "set_input_settings": ("inputName", "inputSettings", "overlay"),
    "get_input_mute": ("inputName",),
    "set_input_mute": ("inputName", "inputMuted"),
    "toggle_input_mute": ("inputName",),
}


def _camel(name):
    first, *rest = name.split("_")
    return first + "".join(w.capitalize() for w in rest)


def _snake(name):
    return re.sub(r"(?<=[a-z0-9])([A-Z])", lambda m: "_" + m[1].lower(), name)


class Reply:
    """A request's answer with snake_case attributes: currentProgramSceneName -> .current_program_scene_name"""

    def __init__(self, data):
        self.__dict__.update({_snake(k): v for k, v in data.items()})


class _Client:
    """One obs-websocket connection."""

    def __init__(self, host, port, password, events=0):
        self.ws = WebSocket(host, port, "obswebsocket.json", timeout=5)
        auth = (json.loads(self.ws.recv()).get("d") or {}).get("authentication")
        ident = {"rpcVersion": 1, "eventSubscriptions": events}
        if auth:
            secret = base64.b64encode(hashlib.sha256(((password or "") + auth["salt"]).encode()).digest()).decode()
            ident["authentication"] = base64.b64encode(
                hashlib.sha256((secret + auth["challenge"]).encode()).digest()).decode()
        self.ws.send(json.dumps({"op": 1, "d": ident}))
        if json.loads(self.ws.recv()).get("op") != 2:
            raise ConnectionError("OBS refused the login")

    def request(self, kind, data=None):
        rid = str(uuid.uuid4())
        self.ws.send(json.dumps({"op": 6, "d": {"requestType": kind, "requestId": rid, "requestData": data or {}}}))
        while True:
            m = json.loads(self.ws.recv())
            d = m.get("d") or {}
            if m.get("op") == 7 and d.get("requestId") == rid:
                st = d.get("requestStatus") or {}
                if not st.get("result"):
                    raise RuntimeError(f"{kind}: {st.get('comment') or st.get('code')}")
                return d.get("responseData") or {}

    def close(self):
        self.ws.close()


class OBSLink:
    def __init__(self, cfg, log, on_change):
        self.cfg = cfg
        self.log = log
        self.on_change = on_change          # called with no args whenever state changes
        self.req = None
        self.events = None
        self.lock = threading.RLock()
        self.connected = False
        self.vcam_active = False
        self.current_scene = None
        self.previous_scene = None
        self._stop = threading.Event()

    # ------------------------------------------------------------ lifecycle
    def start(self):
        threading.Thread(target=self._supervise, daemon=True).start()

    def stop(self):
        self._stop.set()
        self._drop()

    def _supervise(self):
        warned = False
        while not self._stop.is_set():
            if not self.connected:
                try:
                    self._connect()
                    warned = False
                except Exception as e:
                    if not warned:
                        self.log(f"Waiting for OBS… ({type(e).__name__})")
                        warned = True
            self._stop.wait(3)

    def _connect(self):
        o = self.cfg["obs"]
        who = (o["host"], int(o["port"]), o["password"])
        req = _Client(*who)
        try:
            ev = _Client(*who, events=EVENTS)
        except Exception:
            req.close()
            raise
        with self.lock:
            self.req, self.events = req, ev
            self.connected = True
            try:
                self.vcam_active = bool(req.request("GetVirtualCamStatus").get("outputActive"))
            except Exception:
                self.vcam_active = False
            try:
                self.current_scene = req.request("GetCurrentProgramScene").get("currentProgramSceneName")
            except Exception:
                pass
        threading.Thread(target=self._listen, args=(ev,), daemon=True, name="remote-obs-events").start()
        self.log("Connected to OBS.")
        self.on_change()

    def _listen(self, ev):
        """Reads OBS's events until that connection ends."""
        try:
            while self.events is ev:
                if not ev.ws.pending(1):
                    continue
                m = json.loads(ev.ws.recv())
                if m.get("op") == 5:
                    self._on_event(m["d"].get("eventType"), m["d"].get("eventData") or {})
        except Exception:
            pass
        if self.events is ev:
            self.log("OBS disconnected.")
            self._drop()

    def _drop(self):
        with self.lock:
            old = (self.events, self.req)
            self.req = self.events = None
            was = self.connected or self.vcam_active
            self.connected = False
            self.vcam_active = False
        for c in old:
            if c:
                c.close()
        if was:
            self.on_change()

    # ------------------------------------------------------------ OBS events
    def _on_event(self, kind, d):
        if kind == "VirtualcamStateChanged":
            if d.get("outputState") in ("OBS_WEBSOCKET_OUTPUT_STARTING", "OBS_WEBSOCKET_OUTPUT_STOPPING"):
                return
            self.vcam_active = bool(d.get("outputActive"))
            self.log(f"Virtual camera {'started' if self.vcam_active else 'stopped'}.")
            self.on_change()
        elif kind == "CurrentProgramSceneChanged":
            if d.get("sceneName") != self.current_scene:
                self.previous_scene = self.current_scene
                self.current_scene = d.get("sceneName")
        elif kind == "ExitStarted":
            self.log("OBS is closing.")
            self._drop()

    # ------------------------------------------------------------ requests
    def call(self, method, *args, **kwargs):
        """A request by its snake_case name: call("set_current_program_scene", "Main"). Requests that
        aren't in ARGS take keywords: call("set_studio_mode_enabled", studio_mode_enabled=True)."""
        names = ARGS.get(method, ())
        if len(args) > len(names):
            raise TypeError(f"{method}: name its values (like scene_name=...), or use raw()")
        data = dict(zip(names, args), **{_camel(k): v for k, v in kwargs.items()})
        return Reply(self.raw("".join(w.capitalize() for w in method.split("_")), data))

    def raw(self, request_type, data=None):
        """Send any obs-websocket request by its official name. Returns a dict."""
        with self.lock:
            if not self.req:
                raise RuntimeError("OBS isn't connected")
            try:
                return self.req.request(request_type, data)
            except (OSError, ValueError):
                self.req.close()             # out of step now: the event link notices and reconnects
                dead = True
        if dead:
            self._drop()
            raise RuntimeError("OBS stopped answering")

    # ------------------------------------------------------------ helpers
    def scene_names(self):
        return [s["sceneName"] for s in self.call("get_scene_list").scenes]

    def items_for_source(self, source_name, scene=None):
        """[(scene, item_id)] for every placement of a source (all scenes unless one is given)."""
        found = []
        for sc in ([scene] if scene else self.scene_names()):
            try:
                for it in self.call("get_scene_item_list", sc).scene_items:
                    if it["sourceName"] == source_name:
                        found.append((sc, it["sceneItemId"]))
            except Exception:
                pass
        return found

    def set_source_visible(self, source_name, state, scene=None):
        """state: True / False / 'toggle'. Returns how many placements changed."""
        items = self.items_for_source(source_name, scene)
        for sc, iid in items:
            if state == "toggle":
                cur = self.call("get_scene_item_enabled", sc, iid).scene_item_enabled
                val = not cur
            else:
                val = bool(state)
            self.call("set_scene_item_enabled", sc, iid, val)
        return len(items)

    def source_exists(self, name):
        try:
            self.raw("GetInputSettings", {"inputName": name})
            return True
        except Exception:
            return name in self.scene_names()

    def filter_exists(self, source, filt):
        try:
            self.raw("GetSourceFilter", {"sourceName": source, "filterName": filt})
            return True
        except Exception:
            return False

"""One-time OBS helper for the setup window: tries the password, lists scenes, and adds Callbox's sources
to a scene. It opens its own short connection, so it works before the normal OBS link is set up.

What can be added is a list of dicts:
  {"name": source name, "url": page or "image": file, "place": full | bottom | top | corner,
   "height": px at 1080p (bottom/top), "hidden": start switched off, "on": ticked by default, "why": one line}
"""
import base64
import configparser
import hashlib
import json
import os
import uuid

from .miniws import WebSocket


class OBSError(Exception):
    """The message is shown to the person."""


def saved_settings(folder=None):
    """The WebSocket port and password OBS has saved on this PC: {"port", "password"}. Only called when
    someone presses the Auto button for it. Reads one file, changes nothing."""
    folder = folder or os.path.join(os.environ.get("APPDATA") or "", "obs-studio")
    by_hand = " Fill it in by hand instead."
    try:
        with open(os.path.join(folder, "plugin_config", "obs-websocket", "config.json"), encoding="utf-8-sig") as f:
            d = json.load(f)
        on, port = d.get("server_enabled"), d.get("server_port")
        pw, auth = d.get("server_password"), d.get("auth_required", True)
    except FileNotFoundError:                       # older OBS kept it in global.ini
        ini = configparser.RawConfigParser(strict=False)
        try:
            with open(os.path.join(folder, "global.ini"), encoding="utf-8-sig") as f:
                ini.read_file(f)
            sec = ini["OBSWebSocket"]
            on, auth = sec.getboolean("ServerEnabled", False), sec.getboolean("AuthRequired", True)
            port, pw = sec.get("ServerPort"), sec.get("ServerPassword")
        except (OSError, ValueError, KeyError, configparser.Error):
            raise OBSError("Couldn't find OBS's saved WebSocket settings." + by_hand)
    except (OSError, ValueError, AttributeError):
        raise OBSError("Couldn't read OBS's saved WebSocket settings." + by_hand)
    if not on:
        raise OBSError("OBS's WebSocket server is off. In OBS open Tools → WebSocket Server Settings, tick Enable "
                       "WebSocket server, press OK, then press Auto again.")
    try:
        port = int(port or 4455)
    except (TypeError, ValueError):
        port = 4455
    return {"port": port, "password": str(pw or "") if auth else ""}


class OBS:
    def __init__(self, host, port, password):
        try:
            self.ws = WebSocket(host or "127.0.0.1", int(port or 4455), "obswebsocket.json", timeout=5)
        except (OSError, ValueError):
            raise OBSError("Couldn't find OBS. Is it open, and is the WebSocket server switched on "
                           "(Tools → WebSocket Server Settings)?")
        try:
            auth = (json.loads(self.ws.recv()).get("d") or {}).get("authentication")
            ident = {"rpcVersion": 1, "eventSubscriptions": 0}
            if auth:
                secret = base64.b64encode(hashlib.sha256(((password or "") + auth["salt"]).encode()).digest()).decode()
                ident["authentication"] = base64.b64encode(
                    hashlib.sha256((secret + auth["challenge"]).encode()).digest()).decode()
            self.ws.send(json.dumps({"op": 1, "d": ident}))
            ok = json.loads(self.ws.recv()).get("op") == 2
        except Exception:
            ok = False
        if not ok:
            self.close()
            raise OBSError("OBS didn't take that password. Copy it again from Tools → WebSocket Server Settings → "
                           "Show Connect Info.")

    def __enter__(self):
        return self

    def __exit__(self, *_a):
        self.close()

    def close(self):
        try:
            self.ws.close()
        except Exception:
            pass

    def req(self, kind, **data):
        rid = str(uuid.uuid4())
        try:
            self.ws.send(json.dumps({"op": 6, "d": {"requestType": kind, "requestId": rid, "requestData": data}}))
            while True:
                m = json.loads(self.ws.recv())
                d = m.get("d") or {}
                if m.get("op") == 7 and d.get("requestId") == rid:
                    break
        except OSError as e:
            raise OBSError(f"OBS stopped answering ({e}).")
        st = d.get("requestStatus") or {}
        if not st.get("result"):
            raise OBSError(f"{kind}: {st.get('comment') or st.get('code')}")
        return d.get("responseData") or {}

    def scenes(self):
        """(scene names in OBS's order, the one that's live)."""
        d = self.req("GetSceneList")
        names = [s["sceneName"] for s in d.get("scenes", [])]
        return names[::-1], d.get("currentProgramSceneName")

    def add(self, scene, src):
        """Adds one source to a scene. Returns 'added', or 'there' if the scene already has it."""
        have = {i["sourceName"] for i in self.req("GetSceneItemList", sceneName=scene)["sceneItems"]}
        if src["name"] in have:
            return "there"
        v = self.req("GetVideoSettings")
        w, h = int(v.get("baseWidth") or 1920), int(v.get("baseHeight") or 1080)
        k = h / 1080
        sh = h if src["place"] == "full" else round(src.get("height", 260) * k)
        if src["name"] in {i["inputName"] for i in self.req("GetInputList")["inputs"]}:
            item = self.req("CreateSceneItem", sceneName=scene, sourceName=src["name"])["sceneItemId"]
        elif src.get("image"):
            item = self.req("CreateInput", sceneName=scene, inputName=src["name"], inputKind="image_source",
                            inputSettings={"file": src["image"]})["sceneItemId"]
        else:
            item = self.req("CreateInput", sceneName=scene, inputName=src["name"], inputKind="browser_source",
                            inputSettings={"url": src["url"], "width": w, "height": sh, "shutdown": False,
                                           "restart_when_active": False})["sceneItemId"]
        t = {"alignment": 5, "positionX": 0, "positionY": h - sh if src["place"] == "bottom" else 0}
        if src["place"] == "corner":          # bottom right, sized to fit a box
            box, gap = round(300 * k), round(24 * k)
            t = {"alignment": 5, "positionX": w - box - gap, "positionY": h - round(box * 1.17) - gap,
                 "boundsType": "OBS_BOUNDS_SCALE_INNER", "boundsAlignment": 0, "boundsWidth": box,
                 "boundsHeight": round(box * 1.17)}
        self.req("SetSceneItemTransform", sceneName=scene, sceneItemId=item, sceneItemTransform=t)
        if src.get("hidden"):
            self.req("SetSceneItemEnabled", sceneName=scene, sceneItemId=item, sceneItemEnabled=False)
        return "added"

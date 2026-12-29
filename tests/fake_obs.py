"""A small stand-in for OBS's WebSocket server, for the tests."""
import base64
import hashlib
import json
import socketserver
import struct
import threading


class FakeOBS:
    def __init__(self, password="pw"):
        self.password = password
        self.scenes = {"Main": [], "BRB": []}      # scene -> items
        self.inputs, self.filters, self.live = {}, {}, "Main"
        self.kinds = ["color_filter"]
        self.n, self.log, self.listeners = 0, [], []
        fake = self

        class H(socketserver.BaseRequestHandler):
            def handle(self):
                raw = b""
                while b"\r\n\r\n" not in raw:
                    raw += self.request.recv(4096)
                key = [l.split(b": ")[1] for l in raw.split(b"\r\n") if l.lower().startswith(b"sec-websocket-key")][0]
                acc = base64.b64encode(hashlib.sha1(key + b"258EAFA5-E914-47DA-95CA-C5AB0DC85B11").digest()).decode()
                self.request.sendall(("HTTP/1.1 101 Switching Protocols\r\nUpgrade: websocket\r\nConnection: Upgrade\r\n"
                                      f"Sec-WebSocket-Accept: {acc}\r\n\r\n").encode())
                self.tx({"op": 0, "d": {"rpcVersion": 1, "authentication": {"salt": "s", "challenge": "c"}}})
                ident = self.rx()
                sec = base64.b64encode(hashlib.sha256((fake.password + "s").encode()).digest()).decode()
                want = base64.b64encode(hashlib.sha256((sec + "c").encode()).digest()).decode()
                if ident["d"].get("authentication") != want:
                    return
                self.tx({"op": 2, "d": {}})
                if ident["d"].get("eventSubscriptions"):
                    fake.listeners.append(self)
                while True:
                    m = self.rx()
                    if m is None:
                        return
                    d = m["d"]
                    try:
                        res, st = fake.do(d["requestType"], d.get("requestData") or {}), {"result": True, "code": 100}
                    except KeyError as e:
                        res, st = {}, {"result": False, "code": 600, "comment": f"no {e}"}
                    self.tx({"op": 7, "d": {"requestId": d["requestId"], "requestStatus": st, "responseData": res}})

            def tx(self, obj):
                b = json.dumps(obj).encode()
                h = bytes([0x81, len(b)]) if len(b) < 126 else bytes([0x81, 126]) + struct.pack(">H", len(b))
                self.request.sendall(h + b)

            def rx(self):
                def ex(n):
                    out = b""
                    while len(out) < n:
                        c = self.request.recv(n - len(out))
                        if not c:
                            raise ConnectionError
                        out += c
                    return out
                try:
                    a, b = ex(2)
                    n = b & 127
                    if n == 126:
                        n = struct.unpack(">H", ex(2))[0]
                    mask = ex(4)
                    data = bytes(x ^ mask[i % 4] for i, x in enumerate(ex(n)))
                except OSError:
                    return None
                return None if a & 15 == 8 else json.loads(data)

        class S(socketserver.ThreadingTCPServer):
            daemon_threads, allow_reuse_address = True, True
        self.srv = S(("127.0.0.1", 0), H)
        self.port = self.srv.server_address[1]
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()

    def event(self, kind, data):
        for h in self.listeners:
            h.tx({"op": 5, "d": {"eventType": kind, "eventData": data}})

    def item(self, scene, name):
        self.n += 1
        self.scenes[scene].append({"sceneItemId": self.n, "sourceName": name, "sceneItemEnabled": True, "isGroup": False,
                                   "sceneItemTransform": {"positionX": 5.0, "positionY": 6.0, "width": 10.0, "height": 10.0,
                                                          "sourceWidth": 10.0, "sourceHeight": 10.0,
                                                          "boundsType": "OBS_BOUNDS_NONE", "boundsWidth": 0.0,
                                                          "boundsHeight": 0.0}})
        return {"sceneItemId": self.n}

    def _find(self, d):
        return next(i for i in self.scenes[d["sceneName"]] if i["sceneItemId"] == d["sceneItemId"])

    def do(self, k, d):
        self.log.append((k, d))
        if k == "GetSceneList":
            return {"currentProgramSceneName": self.live, "scenes": [{"sceneName": s} for s in reversed(self.scenes)]}
        if k == "GetSceneItemList":
            return {"sceneItems": self.scenes[d["sceneName"]]}
        if k == "GetVideoSettings":
            return {"baseWidth": 2560, "baseHeight": 1440}
        if k == "GetInputList":
            return {"inputs": [{"inputName": n} for n in self.inputs]}
        if k == "CreateInput":
            self.inputs[d["inputName"]] = d
            return self.item(d["sceneName"], d["inputName"])
        if k == "CreateSceneItem":
            return self.item(d["sceneName"], d["sourceName"])
        if k == "SetSceneItemTransform":
            t = d["sceneItemTransform"]
            assert not {"width", "height"} & set(t) and t.get("boundsWidth", 1) >= 1
            self._find(d)["sceneItemTransform"].update(t)
            return {}
        if k == "GetSceneItemEnabled":
            return {"sceneItemEnabled": self._find(d)["sceneItemEnabled"]}
        if k == "SetSceneItemEnabled":
            self._find(d)["sceneItemEnabled"] = d["sceneItemEnabled"]
            return {}
        if k == "GetCurrentProgramScene":
            return {"currentProgramSceneName": self.live}
        if k == "SetCurrentProgramScene":
            self.scenes[d["sceneName"]]
            self.live = d["sceneName"]
            return {}
        if k == "GetVirtualCamStatus":
            return {"outputActive": True}
        if k == "GetSourceFilterKindList":
            return {"sourceFilterKinds": self.kinds}
        if k == "GetSourceFilterList":
            return {"filters": self.filters.get(d["sourceName"], [])}
        if k == "CreateSourceFilter":
            self.filters.setdefault(d["sourceName"], []).append(d)
            return {}
        if k == "RemoveSourceFilter":
            self.filters[d["sourceName"]] = [f for f in self.filters[d["sourceName"]] if f["filterName"] != d["filterName"]]
            return {}
        raise KeyError(k)

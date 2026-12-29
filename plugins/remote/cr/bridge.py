"""How the Remote plugin reaches Callbox's core (same process, so just its local port and key).
Nothing here goes through the tunnel. The old Cam Remote found Call Strip through bridge.json files;
here core registers itself in callbox.bridge instead."""
import http.client
import json
import secrets
import threading
import time

KEY = secrets.token_urlsafe(24)     # core uses this to reach our overlay server


def _core_info():
    try:
        from callbox import bridge
        return bridge.core()
    except ImportError:
        return None


def write_mine(port):
    """Tell core where the overlay server is."""
    try:
        from callbox import bridge
        bridge.set_remote_overlay(port, KEY)
    except ImportError:
        pass


def remove_mine():
    pass


class CallStrip:
    """Talks to core's local API. Returns (status, data); status 0 = core's server isn't up."""

    def __init__(self, folder=None):
        self.local = threading.local()

    def _info(self):
        return _core_info()

    def _conn(self, info):
        c = getattr(self.local, "conn", None)
        if c is None or getattr(self.local, "port", None) != info["port"]:
            c = http.client.HTTPConnection("127.0.0.1", int(info["port"]), timeout=5)
            self.local.conn, self.local.port = c, info["port"]
        return c

    def listen(self, on_state, stop):
        """Follow core's live feed (/events) forever; on_state(dict) for each update.
        Reconnects if the server restarts. stop() -> True ends it."""
        while not stop():
            info = self._info()
            if not info:
                time.sleep(1)
                continue
            try:
                c = http.client.HTTPConnection("127.0.0.1", int(info["port"]), timeout=30)
                c.request("GET", "/events")
                r = c.getresponse()
                while not stop():
                    line = r.fp.readline()
                    if not line:
                        break
                    if line.startswith(b"data:"):
                        try:
                            on_state(json.loads(line[5:]))
                        except ValueError:
                            pass
                c.close()
            except (OSError, http.client.HTTPException):
                pass
            time.sleep(2)

    def request(self, method, path, body=None, raw=False):
        info = self._info()
        if not info:
            return 0, None
        headers = {"X-CallStrip-Key": info["key"]}
        data = None
        if body is not None:
            data = json.dumps(body).encode()
            headers["Content-Type"] = "application/json"
        for attempt in (1, 2):              # a kept-alive connection may have gone stale
            try:
                c = self._conn(info)
                c.request(method, path, body=data, headers=headers)
                r = c.getresponse()
                payload = r.read()
                if raw:
                    return r.status, (payload, r.getheader("Content-Type") or "application/octet-stream")
                return r.status, (json.loads(payload or b"{}") if payload else {})
            except (OSError, http.client.HTTPException, ValueError):
                self.local.conn = None
                if attempt == 2:
                    return 0, None
        return 0, None

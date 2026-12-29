"""Updates, plugin zips, the setup window's OBS part, and what the phone link lets people do."""
import hashlib
import http.client
import http.server
import io
import json
import os
import shutil
import sys
import tempfile
import threading
import time
import unittest
import zipfile
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path[:0] = [os.path.dirname(HERE), HERE]
TMP = tempfile.mkdtemp()
os.environ.setdefault("CALLBOX_DATA", os.path.join(TMP, "data"))

from callbox import boot, obs_setup, pictures, updater  # noqa: E402
from fake_obs import FakeOBS  # noqa: E402


def wait(fn, secs=6):
    end = time.time() + secs
    while time.time() < end:
        if fn():
            return True
        time.sleep(0.05)
    return False


def zipped(files):
    b = io.BytesIO()
    with zipfile.ZipFile(b, "w") as z:
        for n, t in files.items():
            z.writestr(n, t)
    return b.getvalue()


class Updates(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp(dir=TMP)
        self.app, data = os.path.join(self.d, "app"), os.path.join(self.d, "data")
        self.put({"callbox/a.py": "old a", "callbox/gone.py": "x", "web/w.js": "old", "VERSION": "1.0.0",
                  "Callbox.pyw": "old", "install.json": "{}", "plugins/__init__.py": "",
                  "plugins/remote/__init__.py": "old r", "plugins/remote/bin/cloudflared.exe": "exe"})
        for m, k, v in ((updater, "APP_DIR", self.app), (updater, "DATA_DIR", data),
                        (updater, "WORK", os.path.join(data, "updates")), (boot, "APP_DIR", self.app),
                        (boot, "PENDING", os.path.join(data, "updates", "pending.json")),
                        (updater, "version", lambda: "1.0.0"), (updater, "runtime_version", lambda: self.rt)):
            p = mock.patch.object(m, k, v)
            p.start()
            self.addCleanup(p.stop)
        self.rt = 1

    def put(self, files):
        for n, t in files.items():
            p = os.path.join(self.app, *n.split("/"))
            os.makedirs(os.path.dirname(p), exist_ok=True)
            with open(p, "w") as f:
                f.write(t)

    def read(self, n):
        try:
            with open(os.path.join(self.app, *n.split("/"))) as f:
                return f.read()
        except OSError:
            return None

    def save(self, name, files):
        p = os.path.join(self.d, name)
        with open(p, "wb") as f:
            f.write(zipped(files))
        return p

    def serve(self, core=None, plugins=None, break_sha=False, runtime=1):
        os.makedirs(os.path.join(self.d, "www"), exist_ok=True)
        man = {"format": 1, "tag": "v9", "plugins": {}}

        def entry(name, files, **more):
            raw = zipped(files)
            with open(os.path.join(self.d, "www", name), "wb") as f:
                f.write(raw)
            return dict({"file": name, "size": len(raw), "changes": [["2.0.0", "2026-01-01", ["new thing"]]],
                         "sha256": "0" * 64 if break_sha else hashlib.sha256(raw).hexdigest()}, **more)
        man["core"] = entry("core.zip", core or {"VERSION": "2.0.0", "callbox/a.py": "new a"}, version="2.0.0", runtime=runtime)
        for pid, (files, more) in (plugins or {}).items():
            man["plugins"][pid] = entry(pid + ".zip", files, **more)
        with open(os.path.join(self.d, "www", "callbox.json"), "w") as f:
            json.dump(man, f)
        www = os.path.join(self.d, "www")

        class H(http.server.SimpleHTTPRequestHandler):
            def __init__(self, *a):
                super().__init__(*a, directory=www)

            def log_message(self, *a):
                pass
        s = http.server.ThreadingHTTPServer(("127.0.0.1", 0), H)
        threading.Thread(target=s.serve_forever, daemon=True).start()
        self.addCleanup(s.server_close)
        self.addCleanup(s.shutdown)
        p = mock.patch.dict(os.environ, CALLBOX_UPDATE_URL=f"http://127.0.0.1:{s.server_address[1]}/callbox.json")
        p.start()
        self.addCleanup(p.stop)

    def test_versions(self):
        self.assertTrue(updater.newer("1.10.0", "1.9.9"))
        self.assertFalse(updater.newer("1.3", "1.3.0"))
        self.assertFalse(updater.newer("1.2.9", "1.3.0"))

    def test_update_then_rollback(self):
        self.serve()
        man = updater.fetch()
        plan = updater.plan(man, {})
        self.assertEqual([i["id"] for i in plan["updates"]], ["core"])
        seen = []
        updater.apply(updater.download(man, plan["updates"], lambda *a: seen.append(a)))
        self.assertEqual(self.read("callbox/a.py"), "new a")
        self.assertIsNone(self.read("callbox/gone.py"))
        self.assertEqual(self.read("install.json"), "{}")
        self.assertEqual(self.read("plugins/remote/__init__.py"), "old r")
        self.assertEqual(seen[-1][0], seen[-1][1])
        self.assertTrue(boot.rollback())
        self.assertEqual((self.read("callbox/a.py"), self.read("callbox/gone.py"), self.read("VERSION")), ("old a", "x", "1.0.0"))
        self.assertFalse(boot.rollback())

    def test_plugin_update_keeps_download(self):
        updater.apply([("remote", self.save("r.zip", {"plugin.json": "{}", "plugins/remote/__init__.py": "new r"}))])
        self.assertEqual(self.read("plugins/remote/__init__.py"), "new r")
        self.assertEqual(self.read("plugins/remote/bin/cloudflared.exe"), "exe")

    def test_adding_a_new_plugin(self):
        updater.apply([("fun", self.save("f.zip", {"plugin.json": "{}", "plugins/fun/__init__.py": "f"}))])
        self.assertEqual(self.read("plugins/fun/__init__.py"), "f")
        boot.rollback()
        self.assertIsNone(self.read("plugins/fun/__init__.py"))

    def test_wrong_hash_is_refused(self):
        self.serve(break_sha=True)
        man = updater.fetch()
        with self.assertRaises(updater.UpdateError):
            updater.download(man, updater.plan(man, {})["updates"])

    def test_nasty_zips(self):
        for bad in ("../evil.py", "callbox/../../evil.py", "/etc/x", "C:/x", "callbox\\..\\x", "plugins/remote/x.py",
                    "install.json", "runtime/python.exe", "callbox/./x"):
            with self.assertRaises(updater.UpdateError, msg=bad):
                updater.apply([("core", self.save("b.zip", {"callbox/a.py": "bad", bad: "x"}))])
            self.assertEqual(self.read("callbox/a.py"), "old a")
        with self.assertRaises(updater.UpdateError):
            updater.apply([("fun", self.save("b.zip", {"plugins/venues/__init__.py": "x"}))])

    def test_failure_halfway_puts_all_back(self):
        real, n = os.replace, []

        def flaky(a, b):
            if str(a).endswith(".new"):
                n.append(1)
                if len(n) == 2:
                    raise PermissionError("in use")
            return real(a, b)
        with mock.patch.object(updater.os, "replace", flaky), self.assertRaises(updater.UpdateError):
            updater.apply([("core", self.save("c.zip", {"callbox/a.py": "new", "callbox/b.py": "new", "VERSION": "2"}))])
        self.assertEqual((self.read("callbox/a.py"), self.read("callbox/b.py"), self.read("VERSION")), ("old a", None, "1.0.0"))

    def test_plan_blocks(self):
        fun = ({"plugins/fun/__init__.py": "f"}, {"version": "2.0.0", "needs_core": "2.0.0", "requires": ["venues"]})
        ven = ({"plugins/venues/__init__.py": "v"}, {"version": "1.0.0", "needs_core": "1.0.0"})
        self.serve(plugins={"fun": fun, "venues": ven}, runtime=2)
        man = updater.fetch()
        p = updater.plan(man, {"fun": "1.0.0"})
        by = {i["id"]: i for i in p["updates"]}
        self.assertIn("installer", by["core"]["blocked"])
        self.assertIn("2.0.0", by["fun"]["blocked"])
        self.assertEqual([i["id"] for i in p["more"]], ["venues"])
        self.assertEqual(sorted(updater.with_needs(["fun"], man, {})), ["fun", "venues"])
        self.assertEqual(updater.with_needs(["fun"], man, {"venues": "1"}), ["fun"])

    def test_plugin_file(self):
        good = {"plugin.json": json.dumps({"id": "fun", "name": "Fun", "version": "1"}), "plugins/fun/__init__.py": ""}
        self.assertEqual(updater.read_plugin_zip(self.save("g.zip", good))["id"], "fun")
        for bad in ({"x": ""}, dict(good, **{"callbox/a.py": "x"}), dict(good, **{"plugin.json": '{"id": "../x"}'}),
                    dict(good, **{"plugin.json": '{"id": "fun", "needs_core": "9"}'})):
            with self.assertRaises(updater.UpdateError):
                updater.read_plugin_zip(self.save("g.zip", bad))


class OBSSetup(unittest.TestCase):
    def setUp(self):
        self.obs = FakeOBS()

    def test_password(self):
        with self.assertRaises(obs_setup.OBSError):
            obs_setup.OBS("127.0.0.1", self.obs.port, "nope")
        with self.assertRaises(obs_setup.OBSError):
            obs_setup.OBS("127.0.0.1", 1, "pw")

    def test_saved_password(self):
        with tempfile.TemporaryDirectory() as d:
            with self.assertRaises(obs_setup.OBSError):
                obs_setup.saved_settings(d)
            ini = os.path.join(d, "global.ini")
            with open(ini, "w", encoding="utf-8-sig") as f:
                f.write("[General]\nA=1\n[OBSWebSocket]\nServerEnabled=true\nServerPort=4460\nServerPassword=a%b\n")
            self.assertEqual(obs_setup.saved_settings(d), {"port": 4460, "password": "a%b"})
            sub = os.path.join(d, "plugin_config", "obs-websocket")
            os.makedirs(sub)
            new = {"server_enabled": True, "server_port": self.obs.port, "server_password": "pw", "auth_required": True}

            def put(text):
                with open(os.path.join(sub, "config.json"), "w", encoding="utf-8") as f:
                    f.write(text)
            put(json.dumps(new))
            got = obs_setup.saved_settings(d)            # the newer file wins
            with obs_setup.OBS("127.0.0.1", got["port"], got["password"]) as o:
                self.assertEqual(o.scenes()[1], "Main")
            for bad in (json.dumps(dict(new, server_enabled=False)), "{oops", "[]"):
                put(bad)
                with self.assertRaises(obs_setup.OBSError):
                    obs_setup.saved_settings(d)

    def test_adding(self):
        strip = {"name": "Call Strip", "url": "http://x/", "place": "bottom", "height": 270}
        qr = {"name": "Remote QR", "image": "q.png", "place": "corner", "hidden": True}
        with obs_setup.OBS("127.0.0.1", self.obs.port, "pw") as o:
            self.assertEqual(o.scenes(), (["Main", "BRB"], "Main"))
            self.assertEqual([o.add("Main", strip), o.add("Main", strip), o.add("BRB", strip), o.add("Main", qr)],
                             ["added", "there", "added", "added"])
        a, q = self.obs.scenes["Main"]
        self.assertEqual(self.obs.inputs["Call Strip"]["inputSettings"]["height"], 360)       # 270 at 1080p, on 1440p
        self.assertEqual(a["sceneItemTransform"]["positionY"], 1080)
        self.assertFalse(q["sceneItemEnabled"])

    def test_remote_link(self):
        from plugins.remote.cr.obs_link import OBSLink
        logs = []
        o = OBSLink({"obs": {"host": "127.0.0.1", "port": self.obs.port, "password": "pw"}}, logs.append, lambda: None)
        o.start()
        self.addCleanup(o.stop)
        self.assertTrue(wait(lambda: o.connected))
        self.assertTrue(o.vcam_active)
        self.assertEqual(o.current_scene, "Main")
        self.obs.item("Main", "Remote QR")
        self.assertEqual(o.set_source_visible("Remote QR", False), 1)
        self.assertEqual(o.set_source_visible("Remote QR", "toggle"), 1)
        self.assertTrue(self.obs.scenes["Main"][0]["sceneItemEnabled"])
        o.call("set_current_program_scene", "BRB")
        self.assertEqual(self.obs.live, "BRB")
        with self.assertRaises(RuntimeError):
            o.call("set_current_program_scene", "Nope")
        self.assertTrue(wait(lambda: self.obs.listeners))
        self.obs.event("CurrentProgramSceneChanged", {"sceneName": "BRB"})
        self.assertTrue(wait(lambda: (o.previous_scene, o.current_scene) == ("Main", "BRB")))
        self.obs.event("VirtualcamStateChanged", {"outputActive": False, "outputState": "OBS_WEBSOCKET_OUTPUT_STOPPED"})
        self.assertTrue(wait(lambda: not o.vcam_active))
        self.obs.event("ExitStarted", {})
        self.assertTrue(wait(lambda: not o.connected))
        self.assertTrue(wait(lambda: o.connected), "comes back by itself")

    def test_layout(self):
        from plugins.layout import ui_layout as L
        self.obs.item("Main", "Cam")
        self.obs.item("Main", "Game")
        with obs_setup.OBS("127.0.0.1", self.obs.port, "pw") as o:
            self.assertFalse(L.loaded(o))
            self.obs.kinds += [L.REGION, L.ELEMENT]
            self.assertTrue(L.loaded(o))
            was = L.put_on(o, "Main", {"Cam": L.ROLES["Right side"]})
            self.assertEqual(L.look(o, "Main"), (True, [("Game", False), ("Cam", True)]))
            self.obs.scenes["Main"][0]["sceneItemTransform"].update(positionX=999.0, boundsWidth=50.0)
            L.take_off(o, "Main", was)
            self.assertFalse(L.look(o, "Main")[0])
        self.assertEqual(self.obs.scenes["Main"][0]["sceneItemTransform"]["positionX"], 5.0)


class PhoneLink(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        import copy
        from plugins.remote.cr import config, server
        from plugins.remote.cr.auth import Auth
        cls.mod = server
        cfg = copy.deepcopy(config.DEFAULTS)
        cfg["server"]["port"] = 18765
        cfg["auth"].update(client_id="1", client_secret="2")
        cls.auth = Auth(cfg, lambda *_a: None, lambda: None)
        cls.auth.banned = lambda uid: uid == "666"

        class Acts:
            effects = {}
        cls.s = server.RemoteServer(cfg, Acts(), lambda *_a: None, lambda *_a: None, auth=cls.auth)
        cls.calls = []

        def core(method, path, body=None, raw=False):
            cls.calls.append((method, path, body))
            return 200, (b"img", "image/png") if raw else {"ok": True}
        cls.s.callstrip.request = core
        cls.s.start()
        cls.s.accepting = True
        for uid in ("5", "6", "666"):
            cls.auth.sessions["t" + uid] = {"id": uid, "name": "n", "avatar": None}

    @classmethod
    def tearDownClass(cls):
        cls.s.stop()

    def setUp(self):
        self.calls.clear()
        self.s.posts.clear()
        self.s.uploads.clear()

    def ask(self, method, path, body=None, who="5", headers=None, link=True):
        c = http.client.HTTPConnection("127.0.0.1", 18765, timeout=5)
        h = dict(headers or {})
        if who:
            h["Cookie"] = "s=t" + who
        c.request(method, (self.s.base_path if link else "") + path, body=body, headers=h)
        r = c.getresponse()
        data = r.read()
        c.close()
        return r.status, data

    def test_needs_sign_in_and_link(self):
        self.assertEqual(self.ask("GET", "api/puppet", who=None)[0], 401)
        self.assertEqual(self.ask("POST", "api/seat", b"{}", who=None)[0], 401)
        self.assertEqual(self.ask("POST", "api/seat", b"{}", who="666")[0], 401)
        self.assertEqual(self.ask("GET", "/r/wrong/", link=False)[0], 404)
        self.assertEqual(self.calls, [])

    def test_files(self):
        for good in ("cs/media/pic%2Fa.png?v=1", "cs/media/pic/a.png", "cs/media/stick?v=2", "cs/assets/stick.png"):
            self.assertEqual(self.ask("GET", good)[0], 200, good)
        self.calls.clear()
        for bad in ("cs/", "cs/events", "cs/api/remote/me", "cs/index.html", "cs/assets/stick.png/../../index.html",
                    "cs/media/pic/%2e%2e/%2e%2e/index.html", "cs/media/pic/%252e%252e/x", "cs/media/stickers",
                    "cs/media/pic/..%5cx"):
            self.assertEqual(self.ask("GET", bad)[0], 404, bad)
        self.assertEqual(self.calls, [])

    def test_cant_act_as_someone_else(self):
        self.ask("POST", "api/fx", json.dumps({"uid": "999", "fx": {}}).encode())
        self.assertEqual(self.calls[-1][2]["uid"], "5")
        self.calls.clear()
        self.assertEqual(self.ask("POST", "api/mic", b'{"levels": {"999": 1}}')[0], 404)
        self.assertEqual(self.ask("POST", "api/stick", b"{}")[0], 404)
        self.assertEqual(self.ask("POST", "xxxxfx", b"{}")[0], 404)
        self.assertEqual(self.calls, [])

    def test_limits(self):
        got = [self.ask("POST", "api/motion", b"{}")[0] for _ in range(self.mod.POST_MAX + 5)]
        self.assertEqual((got[0], got[-1]), (200, 429))
        self.assertEqual(self.ask("POST", "api/motion", b"{}", who="6")[0], 200)
        self.assertEqual(self.ask("POST", "api/picture/idle", b"x", who="6")[0], 200)
        self.assertEqual(self.ask("POST", "api/picture/idle", b"x", who="6")[0], 429)
        self.assertEqual(self.ask("POST", "api/motion", b"x" * 20001, who="6")[0], 413)
        for n in ("-1", "abc"):
            self.assertEqual(self.ask("POST", "api/motion", headers={"Content-Length": n}, who="6")[0], 413)

    def test_only_this_pc(self):
        self.assertEqual(self.s.httpd.server_address[0], "127.0.0.1")

    def test_socket_from_another_site(self):
        up = {"Upgrade": "websocket", "Connection": "Upgrade", "Sec-WebSocket-Key": "a", "Origin": "https://evil.example"}
        self.assertEqual(self.ask("GET", "ws/stick", headers=up)[0], 403)


class PageServer(unittest.TestCase):
    def test_other_names_are_refused(self):
        from callbox.server import StripServer
        s = StripServer(17781, lambda *_a: None)
        s.start()
        self.addCleanup(s.stop)
        for host, want in (("127.0.0.1:17781", 200), ("localhost:17781", 200), ("evil.example:17781", 403)):
            c = http.client.HTTPConnection("127.0.0.1", 17781, timeout=5)
            c.request("GET", "/", headers={"Host": host})
            self.assertEqual(c.getresponse().status, want)
            c.close()


class Uploads(unittest.TestCase):
    def pic(self, size, fmt="PNG", frames=1):
        from PIL import Image
        p = os.path.join(tempfile.mkdtemp(dir=TMP), "p")
        ims = [Image.new("RGB", size, (i * 9 % 255, 5, 5)) for i in range(frames)]
        ims[0].save(p, fmt, **({"save_all": True, "append_images": ims[1:], "duration": 50} if frames > 1 else {}))
        return p

    def test_bad_upload_keeps_the_old_one(self):
        pictures.save_upload("77", "idle", self.pic((50, 50)))
        junk = os.path.join(TMP, "junk")
        with open(junk, "wb") as f:
            f.write(b"<svg onload=alert(1)>")
        for bad in (junk, self.pic((60, 60), "BMP"), self.pic((7000, 7000))):
            with self.assertRaises(Exception):
                pictures.save_upload("77", "idle", bad)
            self.assertIn("idle", pictures.uploads_for("77"))

    def test_good_ones(self):
        self.assertTrue(pictures.save_upload("78", "idle", self.pic((3000, 2000), "JPEG")).endswith(".png"))
        self.assertTrue(pictures.save_upload("78", "talk", self.pic((900, 900), "GIF", 8)).endswith(".webp"))


def tearDownModule():
    shutil.rmtree(TMP, ignore_errors=True)


if __name__ == "__main__":
    unittest.main()

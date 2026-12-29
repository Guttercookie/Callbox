"""Makes the public link with a free Cloudflare quick tunnel (no account needed).
Downloads cloudflared.exe into bin/ the first time."""
import os
import re
import subprocess
import sys
import threading
import time
import urllib.request

from . import config

URL = "https://github.com/cloudflare/cloudflared/releases/latest/download/cloudflared-windows-amd64.exe"
EXE = config.code_path("bin", "cloudflared.exe" if sys.platform == "win32" else "cloudflared")
LINK_RE = re.compile(r"https://[a-z0-9-]+\.trycloudflare\.com")


def installed():
    return os.path.exists(EXE)


def download(progress):
    """progress(done_bytes, total_bytes, bytes_per_sec, seconds_left)"""
    os.makedirs(os.path.dirname(EXE), exist_ok=True)
    tmp = EXE + ".part"
    with urllib.request.urlopen(URL, timeout=30) as r, open(tmp, "wb") as f:
        total = int(r.headers.get("Content-Length", 0))
        done, start = 0, time.time()
        while True:
            chunk = r.read(256 * 1024)
            if not chunk:
                break
            f.write(chunk)
            done += len(chunk)
            el = max(time.time() - start, 0.001)
            speed = done / el
            left = (total - done) / speed if total and speed else 0
            progress(done, total, speed, left)
    os.replace(tmp, EXE)


class Tunnel:
    def __init__(self, log):
        self.log = log
        self.proc = None
        self.url = None

    def start(self, port, on_url):
        self.stop()
        flags = 0x08000000 if sys.platform == "win32" else 0   # CREATE_NO_WINDOW
        self.proc = subprocess.Popen(
            [EXE, "tunnel", "--no-autoupdate", "--url", f"http://127.0.0.1:{port}"],
            stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
            creationflags=flags)
        proc = self.proc

        def reader():
            for line in proc.stdout:
                m = LINK_RE.search(line)
                if m and not self.url:
                    self.url = m.group(0)
                    on_url(self.url)
            if proc is self.proc:
                self.log("Tunnel stopped.")
        threading.Thread(target=reader, daemon=True).start()

    def stop(self):
        if self.proc:
            try:
                self.proc.terminate()
                self.proc.wait(5)
            except Exception:
                try:
                    self.proc.kill()
                except Exception:
                    pass
        self.proc = None
        self.url = None

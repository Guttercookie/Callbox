"""Plays alert sounds on this PC. Any .wav works; volume is applied to plain
16-bit .wav files (others play at full volume). A soft default chime is made
the first time if sounds/join.wav is missing."""
import array
import math
import os
import struct
import sys
import tempfile
import threading
import wave

from . import config

DEFAULT_JOIN = config.path("sounds", "join.wav")


def make_default_chime(path=DEFAULT_JOIN):
    if os.path.exists(path):
        return
    os.makedirs(os.path.dirname(path), exist_ok=True)
    rate = 44100
    notes = ((880.0, 0.0), (1318.5, 0.11))
    length = int(rate * 0.75)
    buf = [0.0] * length
    for freq, start in notes:
        s0 = int(start * rate)
        for i in range(length - s0):
            t = i / rate
            env = min(1.0, t / 0.008) * math.exp(-t * 6.5)
            buf[s0 + i] += 0.32 * env * (math.sin(2 * math.pi * freq * t) + 0.18 * math.sin(4 * math.pi * freq * t))
    data = array.array("h", (int(max(-1.0, min(1.0, v)) * 32767) for v in buf))
    with wave.open(path, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes(data.tobytes())


def _scaled(path, volume):
    """Copy of a 16-bit wav at the given volume (0-100), or None if it can't be scaled."""
    try:
        with wave.open(path, "rb") as r:
            if r.getsampwidth() != 2:
                return None
            params = r.getparams()
            frames = r.readframes(r.getnframes())
        a = array.array("h")
        a.frombytes(frames)
        if sys.byteorder == "big":
            a.byteswap()
        k = max(0.0, min(1.0, volume / 100.0))
        a = array.array("h", (int(s * k) for s in a))
        if sys.byteorder == "big":
            a.byteswap()
        out = os.path.join(tempfile.gettempdir(), f"camremote_{abs(hash((path, volume)))}.wav")
        with wave.open(out, "wb") as w:
            w.setparams(params)
            w.writeframes(a.tobytes())
        return out
    except (wave.Error, EOFError, struct.error, OSError):
        return None


def play(path, volume=100, log=None):
    if not path:
        return
    if not os.path.isabs(path):
        path = config.path(path)
    if not os.path.exists(path):
        if log:
            log(f"Sound file not found: {path}")
        return

    def run():
        target = path if volume >= 100 else (_scaled(path, volume) or path)
        if sys.platform == "win32":
            import winsound
            try:
                winsound.PlaySound(target, winsound.SND_FILENAME | winsound.SND_NODEFAULT)
            except Exception as e:
                if log:
                    log(f"Couldn't play sound: {e}")
    threading.Thread(target=run, daemon=True).start()

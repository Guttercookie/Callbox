"""Updates and plugin downloads from GitHub.

Every release on GitHub has a callbox.json that lists the newest version of Callbox and of each plugin,
with the zip each one is in and that zip's SHA-256. This module reads it, works out what's new, downloads
the zips, checks them, and swaps the files in. Nothing here touches the window (see ui_updates.py).

What an update may touch is fixed (CORE_FILES, or the plugin's own folder). A zip with anything else in it
is refused. Replaced files are backed up first, and boot.py puts them back if the new version won't start.
"""
import hashlib
import json
import os
import re
import shutil
import time
import urllib.error
import urllib.request
import zipfile

from . import boot
from .paths import APP_DIR, DATA_DIR, runtime_version, version

REPO = "Guttercookie/Callbox"
PAGE = f"https://github.com/{REPO}/releases/latest"
MANIFEST = f"https://github.com/{REPO}/releases/latest/download/callbox.json"
FORMAT = 1
CORE_DIRS = ("callbox", "web")
CORE_FILES = ("Callbox.pyw", "VERSION", "README.md", "THIRD-PARTY.txt", "plugins/__init__.py")
KEEP = ("bin",)                       # folders inside a plugin that downloads fill (cloudflared), left alone
ZIP_MAX = 60 * 1024 * 1024
UNPACKED_MAX = 200 * 1024 * 1024
BACKUPS_KEPT = 3
WORK = os.path.join(DATA_DIR, "updates")
_ID = re.compile(r"^[a-z][a-z0-9_]{1,30}$")
_FILE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,80}\.zip$")
_TAG = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,60}$")


class UpdateError(Exception):
    """The message is shown to the person."""


def vtuple(v):
    """'1.10.2' -> (1, 10, 2), so 1.10 counts as newer than 1.9."""
    return tuple(int(x) for x in re.findall(r"\d+", str(v))[:4]) or (0,)


def newer(a, b):
    a, b = vtuple(a), vtuple(b)
    n = max(len(a), len(b))
    return a + (0,) * (n - len(a)) > b + (0,) * (n - len(b))


# ---- the list on GitHub ---------------------------------------------------------------------------------
def _open(url, timeout=20):
    if not url.startswith("https://") and not os.environ.get("CALLBOX_UPDATE_URL"):
        raise UpdateError("Updates only come over a secure connection.")
    return urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": "Callbox"}), timeout=timeout)


def _entry(d, what):
    if not isinstance(d, dict) or not _FILE.match(str(d.get("file") or "")) \
            or not re.fullmatch(r"[0-9a-f]{64}", str(d.get("sha256") or "")) or not d.get("version"):
        raise UpdateError(f"The update list has a broken entry ({what}).")
    return {"version": str(d["version"]), "file": d["file"], "sha256": d["sha256"], "size": int(d.get("size") or 0),
            "changes": [(str(v), str(day), [str(x) for x in lines]) for v, day, lines in d.get("changes") or []],
            "needs_core": str(d.get("needs_core") or "0"), "runtime": int(d.get("runtime") or 0),
            "name": str(d.get("name") or what), "description": str(d.get("description") or ""),
            "requires": [r for r in d.get("requires") or [] if _ID.match(str(r))]}


def fetch():
    """The list of what's on GitHub right now."""
    url = os.environ.get("CALLBOX_UPDATE_URL") or MANIFEST
    try:
        with _open(url) as r:
            raw = json.loads(r.read(4_000_000))
    except urllib.error.HTTPError as e:
        raise UpdateError("There's no release on GitHub yet." if e.code == 404 else f"GitHub said {e.code}.")
    except (OSError, ValueError) as e:
        raise UpdateError(f"Couldn't reach GitHub ({getattr(e, 'reason', e)}).")
    if not isinstance(raw, dict) or int(raw.get("format") or 0) != FORMAT:
        raise UpdateError("This Callbox is too old to read the update list. Get the newest installer from GitHub.")
    tag = str(raw.get("tag") or "")
    if not _TAG.match(tag):
        raise UpdateError("The update list has a broken entry (tag).")
    base = url.rsplit("/", 1)[0] if os.environ.get("CALLBOX_UPDATE_URL") else \
        f"https://github.com/{REPO}/releases/download/{tag}"
    return {"tag": tag, "base": base, "core": dict(_entry(raw.get("core"), "Callbox"), name="Callbox"),
            "plugins": {pid: _entry(d, pid) for pid, d in (raw.get("plugins") or {}).items() if _ID.match(pid)}}


def plan(man, have):
    """What's new. have: {plugin id: version} of the plugins in this copy.
    Returns {"updates": [item], "more": [item]}: newer versions, and plugins that aren't here yet.
    item = the list's entry + id, have, blocked ('' or why it can't be installed from here)."""
    core_have = version()
    core = man["core"]
    core_new = newer(core["version"], core_have)
    rt = runtime_version()
    stuck = "Needs the new installer from GitHub" if core_new and rt is not None and core["runtime"] > rt else ""
    core_after = core_have if stuck or not core_new else core["version"]
    ups, more = [], []
    if core_new:
        ups.append(dict(core, id="core", have=core_have, blocked=stuck))
    for pid, d in man["plugins"].items():
        block = f"Needs Callbox {d['needs_core']}" if newer(d["needs_core"], core_after) else ""
        it = dict(d, id=pid, have=have.get(pid, ""), blocked=block)
        if pid not in have:
            more.append(it)
        elif newer(d["version"], have[pid]):
            ups.append(it)
    return {"updates": ups, "more": more}


def news(item):
    """The change notes between the version here and the new one."""
    got = [c for c in item["changes"] if not item["have"] or newer(c[0], item["have"])]
    return got or item["changes"][:1]


def with_needs(ids, man, have):
    """The plugins to download so that ids work: they and whatever they need that isn't here yet."""
    out, todo = [], list(ids)
    while todo:
        pid = todo.pop()
        if pid in out or pid in have and pid not in ids:
            continue
        if pid not in man["plugins"]:
            raise UpdateError(f"The plugin '{pid}' isn't on GitHub.")
        out.append(pid)
        todo += man["plugins"][pid]["requires"]
    return out


# ---- downloading ----------------------------------------------------------------------------------------
def download(man, items, progress=lambda done, total, speed, left: None):
    """Fetches and checks each item's zip. Returns [(id, path)]. progress(done, total, bytes/s, s left)."""
    folder = os.path.join(WORK, "download")
    shutil.rmtree(folder, ignore_errors=True)
    os.makedirs(folder, exist_ok=True)
    total = sum(i["size"] for i in items)
    done, start, out = 0, time.time(), []
    for it in items:
        path = os.path.join(folder, it["file"])
        h, got = hashlib.sha256(), 0
        try:
            with _open(f"{man['base']}/{it['file']}", 30) as r, open(path, "wb") as f:
                while True:
                    chunk = r.read(64 * 1024)
                    if not chunk:
                        break
                    got += len(chunk)
                    if got > ZIP_MAX:
                        raise UpdateError(f"{it['name']}: the download is far bigger than it should be.")
                    f.write(chunk)
                    h.update(chunk)
                    done += len(chunk)
                    speed = done / max(time.time() - start, 0.001)
                    progress(done, total, speed, max(0, total - done) / speed if speed else 0)
        except OSError as e:
            raise UpdateError(f"{it['name']}: the download stopped ({getattr(e, 'reason', e)}).")
        if h.hexdigest() != it["sha256"]:
            raise UpdateError(f"{it['name']}: the download doesn't match what was published, so it wasn't used. "
                              "Try again in a minute.")
        out.append((it["id"], path))
    return out


# ---- looking inside a zip -------------------------------------------------------------------------------
def _allowed(rel, pid):
    if pid == "core":
        return rel in CORE_FILES or rel.split("/")[0] in CORE_DIRS and "/" in rel
    return rel.startswith(f"plugins/{pid}/") and rel.split("/")[2] not in KEEP


def _names(z, pid):
    """The files in a zip that an update of pid may write. Anything unexpected = refused."""
    out, size = [], 0
    for info in z.infolist():
        rel = info.filename
        if rel.endswith("/"):
            continue
        parts = rel.split("/")
        bad = "\\" in rel or ":" in rel or rel.startswith("/") or any(p in ("", ".", "..") for p in parts)
        link = (info.external_attr >> 16) & 0o170000 == 0o120000
        size += info.file_size
        if rel == "plugin.json" and pid != "core":
            continue
        if bad or link or not _allowed(rel, pid):
            raise UpdateError(f"That zip has a file that doesn't belong in it ({rel[:80]}), so it wasn't used.")
        if size > UNPACKED_MAX:
            raise UpdateError("That zip unpacks to far more than it should, so it wasn't used.")
        out.append(rel)
    if not out:
        raise UpdateError("That zip is empty.")
    return out


def read_plugin_zip(path):
    """Checks a plugin zip someone downloaded by hand. Returns its plugin.json."""
    try:
        with zipfile.ZipFile(path) as z:
            info = json.loads(z.read("plugin.json"))
            pid = str(info.get("id") or "")
            if not _ID.match(pid):
                raise UpdateError("That plugin's plugin.json has no proper id.")
            if f"plugins/{pid}/__init__.py" not in _names(z, pid):
                raise UpdateError("That zip has no plugin in it.")
    except KeyError:
        raise UpdateError("That isn't a Callbox plugin (it has no plugin.json). Pick a file named like "
                          "plugin-venues-1.3.0.zip from the GitHub release.")
    except (zipfile.BadZipFile, ValueError, OSError):
        raise UpdateError("That file isn't a zip Callbox can read.")
    if newer(info.get("needs_core") or "0", version()):
        raise UpdateError(f"{info.get('name') or pid} needs Callbox {info['needs_core']} or newer. Update Callbox first.")
    return info


# ---- putting the files in place -------------------------------------------------------------------------
def _current(pid):
    """Every program file an update of pid replaces."""
    roots = [os.path.join(APP_DIR, d) for d in CORE_DIRS] if pid == "core" else [os.path.join(APP_DIR, "plugins", pid)]
    out = [f for f in CORE_FILES if os.path.isfile(os.path.join(APP_DIR, *f.split("/")))] if pid == "core" else []
    for root in roots:
        for d, dirs, files in os.walk(root):
            dirs[:] = [x for x in dirs if x != "__pycache__" and not (d == root and pid != "core" and x in KEEP)]
            out += [os.path.relpath(os.path.join(d, f), APP_DIR).replace(os.sep, "/") for f in files]
    return out


def apply(zips, what="The update"):
    """zips: [(id, path)]. Backs up what's there, then swaps the new files in. If anything goes wrong
    halfway, everything goes back. Restart Callbox afterwards."""
    stamp = time.strftime("%Y%m%d-%H%M%S")
    backup, stage = os.path.join(DATA_DIR, "backups", stamp), os.path.join(WORK, "staged")
    shutil.rmtree(stage, ignore_errors=True)
    incoming, existing = [], []
    for pid, path in zips:
        try:
            with zipfile.ZipFile(path) as z:
                names = _names(z, pid)
                for rel in names:
                    dst = os.path.join(stage, *rel.split("/"))
                    os.makedirs(os.path.dirname(dst), exist_ok=True)
                    with z.open(rel) as src, open(dst, "wb") as f:
                        shutil.copyfileobj(src, f)
        except (zipfile.BadZipFile, OSError) as e:
            raise UpdateError(f"Couldn't unpack the update ({e}).")
        incoming += names
        existing += _current(pid)
    note = {"what": what, "backup": backup, "old": existing, "new": [r for r in incoming if r not in set(existing)],
            "tries": 0}
    try:
        os.makedirs(backup, exist_ok=True)          # also when there's nothing to back up (a new plugin)
        for rel in existing:
            dst = os.path.join(backup, *rel.split("/"))
            os.makedirs(os.path.dirname(dst), exist_ok=True)
            shutil.copyfile(os.path.join(APP_DIR, *rel.split("/")), dst)
    except OSError as e:
        raise UpdateError(f"Couldn't back up the current version, so nothing was changed ({e}).")
    boot.write_pending(note)
    try:
        for rel in incoming:
            dst = os.path.join(APP_DIR, *rel.split("/"))
            os.makedirs(os.path.dirname(dst), exist_ok=True)
            shutil.copyfile(os.path.join(stage, *rel.split("/")), dst + ".new")
            os.replace(dst + ".new", dst)
        for rel in set(existing) - set(incoming):
            os.remove(os.path.join(APP_DIR, *rel.split("/")))
    except OSError as e:
        for rel in incoming:
            try:
                os.remove(os.path.join(APP_DIR, *rel.split("/")) + ".new")
            except OSError:
                pass
        boot.rollback(note)
        raise UpdateError(f"Couldn't replace a file, so the old version was put back ({e}).")
    shutil.rmtree(stage, ignore_errors=True)
    shutil.rmtree(os.path.join(WORK, "download"), ignore_errors=True)
    _prune()
    return note


def _prune():
    root = os.path.join(DATA_DIR, "backups")
    try:
        names = sorted(os.listdir(root))
    except OSError:
        return
    for name in names[:-BACKUPS_KEPT]:
        shutil.rmtree(os.path.join(root, name), ignore_errors=True)

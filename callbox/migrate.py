"""First run: copy your Call Strip + Cam Remote setup into Callbox.

Only runs when Callbox has no settings yet (data/config.json missing) and the old apps sit next to it
(..\\CallStrip and ..\\CamRemote). Everything is COPIED; the old apps are never changed, so they still
work as a fallback.

What comes over:
  Call Strip: every setting (Discord login, OBS, strip, people, groups, looks, venues, puppets, theme),
              uploaded pictures, your icon, your own themes, your popsicle stick.
  Cam Remote: every setting (into "remote"), effects.json, sounds, effect plugins, cloudflared.
File paths in the settings that pointed into the old app folders are pointed at the copies.
"""
import json
import os
import shutil

from .paths import APP_DIR, DATA_DIR, data

NOTE = data("migrated.txt")


def _old(name):
    return os.path.join(os.path.dirname(APP_DIR), name)


def _load(path):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return None


def _copytree(src, dst, log):
    if not os.path.isdir(src):
        return 0
    n = 0
    for root, _dirs, files in os.walk(src):
        rel = os.path.relpath(root, src)
        if "__pycache__" in rel:
            continue
        os.makedirs(os.path.join(dst, rel), exist_ok=True)
        for f in files:
            if f.endswith(".pyc"):
                continue
            s, d = os.path.join(root, f), os.path.join(dst, rel, f)
            if not os.path.exists(d):
                try:
                    shutil.copy2(s, d)
                    n += 1
                except OSError as e:
                    log(f"Couldn't copy {s}: {e}")
    return n


def _remap(obj, old_dir, new_dir):
    """Strings that are paths inside old_dir now point inside new_dir."""
    old = os.path.join(os.path.normcase(os.path.abspath(old_dir)), "")
    if isinstance(obj, dict):
        return {k: _remap(v, old_dir, new_dir) for k, v in obj.items()}
    if isinstance(obj, list):
        return [_remap(v, old_dir, new_dir) for v in obj]
    if isinstance(obj, str) and len(obj) > 3 and (":" in obj[:3] or obj.startswith("\\\\")):
        full = os.path.normcase(os.path.abspath(obj))
        if full.startswith(old):
            return os.path.join(new_dir, os.path.abspath(obj)[len(old):])
    return obj


def first_run(log=print):
    """Returns a short summary if something was copied, else ''."""
    cfg_path = data("config.json")
    if os.path.exists(cfg_path):
        return ""
    cs_dir, cr_dir = _old("CallStrip"), _old("CamRemote")
    cs, cr = _load(os.path.join(cs_dir, "config.json")), _load(os.path.join(cr_dir, "config.json"))
    if cs is None and cr is None:
        return ""
    done = []
    out = {}
    if cs is not None:
        out = _remap(cs, cs_dir, DATA_DIR)
        n = _copytree(os.path.join(cs_dir, "pictures"), data("pictures"), log)
        _copytree(os.path.join(cs_dir, "assets"), data("assets"), log)
        _copytree(os.path.join(cs_dir, "themes"), data("themes"), log)
        # your popsicle stick (Callbox itself ships a plain one)
        st = out.setdefault("venues", {}).setdefault("settings", {})
        stick = os.path.join(cs_dir, "strip", "assets", "stick.png")
        if not st.get("stick_image") and os.path.isfile(stick):
            os.makedirs(data("assets"), exist_ok=True)
            shutil.copy2(stick, data("assets", "stick.png"))
            st["stick_image"] = data("assets", "stick.png")
        done.append(f"Call Strip settings and {n} uploaded picture file{'s' * (n != 1)}")
    if cr is not None:
        rdir = data("remote")
        os.makedirs(rdir, exist_ok=True)
        out = _remap(out, cr_dir, rdir)              # e.g. venue sounds that lived in Cam Remote\sounds
        out["remote"] = _remap(cr, cr_dir, rdir)
        for name in ("effects.json",):
            if os.path.isfile(os.path.join(cr_dir, name)):
                shutil.copy2(os.path.join(cr_dir, name), os.path.join(rdir, name))
        _copytree(os.path.join(cr_dir, "sounds"), os.path.join(rdir, "sounds"), log)
        _copytree(os.path.join(cr_dir, "plugins"), os.path.join(rdir, "plugins"), log)
        exe = os.path.join(cr_dir, "bin", "cloudflared.exe")
        mine = os.path.join(APP_DIR, "plugins", "remote", "bin", "cloudflared.exe")
        if os.path.isfile(exe) and not os.path.exists(mine):
            os.makedirs(os.path.dirname(mine), exist_ok=True)
            shutil.copy2(exe, mine)
        done.append("Cam Remote settings, effects and sounds")
    app = out.setdefault("app", {})
    app["plugins"] = {"venues": True, "fun": True, "remote": cr is not None}
    app["shortcuts_offered"] = False        # Callbox makes its own Start Menu + desktop shortcuts
    tmp = cfg_path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(out, f, indent=2)
    os.replace(tmp, cfg_path)
    summary = "Copied from the old apps: " + "; ".join(done) + ". The old apps weren't changed."
    with open(NOTE, "w", encoding="utf-8") as f:
        f.write(summary + "\n")
    log(summary)
    return summary

"""Starting Callbox, and getting back up if an update broke it.

An update leaves data/updates/pending.json behind: which files it wrote, and where the old ones are
backed up. Once the new version has run for a few seconds, the note is removed (confirm()). If it
crashes before that, or never got that far twice in a row, the old files go back and Callbox starts
again as it was. Only plain Python here, so it works even when the rest of the update doesn't.
"""
import json
import os
import shutil
import sys
import time
import traceback

from .paths import APP_DIR, DATA_DIR, SCRIPT

PENDING = os.path.join(DATA_DIR, "updates", "pending.json")
CRASH_LOG = os.path.join(DATA_DIR, "crash.log")
FAILED_NOTE = os.path.join(DATA_DIR, "updates", "rolled-back.txt")


def _pending():
    try:
        with open(PENDING, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return None


def write_pending(note):
    os.makedirs(os.path.dirname(PENDING), exist_ok=True)
    tmp = PENDING + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(note, f, indent=1)
    os.replace(tmp, PENDING)


def confirm():
    """The new version runs fine: keep it."""
    try:
        os.remove(PENDING)
    except OSError:
        pass


def rollback(note=None):
    """Puts the files from before the update back. True if there was something to put back."""
    note = note or _pending()
    if not note:
        return False
    for rel in note.get("new", []):                    # files the update added
        try:
            os.remove(os.path.join(APP_DIR, *rel.split("/")))
        except OSError:
            pass
    for rel in note.get("old", []):                    # files it replaced or removed
        src, dst = os.path.join(note["backup"], *rel.split("/")), os.path.join(APP_DIR, *rel.split("/"))
        try:
            os.makedirs(os.path.dirname(dst), exist_ok=True)
            shutil.copyfile(src, dst)
        except OSError:
            pass
    confirm()
    return True


def _note_crash(text):
    try:
        with open(CRASH_LOG, "a", encoding="utf-8") as f:
            f.write(f"{time.strftime('%Y-%m-%d %H:%M:%S')}\n{text}\n")
    except OSError:
        pass


def _say(text):
    try:
        import tkinter
        from tkinter import messagebox
        r = tkinter.Tk()
        r.withdraw()
        messagebox.showerror("Callbox", text, parent=r)
        r.destroy()
    except Exception:
        print(text, file=sys.stderr)


def _undo_and_restart(note):
    rollback(note)
    try:
        with open(FAILED_NOTE, "w", encoding="utf-8") as f:
            f.write(note.get("what", "The update"))
    except OSError:
        pass
    # a fresh process, so none of the broken version stays loaded
    args = [a for a in sys.argv[1:] if a != "--restarted"] + ["--restarted"]
    import subprocess
    subprocess.Popen([sys.executable, SCRIPT] + args, cwd=APP_DIR, close_fds=True)
    os._exit(1)


def _hold_mutex():
    """Lets the installer and uninstaller see that Callbox is running, so they can ask to close it."""
    if os.name == "nt":
        try:
            import ctypes
            _hold_mutex.handle = ctypes.windll.kernel32.CreateMutexW(None, False, "CallboxIsRunning")
        except Exception:
            pass


def run():
    _hold_mutex()
    note = _pending()
    if note:
        note["tries"] = int(note.get("tries", 0)) + 1
        if note["tries"] > 2:                          # it died twice without even an error
            _undo_and_restart(note)
        write_pending(note)
    try:
        from .ui import main
        main()
    except Exception:
        _note_crash(traceback.format_exc())
        if note and _pending():
            _undo_and_restart(note)
        _say("Callbox couldn't start.\n\n" + traceback.format_exc(limit=-2)
             + f"\nThe details are in:\n{CRASH_LOG}")
        raise SystemExit(1)

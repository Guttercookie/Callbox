"""Where Callbox keeps things.

APP_DIR is the program (code, built-in pages, plugins). DATA_DIR is everything that belongs to the
person using it: settings, uploaded pictures, caches, themes, their own icon. Keeping the two apart
means an update or reinstall can replace the program without touching anyone's setup.

DATA_DIR is, in this order:
  - whatever CALLBOX_DATA points to
  - %APPDATA%\\Callbox when Callbox was put there by the installer (it leaves an install.json)
  - data/ inside the app folder (running from a plain folder)
"""
import os

APP_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
WEB_DIR = os.path.join(APP_DIR, "web")
PLUGINS_DIR = os.path.join(APP_DIR, "plugins")
SCRIPT = os.path.join(APP_DIR, "Callbox.pyw")


def installed():
    """True if the installer put this copy here (not a plain folder)."""
    return os.path.isfile(os.path.join(APP_DIR, "install.json"))


def _data_dir():
    if os.environ.get("CALLBOX_DATA"):
        return os.environ["CALLBOX_DATA"]
    if installed() and os.environ.get("APPDATA"):
        return os.path.join(os.environ["APPDATA"], "Callbox")
    return os.path.join(APP_DIR, "data")


DATA_DIR = _data_dir()
os.makedirs(DATA_DIR, exist_ok=True)


def data(*parts):
    return os.path.join(DATA_DIR, *parts)


def app(*parts):
    return os.path.join(APP_DIR, *parts)


def version():
    try:
        with open(app("VERSION"), encoding="utf-8") as f:
            return f.read().strip()
    except OSError:
        return ""


def runtime_version():
    """Number of the bundled Python setup (runtime/RUNTIME), or None when running on your own Python."""
    try:
        with open(app("runtime", "RUNTIME"), encoding="utf-8") as f:
            return int(f.read().strip())
    except (OSError, ValueError):
        return None

"""System tray icon + "start with Windows".

The tray uses pystray + Pillow. If they're missing, the app installs them for the
current user on first run (one time). If that fails, closing just minimizes.
"""
import os
import subprocess
import sys
import threading

RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
RUN_NAME = "Callbox"


def _load_pystray(log):
    try:
        import pystray  # noqa: F401
        from PIL import Image  # noqa: F401
        return True
    except ImportError:
        pass
    log("Tray: installing pystray + Pillow (one time)…")
    exe = sys.executable
    if exe.lower().endswith("pythonw.exe"):
        alt = exe[:-len("pythonw.exe")] + "python.exe"
        if os.path.exists(alt):
            exe = alt
    try:
        flags = 0x08000000 if os.name == "nt" else 0   # CREATE_NO_WINDOW
        subprocess.run([exe, "-m", "pip", "install", "--user", "--quiet", "pystray", "pillow"],
                       check=True, timeout=300, creationflags=flags)
        import site
        import importlib
        site.addsitedir(site.getusersitepackages())
        importlib.invalidate_caches()
        import pystray  # noqa: F401
        from PIL import Image  # noqa: F401
        log("Tray: ready")
        return True
    except Exception as e:
        log(f"Tray unavailable ({e}); closing will minimize instead")
        return False


def _icon_image():
    from .shell import icon_image
    return icon_image(64)


class Tray:
    def __init__(self, on_open, on_quit, log, on_restart=None, extra=None):
        """extra: [(label, action, checked fn or None, enabled fn or None)], shown above Restart (1.2.0:
        plugins add theirs through the tray_items hook, e.g. Remote on ✓)."""
        self.on_open, self.on_quit, self.log = on_open, on_quit, log
        self.on_restart = on_restart
        self.extra = list(extra or [])
        self.icon = None
        self.available = False

    def start(self):
        """Loads (or installs) the tray library in the background, then shows the icon."""
        threading.Thread(target=self._start, daemon=True, name="tray").start()

    def _start(self):
        if not _load_pystray(self.log):
            return
        import pystray
        items = [pystray.MenuItem("Open Callbox", lambda *_: self.on_open(), default=True)]
        if self.extra:
            items.append(pystray.Menu.SEPARATOR)
        for label, action, checked, enabled in self.extra:
            kw = {}
            if checked:
                kw["checked"] = lambda _i, f=checked: bool(f())
            if enabled:
                kw["enabled"] = lambda _i, f=enabled: bool(f())
            items.append(pystray.MenuItem(label, lambda *_a, f=action: f(), **kw))
        if self.extra:
            items.append(pystray.Menu.SEPARATOR)
        if self.on_restart:
            items.append(pystray.MenuItem("Restart", lambda *_: self.on_restart()))
        items += [pystray.Menu.SEPARATOR, pystray.MenuItem("Quit", lambda *_: self.on_quit())]
        from .shell import APP_ID
        self.icon = pystray.Icon(APP_ID, _icon_image(), f"Callbox {_version()}", pystray.Menu(*items))
        self.available = True
        self.icon.run()

    def update_menu(self):
        """Re-reads the ✓ marks and greyed-out items (call after they change)."""
        if self.icon:
            try:
                self.icon.update_menu()
            except Exception:
                pass

    def notify(self, text, title="Callbox"):
        """A normal Windows notification (corner popup + Action Center), from the tray icon."""
        if not self.icon:
            return False
        try:
            self.icon.notify(text, title)
            return True
        except Exception as e:
            self.log(f"Notification failed: {e}")
            return False

    def set_icon(self):
        """Picks up a new icon picture (App tab)."""
        if self.icon:
            try:
                self.icon.icon = _icon_image()
            except Exception:
                pass

    def stop(self):
        if self.icon:
            try:
                self.icon.stop()
            except Exception:
                pass


# ---- start with Windows ----------------------------------------------------------
def _version():
    from .paths import version
    return version()


def _launch_command(minimized=True):
    from .shell import launch_args
    return " ".join(f'"{a}"' if " " in a or a.endswith((".exe", ".pyw")) else a
                    for a in launch_args(tray=minimized))


def startup_supported():
    return os.name == "nt"


def startup_enabled():
    if os.name != "nt":
        return False
    import winreg
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY) as k:
            winreg.QueryValueEx(k, RUN_NAME)
            return True
    except OSError:
        return False


def set_startup(enabled, minimized=True):
    if os.name != "nt":
        return
    import winreg
    with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY, 0, winreg.KEY_SET_VALUE) as k:
        if enabled:
            winreg.SetValueEx(k, RUN_NAME, 0, winreg.REG_SZ, _launch_command(minimized))
        else:
            try:
                winreg.DeleteValue(k, RUN_NAME)
            except OSError:
                pass

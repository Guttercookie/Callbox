"""Windows-side polish (v0.11.0): the app icon, its own taskbar identity, a title bar that matches
the theme, Start Menu / desktop shortcuts, and restarting itself.

Icon: drop your own square picture at `assets/icon.png` (or pick one in the App tab) and it's used
everywhere: window, taskbar, tray, shortcuts. Without one, Callbox draws a simple placeholder.
"""
import os
import subprocess
import sys

from .theme import APP_DIR, T

APP_ID = "CookieJar.Callbox"           # groups the taskbar button under Callbox, not Python
from .paths import DATA_DIR, SCRIPT
ASSETS = os.path.join(DATA_DIR, "assets")
USER_ICON = os.path.join(ASSETS, "icon.png")
CACHE = os.path.join(DATA_DIR, "cache")
ICO = os.path.join(CACHE, "callbox.ico")
PNG = os.path.join(CACHE, "callbox-icon.png")
NO_WINDOW = 0x08000000 if os.name == "nt" else 0


# ---- icon -------------------------------------------------------------------------------
def _placeholder(size=256):
    """Rounded tile in the app's colors with three little heads in a row (the call strip)."""
    from PIL import Image, ImageDraw
    S = size * 4
    img = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    # tile: vertical blend from the second accent to the accent
    tile = Image.new("RGBA", (S, S))
    a = [int(T["accent2"][i:i + 2], 16) for i in (1, 3, 5)]
    b = [int(T["accent"][i:i + 2], 16) for i in (1, 3, 5)]
    td = ImageDraw.Draw(tile)
    for y in range(S):
        t = y / (S - 1)
        td.line([(0, y), (S, y)], fill=tuple(round(x + (z - x) * t) for x, z in zip(a, b)) + (255,))
    mask = Image.new("L", (S, S), 0)
    ImageDraw.Draw(mask).rounded_rectangle((0, 0, S - 1, S - 1), radius=int(S * 0.22), fill=255)
    img.paste(tile, (0, 0), mask)
    # three heads + shoulders, middle one bigger, bottoms on one line
    ink = (255, 255, 255, 255)
    shade = (255, 255, 255, 150)
    base = S * 0.80
    for cx, r, col in ((S * 0.24, S * 0.085, shade), (S * 0.76, S * 0.085, shade), (S * 0.5, S * 0.115, ink)):
        d.ellipse((cx - r, base - r * 4.6, cx + r, base - r * 2.6), fill=col)               # head
        d.pieslice((cx - r * 2.0, base - r * 2.3, cx + r * 2.0, base + r * 1.7), 180, 360, fill=col)  # shoulders
    # the strip line under them
    d.rounded_rectangle((S * 0.14, S * 0.83, S * 0.86, S * 0.865), radius=S * 0.02, fill=ink)
    return img.resize((size, size), Image.LANCZOS)


def icon_image(size=256):
    """Your icon if you've set one, else the placeholder."""
    from PIL import Image
    if os.path.isfile(USER_ICON):
        try:
            with Image.open(USER_ICON) as im:
                im = im.convert("RGBA")
                w, h = im.size
                s = max(w, h)
                sq = Image.new("RGBA", (s, s), (0, 0, 0, 0))
                sq.paste(im, ((s - w) // 2, (s - h) // 2))
                return sq.resize((size, size), Image.LANCZOS)
        except Exception:
            pass
    return _placeholder(size)


def build_icon_files():
    """Writes cache/callbox.ico (every Windows size) + a PNG. Returns the .ico path or None."""
    try:
        os.makedirs(CACHE, exist_ok=True)
        img = icon_image(256)
        img.save(PNG)
        img.save(ICO, sizes=[(16, 16), (20, 20), (24, 24), (32, 32), (40, 40), (48, 48), (64, 64), (128, 128), (256, 256)])
        return ICO
    except Exception:
        return None


def set_user_icon(src):
    """Copy a picture in as the app icon (any size; it's squared up). '' / None resets to the placeholder."""
    os.makedirs(ASSETS, exist_ok=True)
    if not src:
        try:
            os.remove(USER_ICON)
        except OSError:
            pass
    else:
        from PIL import Image
        with Image.open(src) as im:
            im.convert("RGBA").save(USER_ICON)
    return build_icon_files()


# ---- window -----------------------------------------------------------------------------
def set_app_id():
    if os.name != "nt":
        return
    try:
        import ctypes
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(APP_ID)
    except Exception:
        pass


def dress_window(root, log=None):
    """Window + taskbar icon, and a title bar in the theme's colors (dark title bar on Windows 10,
    themed caption color on Windows 11)."""
    ico = ICO if os.path.isfile(ICO) else build_icon_files()
    try:
        if ico and os.name == "nt":
            root.iconbitmap(default=ico)
        from PIL import ImageTk
        root._icon_imgs = [ImageTk.PhotoImage(icon_image(s)) for s in (64, 32, 16)]
        root.iconphoto(True, *root._icon_imgs)
    except Exception as e:
        if log:
            log(f"Window icon: {e}")
    if os.name != "nt":
        return
    try:
        import ctypes
        from ctypes import wintypes
        root.update_idletasks()
        hwnd = ctypes.windll.user32.GetParent(root.winfo_id()) or root.winfo_id()
        dwm = ctypes.windll.dwmapi.DwmSetWindowAttribute

        def setattr_(attr, value):
            v = wintypes.DWORD(value)
            dwm(wintypes.HWND(hwnd), wintypes.DWORD(attr), ctypes.byref(v), ctypes.sizeof(v))

        from .theme import is_light
        setattr_(20, 0 if is_light(T["bg"]) else 1)          # DWMWA_USE_IMMERSIVE_DARK_MODE

        def colorref(c):
            r, g, b = (int(c[i:i + 2], 16) for i in (1, 3, 5))
            return r | (g << 8) | (b << 16)
        setattr_(35, colorref(T["bg"]))                       # DWMWA_CAPTION_COLOR (Win 11)
        setattr_(36, colorref(T["fg"]))                       # DWMWA_TEXT_COLOR (Win 11)
        setattr_(34, colorref(T["border"]))                   # DWMWA_BORDER_COLOR (Win 11)
    except Exception:
        pass


# ---- launching --------------------------------------------------------------------------
def pythonw():
    """pythonw.exe next to the running Python (no console window), else whatever is running us."""
    exe = sys.executable
    low = exe.lower()
    if low.endswith("python.exe"):
        w = exe[:-len("python.exe")] + "pythonw.exe"
        if os.path.exists(w):
            return w
    return exe


def launch_args(tray=False, restarted=False):
    args = [pythonw(), SCRIPT]
    if tray:
        args.append("--tray")
    if restarted:
        args.append("--restarted")
    return args


def relaunch(tray=False):
    """Start a fresh copy (it waits for this one to let go of its port)."""
    flags = 0
    if os.name == "nt":
        flags = 0x00000008 | 0x00000200 | NO_WINDOW     # DETACHED_PROCESS | NEW_PROCESS_GROUP
    subprocess.Popen(launch_args(tray=tray, restarted=True), cwd=APP_DIR, close_fds=True,
                     creationflags=flags)


# ---- shortcuts --------------------------------------------------------------------------
def _folders():
    appdata = os.environ.get("APPDATA", "")
    start = os.path.join(appdata, "Microsoft", "Windows", "Start Menu", "Programs")
    desk = os.path.join(os.path.expanduser("~"), "Desktop")
    try:   # a OneDrive-redirected desktop
        import ctypes
        from ctypes import wintypes
        buf = ctypes.create_unicode_buffer(wintypes.MAX_PATH)
        if ctypes.windll.shell32.SHGetFolderPathW(None, 0x0010, None, 0, buf) == 0:
            desk = buf.value
    except Exception:
        pass
    return {"start": start, "desktop": desk}


def shortcut_path(where):
    return os.path.join(_folders()[where], "Callbox.lnk")


def has_shortcut(where):
    return os.name == "nt" and os.path.isfile(shortcut_path(where))


def make_shortcut(where):
    """Start Menu or desktop shortcut: pythonw + Callbox.pyw, with the app icon, no console."""
    if os.name != "nt":
        raise OSError("Shortcuts are Windows only")
    ico = ICO if os.path.isfile(ICO) else build_icon_files()
    lnk = shortcut_path(where)
    os.makedirs(os.path.dirname(lnk), exist_ok=True)

    def q(s):
        return "'" + str(s).replace("'", "''") + "'"
    ps = (f"$s=(New-Object -ComObject WScript.Shell).CreateShortcut({q(lnk)});"
          f"$s.TargetPath={q(pythonw())};$s.Arguments={q(chr(34) + SCRIPT + chr(34))};"
          f"$s.WorkingDirectory={q(APP_DIR)};$s.Description='Callbox';"
          + (f"$s.IconLocation={q(ico + ',0')};" if ico else "") + "$s.Save()")
    subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", ps],
                   check=True, timeout=30, creationflags=NO_WINDOW, capture_output=True)
    return lnk


def remove_shortcut(where):
    try:
        os.remove(shortcut_path(where))
    except OSError:
        pass


def refresh_shortcuts():
    """After the icon changes: rewrite the shortcuts that exist so they pick it up."""
    for w in ("start", "desktop"):
        if has_shortcut(w):
            try:
                make_shortcut(w)
            except Exception:
                pass


# ---- browser (1.2.0) ----------------------------------------------------------------------
def chrome_path():
    """chrome.exe if it's installed (PATH, Program Files, or this user's AppData), else None."""
    import shutil
    local = os.environ.get("LOCALAPPDATA", "")
    for exe in (shutil.which("chrome"), r"C:\Program Files\Google\Chrome\Application\chrome.exe",
                r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
                os.path.join(local, "Google", "Chrome", "Application", "chrome.exe") if local else ""):
        if exe and os.path.isfile(exe):
            return exe
    return None


def open_in_chrome(url):
    """Opens url in Chrome; falls back to the default browser when Chrome isn't found."""
    exe = chrome_path()
    if exe:
        try:
            subprocess.Popen([exe, url], creationflags=NO_WINDOW)
            return True
        except OSError:
            pass
    import webbrowser
    webbrowser.open(url)
    return False

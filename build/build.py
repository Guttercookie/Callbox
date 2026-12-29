"""Builds a release into dist/:  python3 build/build.py [--no-installer]

  callbox-core-<version>.zip      what the updater downloads for Callbox itself
  plugin-<id>-<version>.zip       one per plugin (the updater, and Add from a file)
  callbox.json                    the list the updater reads (versions, SHA-256, change notes)
  Callbox-Setup.exe               the installer (needs makensis; downloads Windows Python the first time)

Bump VERSION / a plugin's version and add its change notes first. If the bundled Python setup changes,
raise RUNTIME: copies with an older one are told to get the new installer.
"""
import hashlib
import io
import json
import os
import re
import shutil
import subprocess
import sys
import tarfile
import urllib.request
import zipfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
WORK = os.path.join(os.environ.get("CALLBOX_BUILD") or os.path.join(ROOT, "build", "work"))
os.makedirs(WORK, exist_ok=True)
os.environ["CALLBOX_DATA"] = os.path.join(WORK, "data")
DIST = os.path.join(ROOT, "dist")
RUNTIME = 1
KEEP_OUT = ("__pycache__", ".pyc", "cloudflared", ".keep")

# Windows Python from conda-forge: unpacked, so it can live inside Callbox's folder
CONDA = "https://conda.anaconda.org/conda-forge/win-64/"
PACKAGES = ["python-3.13.18-h749f706_101_cp313", "libpython-3.13.18-h33ed8cb_101_cp313", "tk-8.6.13-h967ab96_4",
            "openssl-3.6.5-hf411b9b_0", "libffi-3.7.0-h3d046cb_1", "libsqlite-3.55.0-h6990d8e_100",
            "bzip2-1.0.8-h0ad9c76_10", "liblzma-5.8.5-h6590445_0", "libexpat-2.11.0-h5461014_0",
            "libzlib-1.3.2-h6590445_4", "libmpdec-4.0.0-hfd05255_2", "vc14_runtime-14.52.37029-h0e191be_46"]
DROP = re.compile(r"^Lib/(test|idlelib|ensurepip|turtledemo|lib2to3|pydoc_data|venv|tkinter/test|site-packages/pip.*"
                  r"|site-packages/setuptools.*)(/|$)|/__pycache__/|\.pdb$|^DLLs/(_test|_ctypes_test|xxlimited)")


def files(*tops):
    for top in tops:
        full = os.path.join(ROOT, *top.split("/"))
        if os.path.isfile(full):
            yield top
        for d, dirs, names in os.walk(full):
            dirs[:] = sorted(x for x in dirs if x != "__pycache__")
            for n in sorted(names):
                rel = os.path.relpath(os.path.join(d, n), ROOT).replace(os.sep, "/")
                if not any(k in rel for k in KEEP_OUT):
                    yield rel


def make_zip(name, rels, extra=None):
    path = os.path.join(DIST, name)
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED, compresslevel=9) as z:
        for n, text in (extra or {}).items():
            z.writestr(zipfile.ZipInfo(n, (2026, 1, 1, 0, 0, 0)), text)
        for rel in rels:
            info = zipfile.ZipInfo(rel, (2026, 1, 1, 0, 0, 0))
            info.compress_type = zipfile.ZIP_DEFLATED
            with open(os.path.join(ROOT, *rel.split("/")), "rb") as f:
                z.writestr(info, f.read())
    with open(path, "rb") as f:
        raw = f.read()
    print(f"  {name}  {len(raw) / 1024:.0f} KB")
    return {"file": name, "sha256": hashlib.sha256(raw).hexdigest(), "size": len(raw)}


def release():
    from callbox import plugins as P, updater
    from callbox.changelog import CORE_CHANGES
    ver = open(os.path.join(ROOT, "VERSION")).read().strip()
    problems = []
    if CORE_CHANGES[0][0] != ver:
        problems.append(f"VERSION is {ver} but the newest change notes are for {CORE_CHANGES[0][0]}")
    found = P.discover(problems.append)
    for p in found:
        if not p.changelog or p.changelog[0][0] != p.version:
            problems.append(f"{p.name} is {p.version} but its newest change notes aren't")
    if problems:
        raise SystemExit("\n".join(problems))
    shutil.rmtree(DIST, ignore_errors=True)
    os.makedirs(DIST)
    core = make_zip(f"callbox-core-{ver}.zip", files(*updater.CORE_DIRS, *updater.CORE_FILES))
    man = {"format": updater.FORMAT, "tag": f"v{ver}",
           "core": dict(core, version=ver, runtime=RUNTIME, changes=CORE_CHANGES), "plugins": {}}
    for p in found:
        info = {"id": p.id, "name": p.name, "version": p.version, "description": p.description,
                "requires": p.requires, "needs_core": p.needs_core}
        z = make_zip(f"plugin-{p.id}-{p.version}.zip", files(f"plugins/{p.id}"),
                     {"plugin.json": json.dumps(info, indent=1)})
        man["plugins"][p.id] = dict(info, **z, changes=p.changelog)
    with open(os.path.join(DIST, "callbox.json"), "w", encoding="utf-8") as f:
        json.dump(man, f, indent=1, ensure_ascii=False)
    return ver, found


# ---- the installer --------------------------------------------------------------------------------------
def fetch(url, name):
    path = os.path.join(WORK, name)
    if not os.path.isfile(path):
        print("  getting", name)
        with urllib.request.urlopen(url) as r, open(path + ".part", "wb") as f:
            shutil.copyfileobj(r, f)
        os.replace(path + ".part", path)
    return path


def runtime():
    """A Windows Python folder with tkinter and what Callbox needs. Every DLL sits next to python.exe."""
    out = os.path.join(WORK, "runtime")
    shutil.rmtree(out, ignore_errors=True)
    want = {}
    repo = json.load(open(fetch(CONDA + "current_repodata.json", "repodata.json"), encoding="utf-8"))
    for pk in PACKAGES:
        path = fetch(CONDA + pk + ".conda", pk + ".conda")
        rec = repo["packages.conda"].get(pk + ".conda")
        if rec and hashlib.sha256(open(path, "rb").read()).hexdigest() != rec["sha256"]:
            raise SystemExit(f"{pk} doesn't match its published SHA-256")
        with zipfile.ZipFile(path) as z:
            for part in z.namelist():
                if not part.endswith(".tar.zst"):
                    continue
                tar = subprocess.run(["zstd", "-dc"], input=z.read(part), stdout=subprocess.PIPE, check=True).stdout
                with tarfile.open(fileobj=io.BytesIO(tar)) as t:
                    for m in t.getmembers():
                        n = m.name
                        if not m.isfile():
                            continue
                        if n.startswith("info/licenses/"):
                            to = f"licenses/{pk.split('-')[0]}/" + n.split("/", 2)[2]
                        elif re.match(r"^(python|pythonw)\.exe$|^[^/]+\.dll$", n, re.I):
                            to = n
                        elif re.match(r"^Library/bin/[^/]+\.dll$", n, re.I):
                            to = n.split("/")[-1]
                        elif re.match(r"^Library/lib/(tcl8|tk8)", n, re.I):
                            to = "tcl/" + n.split("/", 2)[2]
                        elif n.startswith(("Lib/", "DLLs/")):
                            to = n
                        else:
                            continue
                        if DROP.search(to) or "/demos/" in to or "/tzdata/" in to:
                            continue
                        want[to] = t.extractfile(m).read()
    for rel, raw in want.items():
        p = os.path.join(out, *rel.split("/"))
        os.makedirs(os.path.dirname(p), exist_ok=True)
        with open(p, "wb") as f:
            f.write(raw)
    site = os.path.join(out, "Lib", "site-packages")
    subprocess.run([sys.executable, "-m", "pip", "download", "-q", "--only-binary=:all:", "--platform", "win_amd64",
                    "--python-version", "3.13", "--implementation", "cp", "--no-deps", "-d", os.path.join(WORK, "wheels"),
                    "pillow", "pystray", "qrcode", "six", "colorama"], check=True)
    for w in os.listdir(os.path.join(WORK, "wheels")):
        with zipfile.ZipFile(os.path.join(WORK, "wheels", w)) as z:
            z.extractall(site)
    # only our own folders: ignores PYTHONPATH and packages from another Python on the PC
    with open(os.path.join(out, "python313._pth"), "w") as f:
        f.write("Lib\nDLLs\nLib/site-packages\nimport site\n")
    with open(os.path.join(out, "RUNTIME"), "w") as f:
        f.write(f"{RUNTIME}\n")
    return out


def installer(ver, found):
    rt = runtime()
    stage = os.path.join(WORK, "stage")
    shutil.rmtree(stage, ignore_errors=True)
    from callbox import updater
    for group, rels in [("core", files(*updater.CORE_DIRS, *updater.CORE_FILES))] + \
                       [(p.id, files(f"plugins/{p.id}")) for p in found]:
        for rel in rels:
            to = os.path.join(stage, group, *rel.split("/"))
            os.makedirs(os.path.dirname(to), exist_ok=True)
            shutil.copyfile(os.path.join(ROOT, *rel.split("/")), to)
    from callbox import shell
    shell._placeholder(256).save(os.path.join(WORK, "callbox.ico"),
                                 sizes=[(s, s) for s in (16, 20, 24, 32, 40, 48, 64, 128, 256)])
    size = sum(os.path.getsize(os.path.join(d, f)) for top in (rt, stage) for d, _x, fs in os.walk(top) for f in fs)
    subprocess.run(["makensis", "-V2", "-INPUTCHARSET", "UTF8", f"-DVERSION={ver}", f"-DWORK={WORK}", f"-DSIZE={size // 1024}",
                    f"-DOUT={os.path.join(DIST, 'Callbox-Setup.exe')}", os.path.join(ROOT, "build", "installer.nsi")],
                   check=True)
    print(f"  Callbox-Setup.exe  {os.path.getsize(os.path.join(DIST, 'Callbox-Setup.exe')) / 1e6:.1f} MB")


if __name__ == "__main__":
    v, plugs = release()
    if "--no-installer" not in sys.argv:
        installer(v, plugs)
    print("Callbox", v, "is in dist/")

"""Windows-specific helpers: known folders, scan roots, admin rights and the
small console utilities used while deleting protected system locations."""
from __future__ import annotations

import contextlib
import ctypes
import os
import stat
import subprocess
import sys
import uuid
from functools import lru_cache

from .config import HIDDEN_SYSTEM, HOME, REPARSE
from .exclusions import is_excluded

_FOLDER_IDS = {
    "Documents": "FDD39AD0-238F-46AF-ADB4-6C85480369C7",
    "Desktop": "B4BFCC3A-DB2C-424C-B029-7FE99A87C641",
    "Pictures": "33E28130-4E1E-4676-835A-98395C3BC3BB",
    "Videos": "18989B1D-99B5-455B-841C-AB7C74E4DDFC",
    "Music": "4BD8D571-6D19-48D3-BE97-422220080E43",
    "Downloads": "374DE290-123F-4565-9164-39C4925E467B",
}


@lru_cache(maxsize=None)
def known_folders():
    """((name, path), ...) exactly as Windows reports them, so folders that were
    moved to OneDrive or another drive are still found."""
    if os.name != "nt" or os.environ.get("CLEANER_HOME"):
        return ()

    class GUID(ctypes.Structure):
        _fields_ = [("a", ctypes.c_uint32), ("b", ctypes.c_uint16),
                    ("c", ctypes.c_uint16), ("d", ctypes.c_ubyte * 8)]

    out = []
    for name, gid in _FOLDER_IDS.items():
        try:
            u = uuid.UUID(gid)
            g = GUID(u.time_low, u.time_mid, u.time_hi_version,
                     (ctypes.c_ubyte * 8)(*u.bytes[8:]))
            buf = ctypes.c_void_p()
            res = ctypes.windll.shell32.SHGetKnownFolderPath(ctypes.byref(g), 0, None, ctypes.byref(buf))
            if buf.value:
                if res == 0:
                    out.append((name, ctypes.wstring_at(buf.value)))
                ctypes.windll.ole32.CoTaskMemFree(buf)
        except Exception:
            pass
    return tuple(out)


def scan_roots():
    """[(path, in_downloads, in_appdata)] - every place the scanner looks at."""
    roots = []

    def add(path, dl=False, ad=False):
        path = os.path.abspath(path)
        if not os.path.isdir(path) or is_excluded(path):
            return
        key = os.path.normcase(path)
        for r, _, _ in roots:
            rk = os.path.normcase(r)
            if key == rk or key.startswith(rk + os.sep):
                return                      # already covered by another root
        roots.append((path, dl, ad))

    known = dict(known_folders())
    for name in ("Documents", "Desktop", "Pictures", "Videos", "Music", "Downloads"):
        add(known.get(name) or os.path.join(HOME, name), dl=(name == "Downloads"))
    add(os.path.join(HOME, "AppData"), ad=True)          # hidden, so added explicitly

    try:
        tops = list(os.scandir(HOME))
    except OSError:
        tops = []
    for e in tops:                                       # any other visible profile folder
        n = e.name.lower()
        try:
            if not e.is_dir(follow_symlinks=False):
                continue
            attrs = getattr(e.stat(follow_symlinks=False), "st_file_attributes", 0)
        except OSError:
            continue
        if attrs & (REPARSE | HIDDEN_SYSTEM) or n == "appdata" or n.startswith(("onedrive", ".")):
            continue
        add(e.path)
    return roots


def is_admin():
    """True when the process runs elevated (administrator)."""
    try:
        return bool(ctypes.windll.shell32.IsUserAnAdmin())
    except Exception:
        return False


def relaunch_as_admin():
    """Ask Windows (UAC prompt) to start this program again as administrator.
    Returns True when the elevated copy was launched, False when the user said
    no to the prompt or Windows refused."""
    try:
        if getattr(sys, "frozen", False):                  # PyInstaller .exe
            exe, args = sys.executable, sys.argv[1:]
        else:
            exe, args = sys.executable, [os.path.abspath(sys.argv[0])] + sys.argv[1:]
        args = [a for a in args if a != "--admin"] + ["--admin"]
        res = ctypes.windll.shell32.ShellExecuteW(None, "runas", exe,
                                                  subprocess.list2cmdline(args), None, 1)
        return res > 32
    except Exception:
        return False


def _is_reparse(path):
    """True for junctions / symlinks (never followed in admin mode)."""
    try:
        st = os.lstat(path)
    except OSError:
        return False
    return bool(getattr(st, "st_file_attributes", 0) & REPARSE) or stat.S_ISLNK(st.st_mode)


def _run_quiet(cmd):
    """Run a console tool without a window. Returns its exit code, or -1 if it could not run."""
    try:
        return subprocess.run(cmd, capture_output=True,
                              creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)).returncode
    except (OSError, subprocess.SubprocessError, ValueError):
        return -1


@contextlib.contextmanager
def _services_stopped(names):
    """Stop the given services, and start again only those that this call stopped."""
    stopped = []
    try:
        for n in names:
            if _run_quiet(["net", "stop", n, "/y"]) == 0:     # 2 = was not running
                stopped.append(n)
        yield
    finally:
        for n in reversed(stopped):
            _run_quiet(["net", "start", n"])

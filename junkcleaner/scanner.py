"""The junk scanner: walks the user profile, applies the rule tables and emits
Item objects onto a queue for the GUI to display."""
from __future__ import annotations

import glob
import os
import threading
import time
from dataclasses import dataclass

from .config import (ARCHIVE_EXT, CLOUD_ONLY, DAY, DEV_DIRS, HOME, INSTALLER_EXT,
                     JUNK, LARGE_FILE, LISTING_MIN, MB, NEVER_FLAG, REPARSE, SYSTEM,
                     system_rules)
from .exclusions import contains_excluded, is_excluded
from .formatting import human
from .system import _is_reparse, is_admin, scan_roots


@dataclass
class Item:
    path: str
    size: int
    last_used: float
    category: str
    reason: str
    risk: str                 # "safe" | "review"
    is_dir: bool = False
    contents_only: bool = False
    in_downloads: bool = False
    iid: str = ""
    in_appdata: bool = False
    min_age_days: float = 0.0   # for contents_only: only files older than this are removed
    system: bool = False        # admin-mode item outside the user profile (see SysRule)

    @property
    def age_days(self):
        return max(0.0, (time.time() - self.last_used) / DAY)


VENDORS = {"google", "microsoft", "mozilla", "jetbrains", "adobe", "apple", "apple computer"}
APPDATA_SPECIAL = {"temp": "Windows Temp", "crashdumps": "Windows Crash Dumps",
                   "d3dscache": "Windows (DirectX)", "inetcache": "Windows Internet Cache"}


def software_name(it):
    """Best guess of the software or folder an item belongs to."""
    if it.system:
        return "Windows"
    path = os.path.abspath(it.path)
    parent = os.path.basename(os.path.dirname(path)) or os.path.basename(path)
    try:
        rel = os.path.relpath(path, HOME)
    except ValueError:                      # different drive
        return parent
    if rel.startswith(".."):
        return parent                       # known folder moved outside the profile
    parts = [p for p in rel.replace("\\", "/").split("/") if p]
    if not parts:
        return parent
    first = parts[0].lower()
    if first == "appdata" and len(parts) >= 3:
        name = parts[2]
        if name.lower() in APPDATA_SPECIAL:
            return APPDATA_SPECIAL[name.lower()]
        if name.lower() in VENDORS and len(parts) >= 4:
            return f"{name} {parts[3]}"
        return name
    if first.startswith(".") and len(parts) > 1:   # .gradle, .nuget, .m2 ...
        return parts[0].lstrip(".").capitalize()
    if os.path.basename(path).lower() in DEV_DIRS:  # project that owns the dependencies
        return parent
    return parent if not it.is_dir or it.contents_only else os.path.basename(path)


def dir_stats(path, stop=None, cutoff=None):
    """(total size, newest mtime/atime) of a folder, not following links.
    With cutoff (a timestamp) only files last used BEFORE it are counted."""
    size, newest, stack = 0, 0.0, [path]
    while stack:
        if stop is not None and stop.is_set():
            break
        d = stack.pop()
        try:
            with os.scandir(d) as it:
                for e in it:
                    try:
                        st = e.stat(follow_symlinks=False)
                        if getattr(st, "st_file_attributes", 0) & REPARSE or e.is_symlink():
                            continue
                        if e.is_dir(follow_symlinks=False):
                            if not is_excluded(e.path):
                                stack.append(e.path)
                        else:
                            last = max(st.st_mtime, st.st_atime)
                            if cutoff is None or last < cutoff:
                                size += st.st_size
                                newest = max(newest, last)
                    except OSError:
                        pass
        except OSError:
            pass
    if newest == 0.0:
        try:
            newest = os.stat(path).st_mtime
        except OSError:
            pass
    return size, newest


# -------------------------------------------------------------- scanning ----

class Scanner(threading.Thread):
    def __init__(self, q, min_size_mb, old_days, stop, include_system=False):
        super().__init__(daemon=True)
        self.q, self.stop = q, stop
        self.include_system = include_system
        self.min_size = int(min_size_mb * MB)
        self.old_days = old_days
        self.now = time.time()
        self.cutoff = self.now - old_days * DAY    # last used before this => "old enough"
        self.junk_paths = set()                    # handled by _junk, not walked again
        self.seen = 0

    def run(self):
        try:
            self._junk()
            if self.include_system and is_admin() and not self.stop.is_set():
                self._system()
            if not self.stop.is_set():
                self._walk()
        except Exception as exc:  # never let the thread die silently
            self.q.put(("progress", f"Scan error: {exc}"))
        self.q.put(("done", None))

    def _system(self):
        """Admin mode: the fixed list of system locations, nothing else."""
        for rule in system_rules():
            if self.stop.is_set():
                return
            p = rule.path
            if not os.path.isdir(p) or _is_reparse(p) or is_excluded(p):
                continue
            if not rule.contents_only and contains_excluded(p):
                continue
            self.q.put(("progress", f"Checking {p}"))
            cutoff = self.cutoff if rule.contents_only else None   # Windows.old: always listed
            size, newest = dir_stats(p, self.stop, cutoff)
            if size < LISTING_MIN:
                continue
            reason = rule.reason
            if rule.contents_only:
                reason += f" - files unused > {self.old_days:g} days"
            self.q.put(("item", Item(
                p, size, newest, rule.category, reason, rule.risk,
                is_dir=True, contents_only=rule.contents_only, system=True,
                min_age_days=self.old_days if rule.contents_only else 0.0)))

    def _junk(self):
        for rel, cat, reason, risk in JUNK:
            pattern = os.path.join(HOME, *rel.split("/"))
            for p in glob.glob(pattern):
                if self.stop.is_set():
                    return
                if not os.path.isdir(p) or is_excluded(p):
                    continue
                self.junk_paths.add(os.path.normcase(os.path.abspath(p)))
                self.q.put(("progress", f"Checking {p}"))
                size, newest = dir_stats(p, self.stop, self.cutoff)   # old files only
                if size >= LISTING_MIN:
                    self.q.put(("item", Item(
                        p, size, newest, cat, f"{reason} - files unused > {self.old_days:g} days",
                        risk, is_dir=True, contents_only=True,
                        in_appdata=rel.startswith("AppData"), min_age_days=self.old_days)))

    def _walk(self):
        for root, in_dl, in_ad in scan_roots():
            if self.stop.is_set():
                return
            self.q.put(("progress", f"Scanning {root}"))
            self._walk_dir(root, in_dl, in_ad)

    def _walk_dir(self, root, in_dl, in_ad):
        stack = [root]
        while stack:
            if self.stop.is_set():
                return
            d = stack.pop()
            try:
                entries = list(os.scandir(d))
            except OSError:
                continue
            for e in entries:
                try:
                    st = e.stat(follow_symlinks=False)
                    attrs = getattr(st, "st_file_attributes", 0)
                    if e.is_dir(follow_symlinks=False):
                        if attrs & REPARSE or (in_ad and attrs & SYSTEM):
                            continue
                        n = e.name.lower()
                        if n == ".git" or os.path.normcase(e.path) in self.junk_paths:
                            continue
                        if is_excluded(e.path):
                            continue
                        if n in DEV_DIRS:
                            if n == "__pycache__":
                                self._dev_dir(e.path, d, n, in_dl, in_ad)
                            elif not in_ad:          # inside AppData these belong to apps
                                self._dev_dir(e.path, d, n, in_dl, in_ad)
                        else:
                            stack.append(e.path)
                    else:
                        if e.is_symlink() or attrs & CLOUD_ONLY or (in_ad and attrs & SYSTEM):
                            continue
                        self._file(e.path, st, in_dl, in_ad)
                except OSError:
                    continue
                self.seen += 1
                if self.seen % 500 == 0:
                    self.q.put(("progress", f"Scanning... {self.seen:,} entries  ({d})"))

    def _dev_dir(self, path, parent, name, in_dl, in_ad):
        if contains_excluded(path):      # the user protects something inside it
            return
        size, newest = dir_stats(path, self.stop)
        if size < LISTING_MIN:
            return
        if name == "__pycache__":
            if newest < self.cutoff:
                self.q.put(("item", Item(path, size, newest, "Python cache",
                                         "Python bytecode cache (regenerated automatically)",
                                         "safe", True, False, in_dl, in_appdata=in_ad)))
            return
        project_last = 0.0
        try:
            for e in os.scandir(parent):
                if e.name.lower() in DEV_DIRS:
                    continue
                try:
                    s = e.stat(follow_symlinks=False)
                    project_last = max(project_last, s.st_mtime, s.st_atime)
                except OSError:
                    pass
        except OSError:
            pass
        if project_last == 0.0:
            project_last = os.stat(path).st_mtime
        if project_last < self.cutoff:
            age = (self.now - project_last) / DAY
            self.q.put(("item", Item(path, size, project_last, "Dev dependencies",
                                     f"Reinstallable dependencies; project untouched {int(age)} days",
                                     "review", True, False, in_dl, in_appdata=in_ad)))

    def _file(self, path, st, in_dl, in_ad):
        last = max(st.st_mtime, st.st_atime)
        if last >= self.cutoff:                       # not older than the chosen days
            return
        size = st.st_size
        name = os.path.basename(path).lower()
        if name.startswith(NEVER_FLAG):
            return
        age = int((self.now - last) / DAY)
        ext = os.path.splitext(name)[1]

        def emit(cat, reason, risk):
            if in_ad:
                reason += "  (app data - make sure the app no longer needs it)"
            self.q.put(("item", Item(path, size, last, cat, reason, risk,
                                     False, False, in_dl, in_appdata=in_ad)))

        if in_dl and ext in INSTALLER_EXT and size >= LISTING_MIN:
            emit("Old installer", f"Installer in Downloads, unused {age} days", "safe")
        elif in_dl and ext in ARCHIVE_EXT and size >= LISTING_MIN:
            emit("Old archive", f"Archive in Downloads, unused {age} days", "review")
        elif size >= self.min_size:
            if size >= LARGE_FILE:
                emit("Large & unused", f"{human(size)} and unused for {age} days", "review")
            else:
                emit("Old file", f"Not used for {age} days", "review")


# ------------------------------------------------------- smart selection ----

def smart_pick(it, old_days):
    """True when an item is a good candidate for automatic removal."""
    if it.system and not it.contents_only:      # Windows.old is always a manual decision
        return False
    if it.risk == "safe":
        return True
    if it.in_downloads and it.age_days >= old_days:
        return True
    if it.category == "Dev dependencies" and not it.in_appdata and it.age_days >= 180:
        return True
    return False

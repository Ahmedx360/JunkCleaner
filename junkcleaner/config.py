"""Constants and rule tables shared by every module.

Nothing in here touches the filesystem beyond reading environment variables at
import time, so it is safe to import from tests on any platform.
"""
from __future__ import annotations

import os
from dataclasses import dataclass

MB = 1024 * 1024
DAY = 86400
REPARSE = 0x400          # junctions, symlinks, OneDrive placeholders
HIDDEN_SYSTEM = 0x2 | 0x4
SYSTEM = 0x4
CLOUD_ONLY = 0x1000 | 0x40000 | 0x400000   # offline / OneDrive "online-only" files
HOME = os.path.abspath(os.environ.get("CLEANER_HOME") or os.path.expanduser("~"))

# ---------------------------------------------------------------- rules ----

# (path relative to profile, category, reason, risk). Contents are removed,
# the folder itself is kept. "*" wildcards are allowed.
JUNK = [
    ("AppData/Local/Temp", "Temp files", "Temporary files", "safe"),
    ("AppData/Local/CrashDumps", "Temp files", "Application crash dumps", "safe"),
    ("AppData/Local/Microsoft/Windows/WER", "Temp files", "Windows error reports", "safe"),
    ("AppData/Local/Microsoft/Windows/INetCache", "Cache", "Internet cache", "safe"),
    ("AppData/Local/D3DSCache", "Cache", "Shader cache (rebuilt automatically)", "safe"),
    ("AppData/Local/Google/Chrome/User Data/*/Cache", "Browser cache", "Chrome cache", "safe"),
    ("AppData/Local/Google/Chrome/User Data/*/Code Cache", "Browser cache", "Chrome code cache", "safe"),
    ("AppData/Local/Microsoft/Edge/User Data/*/Cache", "Browser cache", "Edge cache", "safe"),
    ("AppData/Local/Microsoft/Edge/User Data/*/Code Cache", "Browser cache", "Edge code cache", "safe"),
    ("AppData/Local/Mozilla/Firefox/Profiles/*/cache2", "Browser cache", "Firefox cache", "safe"),
    ("AppData/Local/pip/Cache", "Dev cache", "pip download cache", "safe"),
    ("AppData/Local/npm-cache", "Dev cache", "npm download cache", "safe"),
    (".gradle/caches", "Dev cache", "Gradle cache (re-downloaded when needed)", "review"),
    (".nuget/packages", "Dev cache", "NuGet package cache (re-downloaded when needed)", "review"),
    (".m2/repository", "Dev cache", "Maven repository (re-downloaded when needed)", "review"),
]

INSTALLER_EXT = {".exe", ".msi", ".msix", ".iso"}
ARCHIVE_EXT = {".zip", ".7z", ".rar", ".tar", ".gz"}
DEV_DIRS = {"node_modules", "__pycache__", ".venv", "venv"}
LARGE_FILE = 200 * MB    # old files at least this big are labelled "Large & unused"
LISTING_MIN = 1 * MB     # junk folders / dev dirs / installers smaller than this are ignored
NEVER_FLAG = ("ntuser", "usrclass")   # registry hives: never listed


def _norm(rel):
    return os.path.normcase(os.path.join(*rel.split("/"))) if rel else ""


PROTECTED = {_norm(x) for x in (
    "", "AppData", "AppData/Local", "AppData/Roaming",
    "AppData/LocalLow", "Documents", "Desktop", "Downloads", "Pictures", "Videos", "Music")}

# ------------------------------------------------------ admin / system ----
# Opt-in locations outside the user profile. Only the exact folders returned by
# system_rules() can ever be deleted in admin mode (see deletion.check_deletable).


@dataclass(frozen=True)
class SysRule:
    path: str
    category: str
    reason: str
    risk: str                 # "safe" | "review"
    contents_only: bool       # True: empty the folder, keep it. False: remove the folder itself
    services: tuple = ()      # Windows services stopped while deleting, restarted afterwards


def system_rules():
    """The only system locations admin mode may touch (resolved at call time)."""
    win = os.environ.get("SystemRoot") or os.environ.get("WINDIR") or r"C:\Windows"
    drive = os.environ.get("SystemDrive") or os.path.splitdrive(win)[0] or "C:"
    return [
        SysRule(os.path.join(win, "Temp"), "System temp", "Windows temp files",
                "safe", True),
        SysRule(os.path.join(win, "SoftwareDistribution", "Download"), "Windows Update",
                "Downloaded update files (re-downloaded when needed)", "safe", True,
                services=("wuauserv", "bits")),
        SysRule(os.path.join(drive + os.sep, "Windows.old"), "Windows.old",
                "Previous Windows installation - deleting it removes the option to roll back",
                "review", False),
    ]

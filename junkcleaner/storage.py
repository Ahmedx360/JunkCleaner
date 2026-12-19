"""Read-only whole-drive storage analysis: bucket paths into named categories,
count sizes/entries and report progress. It never changes or deletes files."""
from __future__ import annotations

import ctypes
import os
import shutil
import threading

from .config import CLOUD_ONLY, HOME, REPARSE

STORAGE_COLORS = {
    "Windows / system": "#527fc1",
    "Installed apps": "#39966d",
    "User files": "#c28b3c",
    "App data": "#8b6ac8",
    "Shared app data": "#c56b70",
    "Recycle Bin": "#4d9ca5",
    "System reserved": "#7b8794",
    "Other": "#a77a56",
    "Unscanned / reserved": "#626b75",
}

STORAGE_DESCRIPTIONS = {
    "Windows / system": "Windows installation files, built-in components and the Windows.old folder.",
    "Installed apps": "Programs installed under Program Files folders.",
    "User files": "Files in Windows user profiles, excluding AppData.",
    "App data": "Per-user application settings, caches, databases and other AppData content.",
    "Shared app data": "Shared application data stored in ProgramData.",
    "Recycle Bin": "Items currently held in the drive's Recycle Bin.",
    "System reserved": "System Volume Information, recovery data and paging/hibernation files.",
    "Other": "Files and folders that do not match one of the named Windows locations.",
    "Unscanned / reserved": "The difference between Windows-reported used space and readable file sizes. It can include protected files, filesystem metadata and reserved space.",
}


def storage_drives():
    """Return mounted local fixed/removable drive roots on Windows."""
    if os.name != "nt":
        return []
    try:
        mask = ctypes.windll.kernel32.GetLogicalDrives()
        roots = []
        for index in range(26):
            if not mask & (1 << index):
                continue
            root = f"{chr(65 + index)}:\\"
            drive_type = ctypes.windll.kernel32.GetDriveTypeW(root)
            if drive_type in (2, 3, 6):  # removable, fixed, RAM disk
                roots.append(root)
        return roots
    except Exception:
        return []


def storage_bucket(path, drive_root):
    """Return (display category, Explorer folder) for one path on a drive."""
    try:
        relative = os.path.relpath(path, drive_root)
    except ValueError:
        relative = os.path.basename(path)
    parts = [part for part in relative.replace("\\", "/").split("/") if part and part != "."]
    if not parts:
        return "System reserved", drive_root

    first = parts[0].casefold()
    leaf = parts[-1].casefold()
    if first in ("windows", "windows.old", "$winreagent"):
        return "Windows / system", os.path.join(drive_root, parts[0])
    if first in ("program files", "program files (x86)", "program files (arm)"):
        return "Installed apps", os.path.join(drive_root, parts[0])
    if first == "programdata":
        return "Shared app data", os.path.join(drive_root, parts[0])
    if first == "$recycle.bin":
        return "Recycle Bin", os.path.join(drive_root, parts[0])
    if first == "system volume information" or first in ("recovery", "config.msi", "boot"):
        return "System reserved", os.path.join(drive_root, parts[0])
    if leaf in ("pagefile.sys", "hiberfil.sys", "swapfile.sys", "memory.dmp"):
        return "System reserved", drive_root
    if first == "users":
        appdata_at = next((i for i, part in enumerate(parts) if part.casefold() == "appdata"), None)
        if appdata_at is not None:
            return "App data", os.path.join(drive_root, *parts[:appdata_at + 1])
        return "User files", os.path.join(drive_root, parts[0])
    return "Other", os.path.join(drive_root, parts[0])


def current_user_appdata_path(drive_root):
    """Resolve the running user's real AppData directory on the selected drive."""
    drive_key = os.path.normcase(os.path.splitdrive(os.path.abspath(drive_root))[0])
    candidates = []
    for variable in ("LOCALAPPDATA", "APPDATA"):
        value = os.environ.get(variable)
        if value:
            candidates.append(os.path.dirname(os.path.abspath(value)))
    candidates.append(os.path.join(HOME, "AppData"))

    seen = set()
    for candidate in candidates:
        candidate = os.path.abspath(candidate)
        key = os.path.normcase(candidate)
        if key in seen:
            continue
        seen.add(key)
        candidate_drive = os.path.normcase(os.path.splitdrive(candidate)[0])
        if candidate_drive == drive_key and os.path.isdir(candidate):
            return candidate
    return None


class StorageScanner(threading.Thread):
    """Read-only whole-drive size scan. It never follows links or deletes files."""

    def __init__(self, q, drive, stop):
        super().__init__(daemon=True)
        self.q, self.drive, self.stop = q, drive, stop
        self.seen = 0
        self.skipped = 0
        self.appdata_path = current_user_appdata_path(drive)

    def run(self):
        try:
            result = self._scan()
        except Exception as exc:
            self.q.put(("storage_error", str(exc)))
        else:
            self.q.put(("storage_done", result))

    def _scan(self):
        usage = shutil.disk_usage(self.drive)
        buckets = {}
        stack = [self.drive]
        while stack and not self.stop.is_set():
            directory = stack.pop()
            try:
                with os.scandir(directory) as entries:
                    for entry in entries:
                        if self.stop.is_set():
                            break
                        try:
                            st = entry.stat(follow_symlinks=False)
                            attrs = getattr(st, "st_file_attributes", 0)
                            if entry.is_symlink() or attrs & REPARSE:
                                self.skipped += 1
                                continue
                            if attrs & CLOUD_ONLY:
                                self.skipped += 1
                                continue

                            category, location = storage_bucket(entry.path, self.drive)
                            bucket = buckets.setdefault(category, {
                                "name": category, "size": 0, "files": 0, "folders": 0,
                                "path": location, "description": STORAGE_DESCRIPTIONS[category],
                            })
                            # The "App data" size aggregates profiles, but navigation should
                            # open the account running JunkCleaner, not Public/Default.
                            if category == "App data" and self.appdata_path:
                                bucket["path"] = self.appdata_path
                            if entry.is_dir(follow_symlinks=False):
                                bucket["folders"] += 1
                                stack.append(entry.path)
                            else:
                                bucket["files"] += 1
                                bucket["size"] += max(0, int(st.st_size))
                        except OSError:
                            self.skipped += 1
                        self.seen += 1
                        if self.seen % 3000 == 0:
                            self.q.put(("storage_progress",
                                        f"Scanning {self.drive} — {self.seen:,} entries checked, "
                                        f"{self.skipped:,} skipped…"))
            except OSError:
                self.skipped += 1

        scanned = sum(item["size"] for item in buckets.values())
        used = max(0, int(usage.total - usage.free))
        remainder = max(0, used - scanned)
        if remainder:
            buckets["Unscanned / reserved"] = {
                "name": "Unscanned / reserved", "size": remainder, "files": 0, "folders": 0,
                "path": self.drive, "description": STORAGE_DESCRIPTIONS["Unscanned / reserved"],
            }

        categories = sorted(buckets.values(), key=lambda item: item["size"], reverse=True)
        return {
            "drive": self.drive, "total": int(usage.total), "used": used,
            "free": int(usage.free), "scanned": scanned, "categories": categories,
            "skipped": self.skipped, "entries": self.seen, "partial": self.stop.is_set(),
        }

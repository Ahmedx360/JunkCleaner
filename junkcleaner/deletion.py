"""Deletion engine: Recycle Bin moves, permanent removal, cache purging with
age cutoffs, and the safety gate (check_deletable) every item passes first."""
from __future__ import annotations

import ctypes
import os
import shutil
import stat
import sys
import time
from ctypes import wintypes

from .config import (DAY, HOME, LISTING_MIN, PROTECTED, REPARSE, system_rules)
from .exclusions import contains_excluded, is_excluded
from .scanner import dir_stats
from .system import (_is_reparse, _run_quiet, _services_stopped, is_admin,
                     known_folders)

_FIELDS = [
    ("hwnd", wintypes.HWND), ("wFunc", wintypes.UINT),
    ("pFrom", wintypes.LPCWSTR), ("pTo", wintypes.LPCWSTR),
    ("fFlags", ctypes.c_ushort), ("fAnyOperationsAborted", wintypes.BOOL),
    ("hNameMappings", ctypes.c_void_p), ("lpszProgressTitle", wintypes.LPCWSTR),
]


class _ShOp(ctypes.Structure):
    _fields_ = _FIELDS


if ctypes.sizeof(ctypes.c_void_p) == 4:
    class _ShOp(ctypes.Structure):  # noqa: F811
        _pack_ = 1
        _fields_ = _FIELDS


def recycle(paths):
    """Move paths to the Recycle Bin. Returns True on success."""
    op = _ShOp()
    op.hwnd = None
    op.wFunc = 3                       # FO_DELETE
    op.pFrom = "\0".join(os.path.abspath(p) for p in paths) + "\0\0"
    op.pTo = None
    op.fFlags = 0x40 | 0x10 | 0x400 | 0x4   # ALLOWUNDO|NOCONFIRM|NOERRORUI|SILENT
    res = ctypes.windll.shell32.SHFileOperationW(ctypes.byref(op))
    return res == 0 and not op.fAnyOperationsAborted


def _on_rm_error(func, path, _exc):
    try:
        os.chmod(path, stat.S_IWRITE)
        func(path)
    except OSError:
        pass


def _rmtree(path):
    if sys.version_info >= (3, 12):
        shutil.rmtree(path, onexc=_on_rm_error)
    else:
        shutil.rmtree(path, onerror=_on_rm_error)


def _remove_path(path):
    if os.path.islink(path) or (getattr(os.lstat(path), "st_file_attributes", 0) & REPARSE):
        try:
            os.rmdir(path)
        except OSError:
            os.remove(path)
    elif os.path.isdir(path):
        _rmtree(path)
        if os.path.exists(path):
            raise OSError("some files are in use")
    else:
        try:
            os.remove(path)
        except PermissionError:
            os.chmod(path, stat.S_IWRITE)
            os.remove(path)


def _purge_contents(path, cutoff=None):
    """Delete everything inside a folder (or, with cutoff, only what was last used
    before it), skipping what is locked. Returns the number of failures."""
    failed = 0
    try:
        children = list(os.scandir(path))
    except OSError:
        return 1
    for e in children:
        try:
            if is_excluded(e.path):
                continue
            if contains_excluded(e.path):         # keep it, clean around the protected part
                failed += _purge_contents(e.path, cutoff)
                continue
            if cutoff is None:
                _remove_path(e.path)
                continue
            st = e.stat(follow_symlinks=False)
            is_real_dir = (e.is_dir(follow_symlinks=False)
                           and not getattr(st, "st_file_attributes", 0) & REPARSE)
            if is_real_dir:
                failed += _purge_contents(e.path, cutoff)
                if st.st_mtime < cutoff:
                    try:
                        os.rmdir(e.path)          # only succeeds when now empty
                    except OSError:
                        pass
            elif max(st.st_mtime, st.st_atime) < cutoff:
                _remove_path(e.path)
        except OSError:
            failed += 1
    return failed


def _force_delete_tree(path):
    """Delete a folder protected by system ACLs (Windows.old): take ownership,
    grant Administrators full control, then remove it. Never follows junctions."""
    _run_quiet(["takeown", "/F", path, "/R", "/D", "Y"])
    _run_quiet(["icacls", path, "/grant", "*S-1-5-32-544:F", "/T", "/C", "/Q"])
    _rmtree(path)
    if os.path.exists(path):
        raise OSError("some files are in use or protected")


def _check_system(it):
    """Admin-mode gate: elevated + exactly one of the allowed system folders."""
    if not is_admin():
        raise ValueError("administrator rights are required")
    p = os.path.normcase(os.path.abspath(it.path))
    for rule in system_rules():
        if os.path.normcase(os.path.abspath(rule.path)) == p:
            if it.contents_only != rule.contents_only:
                raise ValueError("does not match the allowed system rule")
            if _is_reparse(it.path):
                raise ValueError("is a link or junction")
            return rule
    raise ValueError("not an allowed system location")


def check_deletable(it):
    """Raise ValueError when an item must not be deleted. Returns the matching
    SysRule for an approved system location, otherwise None."""
    if is_excluded(it.path):
        raise ValueError("excluded folder")
    if not it.contents_only and contains_excluded(it.path):
        raise ValueError("contains an excluded folder")
    if it.system:
        return _check_system(it)
    p = os.path.normcase(os.path.abspath(it.path))
    home = os.path.normcase(HOME)
    roots = [home] + [os.path.normcase(os.path.abspath(x)) for _, x in known_folders()]
    if not it.contents_only and p in roots:
        raise ValueError("protected folder")
    base = next((r for r in roots if p.startswith(r + os.sep)), None)
    if base is None:
        raise ValueError("outside your user folders")
    if not it.contents_only and base == home and p[len(home) + 1:] in PROTECTED:
        raise ValueError("protected folder")


def run_delete(items, permanent, q):
    """Delete items, reporting to queue q. Returns via ('deleted', (...))."""
    done, errors, freed = [], [], 0
    to_recycle = []
    total = len(items)

    for i, it in enumerate(items, 1):
        q.put(("progress", f"Deleting {i}/{total}…"))
        try:
            rule = check_deletable(it)          # SysRule for admin-mode items, else None
            if not os.path.lexists(it.path):
                done.append(it)
                continue
            # services come from the approved rule, never from the item itself
            with _services_stopped(rule.services if rule else ()):
                if it.contents_only:
                    before = it.size
                    cutoff = time.time() - it.min_age_days * DAY if it.min_age_days else None
                    failed = _purge_contents(it.path, cutoff)
                    after, _ = dir_stats(it.path, cutoff=cutoff)
                    freed += max(0, before - after)
                    it.size = after
                    if after < LISTING_MIN:
                        done.append(it)
                    if failed:
                        errors.append(f"{it.path}: {failed} item(s) in use were skipped")
                elif rule:                      # system folder: permanent, ACLs may block
                    _force_delete_tree(it.path)
                    freed += it.size
                    done.append(it)
                elif permanent:
                    _remove_path(it.path)
                    freed += it.size
                    done.append(it)
                else:
                    to_recycle.append(it)
        except Exception as exc:
            errors.append(f"{it.path}: {exc}")

    for start in range(0, len(to_recycle), 25):
        chunk = to_recycle[start:start + 25]
        q.put(("progress", f"Moving to Recycle Bin… {start}/{len(to_recycle)}"))
        recycle([c.path for c in chunk])
        for it in chunk:
            if os.path.lexists(it.path):          # batch failed for this one: retry alone
                recycle([it.path])
            if os.path.lexists(it.path):
                errors.append(f"{it.path}: could not be moved to the Recycle Bin")
            else:
                freed += it.size
                done.append(it)

    q.put(("deleted", (done, freed, errors)))

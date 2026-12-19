"""Folders the user asked us to leave alone. Anything inside them is never
scanned, listed or deleted, and nothing that contains one is deleted either.

The active exclusion list is a module-level tuple replaced as a whole, which
makes it safe to read from scanner threads while the GUI updates it.
"""
from __future__ import annotations

import json
import os

from .config import HOME

_EXCLUDED = ()      # normalised folder keys, replaced as a whole (thread safe)


def _key(path):
    p = os.path.normcase(os.path.abspath(path))
    return p if len(p) <= 3 else p.rstrip("\\/")


def _prefix(key):
    return key if key.endswith(os.sep) else key + os.sep


def set_exclusions(paths):
    """Activate the given folders as exclusions."""
    global _EXCLUDED
    _EXCLUDED = tuple(dict.fromkeys(_key(p) for p in paths if p))


def is_excluded(path):
    """True when path is an excluded folder or lives inside one."""
    if not _EXCLUDED:
        return False
    k = _key(path)
    return any(k == e or k.startswith(_prefix(e)) for e in _EXCLUDED)


def contains_excluded(path):
    """True when path is, or has inside it, an excluded folder."""
    if not _EXCLUDED:
        return False
    k = _key(path)
    return any(e == k or e.startswith(_prefix(k)) for e in _EXCLUDED)


def exclusions_file():
    return (os.environ.get("CLEANER_EXCLUDE_FILE")
            or os.path.join(os.environ.get("APPDATA") or HOME, "JunkCleaner", "excluded_folders.json"))


def load_exclusions():
    try:
        with open(exclusions_file(), encoding="utf-8") as f:
            data = json.load(f)
        return [p for p in data if isinstance(p, str) and p]
    except (OSError, ValueError, TypeError):
        return []


def save_exclusions(paths):
    """Returns True when the list could be written."""
    try:
        f = exclusions_file()
        os.makedirs(os.path.dirname(f), exist_ok=True)
        with open(f, "w", encoding="utf-8") as fh:
            json.dump(list(paths), fh, indent=2, ensure_ascii=False)
        return True
    except OSError:
        return False

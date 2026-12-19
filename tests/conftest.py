"""Shared test setup.

CLEANER_HOME and CLEANER_EXCLUDE_FILE are set BEFORE any junkcleaner module is
imported, because config.HOME is computed at import time. This gives every test
a deterministic, empty user profile on a temp drive and keeps the real
%APPDATA% out of the tests. known_folders() also returns () when CLEANER_HOME
is set, so check_deletable only ever sees the fake home directory.
"""
from __future__ import annotations

import os
import shutil
import sys
import tempfile

_TMP = tempfile.mkdtemp(prefix="junkcleaner-test-")
os.environ["CLEANER_HOME"] = _TMP
os.environ["CLEANER_EXCLUDE_FILE"] = os.path.join(_TMP, "excluded_folders.json")
# make sure the repo root (which contains the junkcleaner package) is importable
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import pytest  # noqa: E402

from junkcleaner.config import HOME  # noqa: E402
from junkcleaner.exclusions import set_exclusions  # noqa: E402


@pytest.fixture(autouse=True)
def clean_state():
    """Reset exclusions and the fake home directory around every test."""
    set_exclusions([])
    if os.path.isdir(HOME):
        shutil.rmtree(HOME, ignore_errors=True)
    os.makedirs(HOME, exist_ok=True)
    yield
    set_exclusions([])


@pytest.fixture()
def make_item():
    """Factory for scanner.Item objects with sensible defaults."""
    from junkcleaner.scanner import Item

    def _make(**kwargs):
        base = dict(path=os.path.join(HOME, "Documents", "file.bin"), size=1024,
                    last_used=0.0, category="Old file", reason="test", risk="review")
        base.update(kwargs)
        return Item(**base)

    return _make


@pytest.fixture()
def home_tree():
    """A small fake profile tree: Documents with old/new files and a subdir."""
    docs = os.path.join(HOME, "Documents")
    os.makedirs(docs, exist_ok=True)
    old = os.path.join(docs, "old.txt")
    new = os.path.join(docs, "new.txt")
    with open(old, "w") as f:
        f.write("x" * 100)
    with open(new, "w") as f:
        f.write("y" * 200)
    old_ts = 400 * 86400          # ~400 days ago (relative to epoch is fine; we set mtime directly)
    os.utime(old, (old_ts, old_ts))
    return docs

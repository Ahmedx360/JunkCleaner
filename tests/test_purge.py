"""Cache purging: age cutoffs, exclusion protection and failure counting."""
from __future__ import annotations

import os
import time

from junkcleaner.config import DAY
from junkcleaner.deletion import _purge_contents
from junkcleaner.exclusions import set_exclusions


def _touch(path, days_ago):
    ts = time.time() - days_ago * DAY
    os.utime(path, (ts, ts))


def test_purge_without_cutoff_removes_everything(tmp_path):
    d = tmp_path / "cache"
    d.mkdir()
    (d / "a.txt").write_text("a")
    (d / "b.txt").write_text("b")
    failed = _purge_contents(str(d))
    assert failed == 0
    assert list(d.iterdir()) == []


def test_purge_with_cutoff_keeps_recent_files(tmp_path):
    d = tmp_path / "cache"
    d.mkdir()
    old_file = d / "old.txt"
    new_file = d / "new.txt"
    old_file.write_text("x")
    new_file.write_text("y")
    _touch(str(old_file), 400)          # unused for ~400 days
    cutoff = time.time() - 200 * DAY    # only remove things older than 200 days

    failed = _purge_contents(str(d), cutoff=cutoff)

    assert failed == 0
    assert not old_file.exists()        # gone
    assert new_file.exists()            # kept


def test_purge_recurses_into_subdirectories(tmp_path):
    d = tmp_path / "cache"
    sub = d / "sub"
    sub.mkdir(parents=True)
    (d / "old.txt").write_text("x")
    _touch(str(d / "old.txt"), 400)
    (sub / "old2.txt").write_text("y")
    _touch(str(sub / "old2.txt"), 400)

    failed = _purge_contents(str(d), cutoff=time.time() - 200 * DAY)

    assert failed == 0
    assert not (d / "old.txt").exists()
    assert not sub.exists() or list(sub.iterdir()) == []


def test_purge_skips_excluded_folder(tmp_path):
    d = tmp_path / "cache"
    d.mkdir()
    keep = d / "keep-me"
    keep.mkdir()
    (keep / "important.txt").write_text("data")
    (d / "junk.txt").write_text("x")

    set_exclusions([str(keep)])
    failed = _purge_contents(str(d))          # no cutoff: everything except exclusions

    assert failed == 0
    assert (keep / "important.txt").exists()  # protected part survived
    assert not (d / "junk.txt").exists()


def test_purge_cleans_around_excluded_parent(tmp_path):
    d = tmp_path / "cache"
    inner = d / "protected"
    inner.mkdir(parents=True)
    (inner / "file.txt").write_text("data")
    (d / "loose.txt").write_text("x")

    set_exclusions([str(inner)])
    failed = _purge_contents(str(d))          # parent of an excluded folder

    assert failed == 0
    assert (inner / "file.txt").exists()      # recursion kept the protected subtree
    assert not (d / "loose.txt").exists()


def test_purge_missing_folder_counts_as_failure(tmp_path):
    assert _purge_contents(str(tmp_path / "nope")) == 1

"""Exclusion list behaviour: activation, containment checks and persistence."""
from __future__ import annotations

import os

from junkcleaner.config import HOME
from junkcleaner.exclusions import (contains_excluded, is_excluded, load_exclusions,
                                    save_exclusions, set_exclusions)


def test_nothing_excluded_by_default():
    assert not is_excluded(HOME)
    assert not contains_excluded(HOME)


def test_set_and_is_excluded(tmp_path):
    target = str(tmp_path / "keep-me")
    os.makedirs(target)
    set_exclusions([target])
    assert is_excluded(target)
    assert is_excluded(os.path.join(target, "deep", "deeper"))   # inside an exclusion


def test_sibling_is_not_excluded(tmp_path):
    a = str(tmp_path / "a")
    b = str(tmp_path / "ab")          # prefix trap: "ab" must not match "a"
    os.makedirs(a)
    os.makedirs(b)
    set_exclusions([a])
    assert is_excluded(a)
    assert not is_excluded(b)


def test_contains_excluded(tmp_path):
    inner = str(tmp_path / "protected")
    os.makedirs(inner)
    set_exclusions([inner])
    assert contains_excluded(inner)
    assert contains_excluded(tmp_path)          # parent of an excluded folder
    assert not contains_excluded(os.path.join(inner, "child"))


def test_duplicates_are_deduplicated(tmp_path):
    target = str(tmp_path / "x")
    os.makedirs(target)
    set_exclusions([target, target])
    from junkcleaner import exclusions as ex
    assert len(ex._EXCLUDED) == 1


def test_save_load_roundtrip(tmp_path):
    paths = [str(tmp_path / "one"), str(tmp_path / "two")]
    for p in paths:
        os.makedirs(p, exist_ok=True)
    assert save_exclusions(paths) is True
    set_exclusions([])
    loaded = load_exclusions()
    # _key normalises case and trailing separators; compare the same way
    from junkcleaner.exclusions import _key
    assert [_key(p) for p in loaded] == [_key(p) for p in paths]


def test_load_missing_file_returns_empty():
    os.environ["CLEANER_EXCLUDE_FILE"] = os.path.join(HOME, "does-not-exist.json")
    try:
        assert load_exclusions() == []
    finally:
        os.environ["CLEANER_EXCLUDE_FILE"] = os.path.join(HOME, "excluded_folders.json")


def test_clearing_exclusions():
    set_exclusions([HOME])
    assert is_excluded(os.path.join(HOME, "anything"))
    set_exclusions([])
    assert not is_excluded(os.path.join(HOME, "anything"))

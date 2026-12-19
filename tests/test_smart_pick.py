"""Smart-select heuristics: which items are safe to tick automatically."""
from __future__ import annotations

import time

from junkcleaner.scanner import smart_pick


def make(**kwargs):
    from junkcleaner.scanner import Item
    base = dict(path="x", size=1, last_used=time.time(), category="Old file",
                reason="t", risk="review")
    base.update(kwargs)
    return Item(**base)


def test_safe_risk_is_always_picked():
    assert smart_pick(make(risk="safe"), 365) is True


def test_windows_old_never_auto_picked():
    # system item that removes the folder itself: always a manual decision,
    # even if it were somehow marked safe
    it = make(system=True, contents_only=False, risk="safe")
    assert smart_pick(it, 365) is False


def test_system_contents_only_can_be_picked_when_safe():
    it = make(system=True, contents_only=True, risk="safe")
    assert smart_pick(it, 365) is True


def test_old_downloads_item_is_picked():
    old = time.time() - 400 * 86400
    it = make(in_downloads=True, last_used=old, risk="review")
    assert smart_pick(it, 365) is True


def test_recent_download_is_not_picked():
    recent = time.time() - 10 * 86400
    it = make(in_downloads=True, last_used=recent, risk="review")
    assert smart_pick(it, 365) is False


def test_old_dev_dependencies_are_picked():
    old = time.time() - 200 * 86400
    it = make(category="Dev dependencies", last_used=old, in_appdata=False, risk="review")
    assert smart_pick(it, 365) is True


def test_recent_dev_dependencies_are_not_picked():
    recent = time.time() - 10 * 86400
    it = make(category="Dev dependencies", last_used=recent, in_appdata=False, risk="review")
    assert smart_pick(it, 365) is False


def test_dev_dependencies_in_appdata_are_not_picked():
    old = time.time() - 200 * 86400
    it = make(category="Dev dependencies", last_used=old, in_appdata=True, risk="review")
    assert smart_pick(it, 365) is False


def test_plain_old_file_is_not_picked():
    old = time.time() - 1000 * 86400
    it = make(last_used=old, risk="review", in_downloads=False)
    assert smart_pick(it, 365) is False

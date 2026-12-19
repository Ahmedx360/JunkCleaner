"""The safety gate: which items may be deleted, and why others are refused."""
from __future__ import annotations

import os

import pytest

from junkcleaner.config import HOME, SysRule
from junkcleaner.deletion import check_deletable
from junkcleaner.exclusions import set_exclusions


def test_file_under_home_is_deletable(make_item):
    it = make_item(path=os.path.join(HOME, "Documents", "old.txt"))
    assert check_deletable(it) is None


def test_protected_root_folder_refused(make_item):
    # the Documents folder itself may be emptied (contents_only) but not removed
    docs = os.path.join(HOME, "Documents")
    whole = make_item(path=docs, contents_only=False)
    with pytest.raises(ValueError, match="protected folder"):
        check_deletable(whole)
    emptied = make_item(path=docs, contents_only=True)
    assert check_deletable(emptied) is None


def test_appdata_root_refused(make_item):
    it = make_item(path=os.path.join(HOME, "AppData"), contents_only=False)
    with pytest.raises(ValueError, match="protected folder"):
        check_deletable(it)


def test_outside_user_folders_refused(make_item):
    drive = os.path.splitdrive(HOME)[0] + os.sep
    it = make_item(path=os.path.join(drive, "Windows", "Temp"), contents_only=False)
    with pytest.raises(ValueError, match="outside your user folders"):
        check_deletable(it)


def test_excluded_folder_refused(make_item, tmp_path):
    target = str(tmp_path / "keep")
    os.makedirs(target)
    set_exclusions([target])
    it = make_item(path=os.path.join(target, "file.txt"))
    with pytest.raises(ValueError, match="excluded folder"):
        check_deletable(it)


def test_folder_containing_exclusion_refused(make_item, tmp_path):
    inner = str(tmp_path / "protected")
    os.makedirs(inner)
    set_exclusions([inner])
    it = make_item(path=tmp_path, contents_only=False)   # parent of the exclusion
    with pytest.raises(ValueError, match="contains an excluded folder"):
        check_deletable(it)


# ---- admin-mode system items ------------------------------------------------

@pytest.fixture()
def fake_system(tmp_path, monkeypatch):
    """Point system_rules() at a temp directory and pretend we are elevated."""
    from junkcleaner import deletion

    sys_temp = str(tmp_path / "systemp")
    os.makedirs(sys_temp)
    rule = SysRule(sys_temp, "System temp", "fake windows temp", "safe", True)
    monkeypatch.setattr(deletion, "system_rules", lambda: [rule])
    monkeypatch.setattr(deletion, "is_admin", lambda: True)
    return rule


def test_system_item_approved(fake_system, make_item):
    it = make_item(path=fake_system.path, system=True, contents_only=True)
    assert check_deletable(it) is fake_system


def test_system_item_wrong_contents_mode_refused(fake_system, make_item):
    it = make_item(path=fake_system.path, system=True, contents_only=False)
    with pytest.raises(ValueError, match="does not match the allowed system rule"):
        check_deletable(it)


def test_unknown_system_location_refused(fake_system, make_item):
    it = make_item(path=os.path.join(HOME, "not-a-rule"), system=True, contents_only=True)
    with pytest.raises(ValueError, match="not an allowed system location"):
        check_deletable(it)


def test_system_item_without_admin_refused(make_item, monkeypatch):
    from junkcleaner import deletion

    monkeypatch.setattr(deletion, "is_admin", lambda: False)
    it = make_item(path=os.path.join(HOME, "x"), system=True, contents_only=True)
    with pytest.raises(ValueError, match="administrator rights"):
        check_deletable(it)

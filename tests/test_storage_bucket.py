"""Storage bucket classification: every path must land in the right category."""
from __future__ import annotations

import os

from junkcleaner.storage import storage_bucket


def bucket(path, drive="C:\\"):
    cat, location = storage_bucket(path, drive)
    return cat, os.path.normcase(location)


def test_windows_folder():
    assert bucket("C:\\Windows\\System32")[0] == "Windows / system"
    assert bucket("C:\\Windows.old")[0] == "Windows / system"


def test_program_files():
    assert bucket("C:\\Program Files\\SomeApp")[0] == "Installed apps"
    assert bucket("C:\\Program Files (x86)\\OldApp")[0] == "Installed apps"


def test_programdata():
    assert bucket("C:\\ProgramData\\Vendor")[0] == "Shared app data"


def test_recycle_bin():
    assert bucket("C:\\$Recycle.bin")[0] == "Recycle Bin"


def test_system_reserved_folders():
    assert bucket("C:\\System Volume Information")[0] == "System reserved"
    assert bucket("C:\\Recovery")[0] == "System reserved"
    assert bucket("C:\\Boot")[0] == "System reserved"


def test_page_files_are_system_reserved_at_drive_root():
    cat, location = storage_bucket("C:\\pagefile.sys", "C:\\")
    assert cat == "System reserved"
    assert os.path.normcase(location) == os.path.normcase("C:\\")


def test_user_profile_split():
    assert bucket("C:\\Users\\bob\\Documents")[0] == "User files"
    cat, location = storage_bucket("C:\\Users\\bob\\AppData\\Local\\Temp", "C:\\")
    assert cat == "App data"
    # navigation target is the AppData folder itself, not the deep path
    assert os.path.normcase(location) == os.path.normcase("C:\\Users\\bob\\AppData")


def test_other():
    assert bucket("C:\\Games\\Stuff")[0] == "Other"


def test_drive_root_itself():
    cat, location = storage_bucket("C:\\", "C:\\")
    assert cat == "System reserved"

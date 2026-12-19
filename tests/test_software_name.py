"""software_name(): best-guess vendor/folder labels shown in the results list."""
from __future__ import annotations

import os

from junkcleaner.config import HOME
from junkcleaner.scanner import software_name


def make(path, **kwargs):
    from junkcleaner.scanner import Item
    base = dict(path=path, size=1, last_used=0.0, category="c", reason="r", risk="review")
    base.update(kwargs)
    return Item(**base)


def test_system_item_is_windows():
    assert software_name(make(os.path.join(HOME, "x"), system=True)) == "Windows"


def test_appdata_special_folder():
    it = make(os.path.join(HOME, "AppData", "Local", "Temp"))
    assert software_name(it) == "Windows Temp"


def test_vendor_folder_uses_vendor_and_product():
    it = make(os.path.join(HOME, "AppData", "Local", "Google", "Chrome", "User Data", "Cache"))
    name = software_name(it)
    assert "google" in name.lower()
    assert "Chrome" in name


def test_plain_appdata_folder_uses_vendor_name():
    it = make(os.path.join(HOME, "AppData", "Roaming", "Notepad++"))
    assert software_name(it) == "Notepad++"


def test_dotfile_toolbox_folder_is_capitalised():
    it = make(os.path.join(HOME, ".gradle", "caches", "modules"))
    assert software_name(it) == "Gradle"


def test_documents_file_uses_parent_folder():
    docs = os.path.join(HOME, "Documents")
    it = make(os.path.join(docs, "report.pdf"), is_dir=False)
    assert software_name(it) == "Documents"


def test_outside_profile_falls_back_to_parent():
    drive = os.path.splitdrive(HOME)[0] + os.sep
    it = make(os.path.join(drive, "Windows", "Temp", "file.log"))
    # different tree: relpath starts with ".." -> parent folder name
    assert software_name(it) == "Temp"

"""Formatting helpers: human-readable sizes and Unicode-bold text."""
from __future__ import annotations

from junkcleaner.formatting import bold, human


def test_human_bytes():
    assert human(0) == "0 B"
    assert human(512) == "512 B"


def test_human_kilobytes_and_megabytes():
    assert human(1024) == "1.0 KB"
    assert human(1536) == "1.5 KB"
    assert human(10 * 1024 * 1024) == "10.0 MB"


def test_human_gigabytes_and_terabytes():
    assert human(3 * 1024 ** 3) == "3.0 GB"
    assert human(5 * 1024 ** 4) == "5.0 TB"     # TB is the last unit, never scaled


def test_bold_letters_and_digits():
    assert bold("A") == chr(0x1D400)          # 𝐀
    assert bold("a") == chr(0x1D41A)          # 𝚊
    assert bold("0") == chr(0x1D7CE)          # 𝟬
    assert bold("Abc123") == "".join(bold(c) for c in "Abc123")
    assert len(set(bold("abc"))) == 3         # every letter maps differently


def test_bold_leaves_other_characters_alone():
    text = "File-Name_2024.txt (copy)"
    out = bold(text)
    for ch in "-_.() ":
        assert ch in out
    assert "F" not in out                        # replaced by a math bold letter

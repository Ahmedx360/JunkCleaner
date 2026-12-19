"""Pure text-formatting helpers shared by the GUI and (indirectly) the scanner."""
from __future__ import annotations


def human(n):
    n = float(n)
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if n < 1024 or unit == "TB":
            return f"{n:.0f} {unit}" if unit == "B" else f"{n:.1f} {unit}"
        n /= 1024


def bold(text):
    """Treeview cells can't be styled individually, so use Unicode bold letters."""
    out = []
    for ch in text:
        o = ord(ch)
        if "A" <= ch <= "Z":
            out.append(chr(0x1D400 + o - 65))
        elif "a" <= ch <= "z":
            out.append(chr(0x1D41A + o - 97))
        elif "0" <= ch <= "9":
            out.append(chr(0x1D7CE + o - 48))
        else:
            out.append(ch)
    return "".join(out)

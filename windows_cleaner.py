"""
Windows Cleaner
===============
Scans Documents, Desktop, Pictures, Videos, Music, Downloads and AppData (plus any
other folder in your profile) for heavy or unused files and folders, shows them
in a list, and lets you decide what to delete.

Only items NOT used for MORE THAN the number of days you enter are listed.

* Manual mode : tick the rows you want and press "Delete selected".
* Smart mode  : "Smart select" ticks only what is very likely safe to remove
                (caches, temp files, old installers, stale Downloads, ...).
                "Smart clean" does the same and then asks for one confirmation.

Safety rules
* Documents / Desktop / Pictures / Videos / Music and everything found in AppData
  (except known caches/temp) are never auto-selected.
* Regular files go to the Recycle Bin (unless "Permanently delete" is ticked).
  Caches/temp folders only lose their files older than the chosen days, and
  permanently, because they are regenerated.
* Junctions / symlinks and cloud-only OneDrive placeholders are never followed.
* Folders you add under "Excluded folders..." are never scanned, listed or deleted
  (the list is saved between runs).

Administrator mode (opt-in)
* Tick "Include system locations (admin)" to also list C:\\Windows\\Temp, the Windows
  Update download cache and Windows.old. The app asks Windows for administrator
  rights (UAC) and restarts itself elevated; nothing outside the user profile is
  touched unless the box is ticked AND the app is running as administrator.
* Only those three exact folders are ever allowed; anything else outside your
  profile is still refused. System items are deleted permanently (no Recycle Bin).
* Windows.old is never auto-selected and needs its own confirmation.

This file is the GUI entry point; all core logic lives in the ``junkcleaner``
package next to it, so it can be imported and tested without a display.

Run:  python windows_cleaner.py      (Python 3.8+, Windows, no extra packages)
"""
from __future__ import annotations

import math
import os
import queue
import subprocess
import sys
import threading
import time

try:
    import tkinter as tk
    from tkinter import filedialog, font as tkfont, messagebox, ttk
except ImportError:  # lets the core logic be imported/tested without a GUI
    tk = None

from junkcleaner import __version__
from junkcleaner.config import HOME
from junkcleaner.exclusions import (_key, contains_excluded, is_excluded,
                                    load_exclusions, save_exclusions, set_exclusions)
from junkcleaner.formatting import bold, human
from junkcleaner.scanner import Scanner, software_name, smart_pick
from junkcleaner.deletion import run_delete
from junkcleaner.storage import STORAGE_COLORS, StorageScanner, storage_drives
from junkcleaner.system import is_admin, relaunch_as_admin

# ------------------------------------------------------------------- GUI ----

THEMES = {
    "light": dict(bg="#f0f0f0", fg="#1a1a1a", field="#ffffff", sel="#cce4ff", sel_fg="#000000",
                  head="#e1e1e1", border="#c8c8c8", safe="#1a7f37", review="#9a6700"),
    "dark": dict(bg="#1e1e1e", fg="#e6e6e6", field="#252526", sel="#094771", sel_fg="#ffffff",
                 head="#333337", border="#3c3c3c", safe="#4ec36b", review="#e3b341"),
}


def system_is_dark():
    """True when Windows is set to dark app mode."""
    try:
        import winreg
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER,
                            r"Software\Microsoft\Windows\CurrentVersion\Themes\Personalize") as k:
            return winreg.QueryValueEx(k, "AppsUseLightTheme")[0] == 0
    except Exception:
        return False


class CellTip:
    """Small popup showing the full text of a Treeview cell that is cut off."""

    def __init__(self, tree, plain):
        self.tree, self.plain = tree, plain      # plain(iid, col) -> full text
        self.win = self.label = None
        self.where = None
        self.job = None
        tree.bind("<Motion>", self._motion, add="+")
        tree.bind("<Leave>", lambda e: self.hide(), add="+")
        tree.bind("<ButtonPress>", lambda e: self.hide(), add="+")
        tree.bind("<MouseWheel>", lambda e: self.hide(), add="+")

    def colors(self, bg, fg, border):
        self.bg, self.fg, self.border = bg, fg, border

    def _motion(self, e):
        tree = self.tree
        if tree.identify_region(e.x, e.y) != "cell":
            return self.hide()
        iid, col = tree.identify_row(e.y), tree.identify_column(e.x)
        if not iid or col == "#1":
            return self.hide()
        if (iid, col) == self.where:
            return
        self.hide()
        self.where = (iid, col)
        self.job = tree.after(350, lambda: self._show(iid, col, e.x_root, e.y_root))

    def _show(self, iid, col, x, y):
        if self.where != (iid, col):
            return
        key = self.tree["columns"][int(col[1:]) - 1]
        text = self.plain(iid, key)
        font = tkfont.nametofont(ttk.Style(self.tree).lookup("Treeview", "font") or "TkDefaultFont")
        if not text or font.measure(text) + 12 <= int(self.tree.column(key, "width")):
            return                                 # fits, nothing is cut off
        self.win = tk.Toplevel(self.tree)
        self.win.wm_overrideredirect(True)
        self.win.attributes("-topmost", True)
        tk.Label(self.win, text=text, justify="left", wraplength=700, bg=self.bg, fg=self.fg,
                 relief="solid", bd=1, highlightbackground=self.border,
                 padx=6, pady=3).pack()
        self.win.wm_geometry(f"+{x + 14}+{y + 18}")

    def hide(self):
        self.where = None
        if self.job:
            self.tree.after_cancel(self.job)
            self.job = None
        if self.win:
            self.win.destroy()
            self.win = None


if tk is not None:

    class App(tk.Tk):
        COLS = [
            ("sel", "✓", 40, "center"), ("path", "Path", 380, "w"),
            ("app", "Software / Folder", 150, "w"),
            ("size", "Size", 80, "e"), ("last", "Last used", 95, "center"),
            ("cat", "Category", 120, "w"), ("why", "Why flagged", 300, "w"),
            ("risk", "Risk", 65, "center"),
        ]

        def __init__(self):
            super().__init__()
            base = "Windows Cleaner (Administrator)" if is_admin() else "Windows Cleaner"
            self.title(f"{base} v{__version__}")
            self.geometry("1250x700")
            self.q = queue.Queue()
            self.stop = threading.Event()
            self.items = {}
            self.checked = set()
            self.counter = 0
            self.busy = False
            self.storage_busy = False
            self.storage_result = None
            self.storage_segments = []
            self.storage_chart_geometry = None
            self.storage_selected_index = None
            self.storage_hover_index = None
            self.storage_tooltip = None
            self.storage_tooltip_label = None
            self.storage_stop = threading.Event()
            self.sort_state = ("size", True)
            self.dark = tk.BooleanVar(value=system_is_dark())
            self.exclusions = load_exclusions()
            set_exclusions(self.exclusions)
            # the elevated copy started by _restart_as_admin() comes back with --admin
            self.include_system = tk.BooleanVar(value=("--admin" in sys.argv and is_admin()))
            self._build()
            self._apply_theme()
            self.after(100, self._poll)

        def _apply_theme(self):
            t = THEMES["dark" if self.dark.get() else "light"]
            st = ttk.Style(self)
            st.theme_use("clam")
            self.configure(bg=t["bg"])
            st.configure(".", background=t["bg"], foreground=t["fg"], fieldbackground=t["field"],
                         bordercolor=t["border"], lightcolor=t["bg"], darkcolor=t["bg"],
                         troughcolor=t["bg"], focuscolor=t["bg"])
            st.configure("TButton", background=t["head"], foreground=t["fg"], padding=4)
            st.map("TButton", background=[("active", t["sel"]), ("disabled", t["bg"])],
                   foreground=[("disabled", t["border"])])
            st.configure("TCheckbutton", background=t["bg"], foreground=t["fg"])
            st.map("TCheckbutton", background=[("active", t["bg"])])
            st.configure("TSpinbox", fieldbackground=t["field"], foreground=t["fg"],
                         background=t["head"], arrowcolor=t["fg"])
            st.configure("TScrollbar", background=t["head"], arrowcolor=t["fg"], troughcolor=t["bg"])
            st.configure("Treeview", background=t["field"], fieldbackground=t["field"],
                         foreground=t["fg"], rowheight=22)
            st.map("Treeview", background=[("selected", t["sel"])],
                   foreground=[("selected", t["sel_fg"])])
            st.configure("Treeview.Heading", background=t["head"], foreground=t["fg"], relief="flat")
            st.configure("TNotebook", background=t["bg"], borderwidth=0)
            st.configure("TNotebook.Tab", background=t["head"], foreground=t["fg"], padding=(14, 7))
            st.map("TNotebook.Tab", background=[("selected", t["field"]), ("active", t["sel"])],
                   foreground=[("selected", t["fg"])])
            st.map("Treeview.Heading", background=[("active", t["sel"])])
            self.tree.tag_configure("safe", foreground=t["safe"])
            self.tree.tag_configure("review", foreground=t["review"])
            self.menu.configure(bg=t["field"], fg=t["fg"], activebackground=t["sel"],
                                activeforeground=t["sel_fg"])
            self.storage_menu.configure(bg=t["field"], fg=t["fg"], activebackground=t["sel"],
                                         activeforeground=t["sel_fg"])
            self.option_add("*TCombobox*Listbox.background", t["field"])
            self.tip.colors(t["head"], t["fg"], t["border"])
            self.storage_canvas.configure(bg=t["bg"])
            self._hide_storage_tooltip()
            self._render_storage_chart()

        # ---- layout
        def _build(self):
            self.tabs = ttk.Notebook(self)
            self.tabs.pack(fill="both", expand=True, padx=8, pady=(8, 0))
            cleaner_page = ttk.Frame(self.tabs)
            storage_page = ttk.Frame(self.tabs)
            self.tabs.add(cleaner_page, text="Junk cleaner")
            self.tabs.add(storage_page, text="Storage usage")

            top = ttk.Frame(cleaner_page, padding=8)
            top.pack(fill="x")
            ttk.Label(top, text="List files & folders NOT used for more than").pack(side="left")
            self.old_days = tk.IntVar(value=365)
            ttk.Spinbox(top, from_=1, to=36500, width=6, textvariable=self.old_days).pack(side="left", padx=4)
            ttk.Label(top, text="days     files at least").pack(side="left")
            self.min_mb = tk.IntVar(value=10)
            ttk.Spinbox(top, from_=1, to=100000, width=7, textvariable=self.min_mb).pack(side="left", padx=4)
            ttk.Label(top, text="MB").pack(side="left")
            self.scan_btn = ttk.Button(top, text="Scan", command=self.start_scan)
            self.scan_btn.pack(side="left", padx=12)
            self.stop_btn = ttk.Button(top, text="Stop", command=self.stop.set, state="disabled")
            self.stop_btn.pack(side="left")
            self.excl_btn = ttk.Button(top, text="Excluded folders…", command=self.manage_exclusions)
            self.excl_btn.pack(side="left", padx=12)
            ttk.Checkbutton(top, text="Include system locations (admin)",
                            variable=self.include_system,
                            command=self._on_system_toggle).pack(side="left")
            ttk.Checkbutton(top, text="Dark mode", variable=self.dark,
                            command=self._apply_theme).pack(side="right")

            mid = ttk.Frame(cleaner_page, padding=(8, 0))
            mid.pack(fill="both", expand=True)
            self.tree = ttk.Treeview(mid, columns=[c[0] for c in self.COLS],
                                     show="headings", selectmode="extended")
            for key, title, width, anchor in self.COLS:
                self.tree.heading(key, text=title, command=lambda k=key: self.sort_by(k))
                self.tree.column(key, width=width, anchor=anchor, stretch=(key in ("path", "why")))
            vs = ttk.Scrollbar(mid, orient="vertical", command=self.tree.yview)
            self.tree.configure(yscrollcommand=vs.set)
            self.tree.pack(side="left", fill="both", expand=True)
            vs.pack(side="right", fill="y")
            self.tree.tag_configure("safe", foreground="#1a7f37")
            self.tree.tag_configure("review", foreground="#9a6700")
            self.tree.bind("<Button-1>", self._on_click)
            self.tree.bind("<space>", self._on_space)
            self.tree.bind("<Double-1>", lambda e: self.open_location())
            self.tree.bind("<Button-3>", self._on_right_click)
            self.tip = CellTip(self.tree, self._cell_text)
            self.menu = tk.Menu(self, tearoff=0)
            self.menu.add_command(label="Show in Explorer", command=self.open_location)
            self.menu.add_command(label="Tick / untick", command=self._toggle_selected_rows)
            self.menu.add_command(label="Exclude this folder from scans", command=self.exclude_selected)

            bar = ttk.Frame(cleaner_page, padding=8)
            bar.pack(fill="x")
            ttk.Button(bar, text="Select all", command=lambda: self._set_all(True)).pack(side="left")
            ttk.Button(bar, text="Clear", command=lambda: self._set_all(False)).pack(side="left", padx=4)
            ttk.Button(bar, text="Smart select", command=self.smart_select).pack(side="left", padx=(12, 4))
            ttk.Button(bar, text="Smart clean…", command=self.smart_clean).pack(side="left")
            self.permanent = tk.BooleanVar(value=False)
            ttk.Checkbutton(bar, text="Permanently delete (skip Recycle Bin)",
                            variable=self.permanent).pack(side="left", padx=16)
            self.del_btn = ttk.Button(bar, text="Delete selected", command=self.delete_selected)
            self.del_btn.pack(side="right")
            self.sum_var = tk.StringVar(value="Nothing selected")
            ttk.Label(bar, textvariable=self.sum_var).pack(side="right", padx=16)

            storage_bar = ttk.Frame(storage_page, padding=10)
            storage_bar.pack(fill="x")
            ttk.Label(storage_bar, text="Drive").pack(side="left")
            drive_values = storage_drives()
            home_drive = os.path.splitdrive(HOME)[0] + os.sep
            if home_drive and home_drive not in drive_values:
                drive_values.insert(0, home_drive)
            if not drive_values:
                drive_values = [home_drive or "C:\\"]
            self.storage_drive = tk.StringVar(value=drive_values[0])
            self.drive_combo = ttk.Combobox(storage_bar, textvariable=self.storage_drive,
                                            values=drive_values, width=8, state="readonly")
            self.drive_combo.pack(side="left", padx=6)
            self.storage_scan_btn = ttk.Button(storage_bar, text="Analyze storage",
                                                command=self.start_storage_scan)
            self.storage_scan_btn.pack(side="left", padx=(6, 4))
            self.storage_stop_btn = ttk.Button(storage_bar, text="Stop", command=self.storage_stop.set,
                                                state="disabled")
            self.storage_stop_btn.pack(side="left")
            self.storage_status = tk.StringVar(value="Choose a drive and analyze it to see where its space is used.")
            ttk.Label(storage_bar, textvariable=self.storage_status).pack(side="left", padx=12)

            storage_body = ttk.Frame(storage_page, padding=12)
            storage_body.pack(fill="both", expand=True)
            self.storage_canvas = tk.Canvas(storage_body, width=420, height=390,
                                             highlightthickness=0, bd=0)
            self.storage_canvas.pack(side="left", padx=(0, 18), anchor="n")
            self.storage_canvas.bind("<Motion>", self._storage_canvas_motion)
            self.storage_canvas.bind("<Leave>", lambda _e: self._hide_storage_tooltip())
            self.storage_canvas.bind("<Button-3>", self._storage_chart_right_click)

            storage_details = ttk.Frame(storage_body)
            storage_details.pack(side="left", fill="both", expand=True)
            self.storage_summary = tk.StringVar(value="No storage analysis yet")
            ttk.Label(storage_details, textvariable=self.storage_summary,
                      font=("Segoe UI", 11, "bold")).pack(anchor="w", pady=(2, 8))
            self.storage_table = ttk.Treeview(
                storage_details, columns=("category", "size", "share", "files", "folders"),
                show="headings", selectmode="browse", height=13)
            for key, heading, width, anchor in (
                ("category", "Category", 190, "w"), ("size", "Size", 95, "e"),
                ("share", "Share", 65, "e"), ("files", "Files", 70, "e"),
                ("folders", "Folders", 75, "e"),
            ):
                self.storage_table.heading(key, text=heading)
                self.storage_table.column(key, width=width, anchor=anchor, stretch=(key == "category"))
            self.storage_table.pack(fill="both", expand=True)
            self.storage_table.bind("<<TreeviewSelect>>", self._storage_table_select)
            self.storage_table.bind("<Double-1>", lambda _e: self.open_storage_location())
            self.storage_table.bind("<Button-3>", self._storage_table_right_click)
            self.storage_hint = tk.StringVar(value="Hover over a pie slice for details. Right-click a slice or row to open its folder.")
            ttk.Label(storage_details, textvariable=self.storage_hint, wraplength=560,
                      justify="left").pack(anchor="w", pady=(8, 4))
            self.storage_note = tk.StringVar(value="The analysis is read-only. It never changes or deletes files.")
            ttk.Label(storage_details, textvariable=self.storage_note, wraplength=560,
                      justify="left").pack(anchor="w")

            self.storage_menu = tk.Menu(self, tearoff=0)
            self.storage_menu.add_command(label="Open location in File Explorer",
                                           command=self.open_storage_location)
            self.storage_menu.add_command(label="Copy folder path",
                                           command=self.copy_storage_location)

            self.status = tk.StringVar(value="Scans Documents, Desktop, Pictures, Videos, Music, Downloads and AppData. "
                                             "Green = safe to remove, amber = review first.")
            ttk.Label(self, textvariable=self.status, relief="sunken", anchor="w",
                      padding=4).pack(fill="x", side="bottom")

        # ---- admin mode
        def _on_system_toggle(self):
            if not self.include_system.get():
                return
            if is_admin():
                self.status.set("System locations (Windows Temp, Update cache, Windows.old) "
                                "will be included in the next scan.")
                return
            if messagebox.askyesno(
                    "Administrator rights needed",
                    "System locations (C:\\Windows\\Temp, the Windows Update download cache "
                    "and Windows.old) can only be cleaned as administrator.\n\n"
                    "Windows will ask for your permission, then this app restarts with "
                    "administrator rights. The current scan results will be lost.\n\n"
                    "Restart as administrator?", icon="warning"):
                if relaunch_as_admin():
                    self.destroy()                  # the elevated copy takes over
                    return
                messagebox.showwarning("Administrator rights not granted",
                                       "Windows did not grant administrator rights, so "
                                       "system locations stay excluded.")
            self.include_system.set(False)

        # ---- whole-drive storage analysis
        def start_storage_scan(self):
            if self.storage_busy:
                return
            drive = self.storage_drive.get().strip()
            if not drive or not os.path.isdir(drive):
                messagebox.showerror("Storage analysis", "The selected drive is not available.")
                return
            self.storage_stop.clear()
            self._set_storage_busy(True)
            self.storage_status.set(f"Scanning {drive}…")
            self.storage_summary.set("Reading directory entries. This can take a while on large drives.")
            StorageScanner(self.q, drive, self.storage_stop).start()

        def _set_storage_busy(self, busy):
            self.storage_busy = busy
            self.storage_scan_btn.config(state="disabled" if busy else "normal")
            self.storage_stop_btn.config(state="normal" if busy else "disabled")
            self.drive_combo.config(state="disabled" if busy else "readonly")

        def _storage_scan_done(self, result):
            self._set_storage_busy(False)
            self.storage_result = result
            used_pct = (100.0 * result["used"] / result["total"]) if result["total"] else 0.0
            self.storage_summary.set(
                f'{result["drive"]}  •  {human(result["used"])} used of {human(result["total"])} '
                f'({used_pct:.1f}%)  •  {human(result["free"])} free')
            details = (f'{result["entries"]:,} entries checked; {result["skipped"]:,} inaccessible, '
                       f'link or cloud-only entries skipped. '
                       f'{human(result["scanned"])} of readable logical file sizes were counted.')
            if result["partial"]:
                details = "Partial scan — stopped by user. " + details
            details += " File sizes can differ from allocated disk space because of compression, sparse files and hard links."
            self.storage_note.set(details)
            self.storage_status.set("Analysis stopped early." if result["partial"] else "Analysis complete.")
            self._render_storage_chart()

        def _render_storage_chart(self):
            canvas = self.storage_canvas
            canvas.delete("all")
            self.storage_segments = []
            self.storage_chart_geometry = None
            self.storage_table.delete(*self.storage_table.get_children())
            if not self.storage_result:
                canvas.create_text(210, 185, text="Analyze a drive to view its storage breakdown",
                                   fill=THEMES["dark" if self.dark.get() else "light"]["fg"],
                                   width=340, justify="center", font=("Segoe UI", 11))
                return

            t = THEMES["dark" if self.dark.get() else "light"]
            canvas.configure(bg=t["bg"])
            categories = self.storage_result["categories"]
            chart_items = [(index, item) for index, item in enumerate(categories)
                           if item["size"] > 0]
            pie_total = sum(item["size"] for _, item in chart_items)
            if not chart_items or pie_total <= 0:
                canvas.create_text(210, 185, text="No readable file sizes were found on this drive.",
                                   fill=t["fg"], width=340, justify="center")
                return

            cx, cy, radius = 210, 184, 151
            self.storage_chart_geometry = (cx, cy, radius)
            start = 0.0
            for category_index, item in chart_items:
                extent = 360.0 * item["size"] / pie_total
                color = STORAGE_COLORS.get(item["name"], "#888888")

                # Draw a separate polygon for each wedge. Canvas arcs can render
                # overlapping pieslices unexpectedly on some bundled Tk versions.
                steps = max(2, min(180, int(math.ceil(extent / 2.0))))
                points = [cx, cy]
                for step in range(steps + 1):
                    angle = math.radians(start + extent * step / steps)
                    points.extend((cx + radius * math.cos(angle),
                                   cy - radius * math.sin(angle)))
                wedge = canvas.create_polygon(
                    *points, fill=color, outline=t["bg"], width=2,
                    joinstyle=tk.ROUND)
                segment = {"index": category_index, "start": start, "extent": extent,
                           "item": item, "arc": wedge, "share": item["size"] / pie_total}
                self.storage_segments.append(segment)
                start += extent

            canvas.create_oval(cx - radius, cy - radius, cx + radius, cy + radius,
                               outline=t["border"], width=1)

            canvas.create_text(cx, cy + radius + 24, text=f'Breakdown of {human(pie_total)}',
                               fill=t["fg"], font=("Segoe UI", 9))

            self.storage_table.delete(*self.storage_table.get_children())
            for index, item in enumerate(categories):
                share = (100.0 * item["size"] / pie_total) if pie_total else 0.0
                self.storage_table.insert(
                    "", "end", iid=str(index),
                    values=(item["name"], human(item["size"]), f"{share:.1f}%",
                            f'{item["files"]:,}', f'{item["folders"]:,}'))

            self.storage_selected_index = None
            self.storage_hint.set("Hover over a pie slice for its description and path. Right-click a slice or row to open the location.")

        def _storage_hit(self, x, y):
            if not self.storage_chart_geometry:
                return None
            cx, cy, radius = self.storage_chart_geometry
            dx, dy = x - cx, cy - y
            if math.hypot(dx, dy) > radius:
                return None
            angle = math.degrees(math.atan2(dy, dx)) % 360.0
            for segment in self.storage_segments:
                delta = (angle - segment["start"]) % 360.0
                if delta < segment["extent"] + 0.15:
                    return segment["index"]
            return None

        def _storage_item(self, index):
            if not self.storage_result or index is None:
                return None
            for segment in self.storage_segments:
                if segment["index"] == index:
                    return segment["item"]
            items = self.storage_result["categories"]
            return items[index] if 0 <= index < len(items) else None

        def _storage_canvas_motion(self, event):
            index = self._storage_hit(event.x, event.y)
            if index is None:
                self._hide_storage_tooltip()
                self.storage_hover_index = None
                return
            self.storage_hover_index = index
            item = self._storage_item(index)
            if item:
                self._show_storage_tooltip(item, event.x_root, event.y_root)

        def _show_storage_tooltip(self, item, x, y):
            t = THEMES["dark" if self.dark.get() else "light"]
            total = sum(segment["item"]["size"] for segment in self.storage_segments)
            share = 100.0 * item["size"] / total if total else 0.0
            text = (f'{item["name"]}\n{human(item["size"])}  ({share:.1f}% of chart)\n'
                    f'Files: {item["files"]:,}   Folders: {item["folders"]:,}\n'
                    f'{item["description"]}\nLocation: {item["path"]}')
            if self.storage_tooltip is None or not self.storage_tooltip.winfo_exists():
                self.storage_tooltip = tk.Toplevel(self)
                self.storage_tooltip.wm_overrideredirect(True)
                self.storage_tooltip.attributes("-topmost", True)
                self.storage_tooltip_label = tk.Label(
                    self.storage_tooltip, justify="left", anchor="w", wraplength=440,
                    bg=t["field"], fg=t["fg"], relief="solid", bd=1,
                    highlightbackground=t["border"], padx=8, pady=6)
                self.storage_tooltip_label.pack()
            self.storage_tooltip_label.configure(text=text)
            self.storage_tooltip.wm_geometry(f"+{x + 16}+{y + 18}")

        def _hide_storage_tooltip(self):
            if self.storage_tooltip is not None:
                try:
                    self.storage_tooltip.destroy()
                except tk.TclError:
                    pass
            self.storage_tooltip = None
            self.storage_tooltip_label = None

        def _storage_table_select(self, _event=None):
            selected = self.storage_table.selection()
            if selected:
                try:
                    self.storage_selected_index = int(selected[0])
                except ValueError:
                    self.storage_selected_index = None

        def _storage_chart_right_click(self, event):
            index = self._storage_hit(event.x, event.y)
            self._show_storage_menu(index, event)

        def _storage_table_right_click(self, event):
            row = self.storage_table.identify_row(event.y)
            if not row:
                return
            self.storage_table.selection_set(row)
            try:
                index = int(row)
            except ValueError:
                return
            self._show_storage_menu(index, event)

        def _show_storage_menu(self, index, event):
            if self._storage_item(index) is None:
                return
            self.storage_selected_index = index
            row = str(index)
            if self.storage_table.exists(row):
                self.storage_table.selection_set(row)
            self.storage_menu.tk_popup(event.x_root, event.y_root)

        def open_storage_location(self):
            item = self._storage_item(self.storage_selected_index)
            if not item:
                return
            path = item.get("path") or self.storage_result["drive"]
            if not os.path.isdir(path):
                path = os.path.dirname(path) or self.storage_result["drive"]
            if not os.path.isdir(path):
                path = self.storage_result["drive"]
            try:
                os.startfile(path)
            except OSError as exc:
                messagebox.showerror("Cannot open location", f"{path}\n\n{exc}")

        def copy_storage_location(self):
            item = self._storage_item(self.storage_selected_index)
            if not item:
                return
            path = item.get("path") or self.storage_result["drive"]
            self.clipboard_clear()
            self.clipboard_append(path)
            self.storage_status.set(f"Copied location: {path}")

        # ---- scanning
        def start_scan(self):
            if self.busy:
                return
            self.tree.delete(*self.tree.get_children())
            self.items.clear()
            self.checked.clear()
            self.counter = 0
            self.stop.clear()
            self._set_busy(True)
            try:
                mb, days = int(self.min_mb.get()), int(self.old_days.get())
                if mb < 1 or days < 1:
                    raise ValueError
            except (tk.TclError, ValueError):
                messagebox.showerror("Invalid settings", "Days and size must be whole numbers of 1 or more.")
                self._set_busy(False)
                return
            Scanner(self.q, mb, days, self.stop,
                    include_system=self.include_system.get() and is_admin()).start()
            self._update_summary()

        def _set_busy(self, busy):
            self.busy = busy
            self.scan_btn.config(state="disabled" if busy else "normal")
            self.stop_btn.config(state="normal" if busy else "disabled")
            self.del_btn.config(state="disabled" if busy else "normal")

        def _poll(self):
            try:
                while True:
                    kind, val = self.q.get_nowait()
                    if kind == "item":
                        self._add(val)
                    elif kind == "progress":
                        self.status.set(val)
                    elif kind == "storage_progress":
                        self.storage_status.set(val)
                    elif kind == "storage_error":
                        self._set_storage_busy(False)
                        self.storage_status.set(f"Storage scan failed: {val}")
                        messagebox.showerror("Storage analysis failed", str(val))
                    elif kind == "storage_done":
                        self._storage_scan_done(val)
                    elif kind == "done":
                        self._set_busy(False)
                        total = sum(i.size for i in self.items.values())
                        self.status.set(f"Scan finished: {len(self.items)} items, {human(total)} found.")
                        self.sort_by(self.sort_state[0], keep=True)
                    elif kind == "deleted":
                        self._after_delete(*val)
            except queue.Empty:
                pass
            self.after(100, self._poll)

        def _add(self, it):
            self.counter += 1
            it.iid = str(self.counter)
            self.items[it.iid] = it
            self.tree.insert("", "end", iid=it.iid, tags=(it.risk,), values=self._row(it, False))

        def _cell_text(self, iid, key):
            it = self.items.get(iid)
            if it is None:
                return ""
            if key == "app":
                return software_name(it)             # plain text for the popup
            return str(self.tree.set(iid, key))

        @staticmethod
        def _row(it, checked):
            last = time.strftime("%Y-%m-%d", time.localtime(it.last_used)) if it.last_used else "?"
            path = it.path + (f"  (files older than {it.min_age_days:g} days)" if it.contents_only else "")
            return ("☑" if checked else "☐", path, bold(software_name(it)), human(it.size), last,
                    it.category, it.reason, "Safe" if it.risk == "safe" else "Review")

        # ---- selection
        def _set_check(self, iid, state):
            if state:
                self.checked.add(iid)
            else:
                self.checked.discard(iid)
            self.tree.set(iid, "sel", "☑" if state else "☐")

        def _on_click(self, event):
            if self.tree.identify_region(event.x, event.y) == "cell" and self.tree.identify_column(event.x) == "#1":
                iid = self.tree.identify_row(event.y)
                if iid:
                    self._set_check(iid, iid not in self.checked)
                    self._update_summary()
                    return "break"

        def _on_space(self, _event):
            self._toggle_selected_rows()
            return "break"

        def _toggle_selected_rows(self):
            for iid in self.tree.selection():
                self._set_check(iid, iid not in self.checked)
            self._update_summary()

        def _on_right_click(self, event):
            iid = self.tree.identify_row(event.y)
            if iid:
                if iid not in self.tree.selection():
                    self.tree.selection_set(iid)
                self.menu.tk_popup(event.x_root, event.y_root)

        def _set_all(self, state):
            for iid in self.items:
                self._set_check(iid, state)
            self._update_summary()

        def smart_select(self):
            try:
                days = int(self.old_days.get())
            except (tk.TclError, ValueError):
                days = 365
            n = 0
            for iid, it in self.items.items():
                pick = smart_pick(it, days)
                self._set_check(iid, pick)
                n += pick
            self._update_summary()
            self.status.set(f"Smart select ticked {n} items. Review them, then press Delete selected.")

        def smart_clean(self):
            if self.busy:
                return
            if not self.items:
                messagebox.showinfo("Smart clean", "Run a scan first.")
                return
            self.smart_select()
            self.delete_selected(smart=True)

        def _update_summary(self):
            size = sum(self.items[i].size for i in self.checked if i in self.items)
            self.sum_var.set(f"Selected: {len(self.checked)} items, {human(size)}" if self.checked
                             else "Nothing selected")

        # ---- sorting
        def sort_by(self, col, keep=False):
            prev_col, desc = self.sort_state
            if not keep:
                desc = (not desc) if col == prev_col else (col in ("size", "sel"))
            self.sort_state = (col, desc)
            keyf = {
                "size": lambda i: i.size, "last": lambda i: i.last_used,
                "path": lambda i: i.path.lower(), "app": lambda i: software_name(i).lower(), "cat": lambda i: i.category,
                "why": lambda i: i.reason, "risk": lambda i: i.risk,
                "sel": lambda i: i.iid in self.checked,
            }[col]
            ordered = sorted(self.items.values(),
                             key=(lambda i: (i.iid in self.checked)) if col == "sel" else keyf,
                             reverse=desc)
            for idx, it in enumerate(ordered):
                self.tree.move(it.iid, "", idx)

        # ---- excluded folders
        def _apply_exclusions(self, new_list):
            """Activate + save the exclusion list and drop affected rows from the results."""
            self.exclusions = list(new_list)
            set_exclusions(self.exclusions)
            saved = save_exclusions(self.exclusions)
            for iid, it in list(self.items.items()):
                if is_excluded(it.path) or (not it.contents_only and contains_excluded(it.path)):
                    self.tree.delete(iid)
                    self.items.pop(iid)
                    self.checked.discard(iid)
            self._update_summary()
            self.status.set(f"{len(self.exclusions)} excluded folder(s)."
                            + ("" if saved else " Could not save the list - it will be lost when you close the app."))

        def _add_exclusions(self, folders):
            have = {_key(p) for p in self.exclusions}
            new = [os.path.normpath(f) for f in folders if f and _key(f) not in have]
            if new:
                self._apply_exclusions(self.exclusions + new)
            return bool(new)

        def exclude_selected(self):
            folders = []
            for iid in self.tree.selection():
                it = self.items.get(iid)
                if it:
                    folders.append(it.path if it.is_dir else os.path.dirname(it.path))
            if not folders:
                return
            shown = "\n".join(folders[:6]) + (f"\n… and {len(folders) - 6} more" if len(folders) > 6 else "")
            if messagebox.askyesno("Exclude folders",
                                   f"Never scan or delete these folders again?\n\n{shown}"):
                self._add_exclusions(folders)

        def manage_exclusions(self):
            t = THEMES["dark" if self.dark.get() else "light"]
            win = tk.Toplevel(self)
            win.title("Excluded folders")
            win.geometry("640x340")
            win.configure(bg=t["bg"])
            win.transient(self)
            ttk.Label(win, text="These folders (and everything inside them) are never scanned, listed or deleted.",
                      padding=8).pack(anchor="w")
            body = ttk.Frame(win, padding=(8, 0))
            body.pack(fill="both", expand=True)
            lb = tk.Listbox(body, selectmode="extended", activestyle="none", bg=t["field"], fg=t["fg"],
                            selectbackground=t["sel"], selectforeground=t["sel_fg"],
                            highlightthickness=1, highlightbackground=t["border"], relief="flat")
            sb = ttk.Scrollbar(body, orient="vertical", command=lb.yview)
            lb.configure(yscrollcommand=sb.set)
            lb.pack(side="left", fill="both", expand=True)
            sb.pack(side="right", fill="y")

            def refresh():
                lb.delete(0, "end")
                for p in self.exclusions:
                    lb.insert("end", p)

            def add():
                folder = filedialog.askdirectory(parent=win, title="Folder to exclude", mustexist=True)
                if folder and self._add_exclusions([folder]):
                    refresh()

            def remove():
                drop = {self.exclusions[i] for i in lb.curselection()}
                if drop:
                    self._apply_exclusions([p for p in self.exclusions if p not in drop])
                    refresh()

            btns = ttk.Frame(win, padding=8)
            btns.pack(fill="x")
            ttk.Button(btns, text="Add folder…", command=add).pack(side="left")
            ttk.Button(btns, text="Remove selected", command=remove).pack(side="left", padx=6)
            ttk.Button(btns, text="Close", command=win.destroy).pack(side="right")
            refresh()

        # ---- actions
        def open_location(self):
            sel = self.tree.selection()
            if not sel:
                return
            it = self.items[sel[0]]
            try:
                if it.is_dir:
                    os.startfile(it.path)
                else:
                    subprocess.Popen(["explorer", "/select,", os.path.normpath(it.path)])
            except OSError as exc:
                messagebox.showerror("Cannot open", str(exc))

        def delete_selected(self, smart=False):
            if self.busy:
                return
            chosen = [self.items[i] for i in self.checked if i in self.items]
            if not chosen:
                messagebox.showinfo("Delete", "Nothing is selected.")
                return
            size = sum(i.size for i in chosen)
            perm = self.permanent.get()
            n_caches = sum(i.contents_only for i in chosen)
            lines = [f"Delete {len(chosen)} items ({human(size)})?", ""]
            if perm:
                lines.append("PERMANENT deletion — nothing can be restored.")
            else:
                lines.append("Files and folders go to the Recycle Bin (restorable).")
                if n_caches:
                    lines.append(f"{n_caches} cache/temp folders lose their old files permanently "
                                 "(they are rebuilt automatically).")
            if any(i.in_appdata and i.risk == "review" for i in chosen):
                lines += ["", "Some items are inside AppData: deleting them can reset or break the app that owns them."]
            if any(i.risk == "review" for i in chosen):
                lines += ["", "Some selected items are marked 'Review' — make sure you don't need them."]
            if any(i.system for i in chosen):
                lines += ["", "ADMIN: system items are deleted permanently (not restorable). Windows "
                              "Update and BITS services are paused briefly and restarted afterwards."]
            if not messagebox.askyesno("Smart clean" if smart else "Confirm delete",
                                       "\n".join(lines), icon="warning"):
                return
            if any(i.system and not i.contents_only for i in chosen) and not messagebox.askyesno(
                    "Delete Windows.old?",
                    "Windows.old holds your previous Windows installation.\n\n"
                    "Once it is deleted you can no longer go back to the previous version of "
                    "Windows, and the deletion cannot be undone.\n\nDelete Windows.old anyway?",
                    icon="warning", default="no"):
                return
            self._set_busy(True)
            threading.Thread(target=run_delete, args=(chosen, perm, self.q), daemon=True).start()

        def _after_delete(self, done, freed, errors):
            for it in done:
                if it.iid in self.items:
                    self.tree.delete(it.iid)
                    self.items.pop(it.iid)
                    self.checked.discard(it.iid)
            for iid in list(self.checked):          # partially emptied caches
                if iid in self.items:
                    self.tree.item(iid, values=self._row(self.items[iid], True))
            self._set_busy(False)
            self._update_summary()
            self.status.set(f"Freed {human(freed)}. {len(done)} items removed, {len(errors)} problems.")
            msg = f"Freed about {human(freed)}."
            if errors:
                msg += f"\n\n{len(errors)} problem(s):\n" + "\n".join(errors[:8])
                if len(errors) > 8:
                    msg += f"\n… and {len(errors) - 8} more"
            messagebox.showinfo("Done", msg)


def main():
    if "--version" in sys.argv[1:]:
        print(f"JunkCleaner {__version__}")
        return 0
    if os.name != "nt":
        print("This tool is meant for Windows.")
        return 1
    if tk is None:
        print("tkinter is not available in this Python install.")
        return 1
    try:
        import ctypes
        ctypes.windll.shcore.SetProcessDpiAwareness(1)
    except Exception:
        pass
    App().mainloop()
    return 0


if __name__ == "__main__":
    sys.exit(main())

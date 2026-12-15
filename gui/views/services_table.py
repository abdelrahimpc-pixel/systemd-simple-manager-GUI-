"""Sortable and color-coded Treeview table for systemd service units."""

import tkinter as tk
from tkinter import ttk
from typing import Callable, Dict, List, Optional

from core.systemd_cli import ServiceUnit
from gui.theme import COLORS


class ServicesTable(ttk.Frame):
    """Displays ServiceUnit objects with sorting, origin/timer badges, and context menu."""

    COLUMNS = ("name", "active", "sub", "boot", "timer", "origin", "description")
    HEADINGS = {
        "name": ("Service", 200),
        "active": ("Active", 85),
        "sub": ("Sub", 85),
        "boot": ("Boot State", 95),
        "timer": ("Timer", 65),
        "origin": ("Origin", 80),
        "description": ("Description", 310),
    }

    def __init__(
        self,
        parent: tk.Widget,
        on_select: Callable[[Optional[ServiceUnit]], None],
        context_actions: Optional[Dict[str, Callable[[ServiceUnit], None]]] = None,
    ) -> None:
        super().__init__(parent)
        self._on_select = on_select
        self._context_actions = context_actions or {}
        self._units_by_iid: Dict[str, ServiceUnit] = {}
        self._sort_reverse: Dict[str, bool] = {col: False for col in self.COLUMNS}
        self._active_sort_col: Optional[str] = None
        self._suppressed_selection_iid: Optional[str] = None

        self._tree = ttk.Treeview(
            self,
            columns=self.COLUMNS,
            show="headings",
            selectmode="browse",
        )

        for col, (label, width) in self.HEADINGS.items():
            self._tree.heading(
                col, text=label, command=lambda c=col: self._sort_by_column(c)
            )
            stretch = col == "description"
            self._tree.column(col, width=width, minwidth=55, stretch=stretch)

        self.refresh_theme()

        y_scroll = ttk.Scrollbar(self, orient=tk.VERTICAL, command=self._tree.yview)
        x_scroll = ttk.Scrollbar(self, orient=tk.HORIZONTAL, command=self._tree.xview)
        self._tree.configure(yscrollcommand=y_scroll.set, xscrollcommand=x_scroll.set)

        self._tree.grid(row=0, column=0, sticky="nsew")
        y_scroll.grid(row=0, column=1, sticky="ns")
        x_scroll.grid(row=1, column=0, sticky="ew")

        self._empty_label = ttk.Label(
            self,
            text="",
            style="Muted.TLabel",
            justify=tk.CENTER,
            anchor="center",
        )

        self.rowconfigure(0, weight=1)
        self.columnconfigure(0, weight=1)

        self._tree.bind("<<TreeviewSelect>>", self._handle_selection)
        self._tree.bind("<Button-3>", self._show_context_menu)

        self._context_menu = tk.Menu(self, tearoff=0)
        self._menu_items = [
            ("Start", "start"),
            ("Stop", "stop"),
            ("Restart", "restart"),
            None,
            ("Edit / View Unit", "edit"),
            ("View Logs", "logs"),
        ]
        for entry in self._menu_items:
            if entry is None:
                self._context_menu.add_separator()
            else:
                label, key = entry
                self._context_menu.add_command(
                    label=label,
                    command=lambda k=key: self._invoke_context_action(k),
                )

    def refresh_theme(self) -> None:
        """Reapply state foreground tag colors from the active theme palette."""
        self._tree.tag_configure("active", foreground=COLORS["active"])
        self._tree.tag_configure("failed", foreground=COLORS["failed"])
        self._tree.tag_configure("inactive", foreground=COLORS["inactive"])
        self._tree.tag_configure("activating", foreground=COLORS["activating"])

    def set_units(
        self,
        units: List[ServiceUnit],
        preserve_unit: Optional[str] = None,
        empty_message: str = "",
        scroll_to_selection: bool = True,
        notify_select: bool = True,
    ) -> None:
        """Replace table rows with the given list of ServiceUnit objects."""
        self._tree.delete(*self._tree.get_children())
        self._units_by_iid.clear()

        if not units and empty_message:
            self._empty_label.configure(text=empty_message)
            self._empty_label.place(relx=0.5, rely=0.5, anchor="center")
        else:
            self._empty_label.place_forget()

        iid_to_select: Optional[str] = None
        for unit in units:
            tag = self._tag_for_state(unit.active_state)
            timer_badge = "Yes" if unit.has_timer else "-"
            origin_badge = "Custom" if unit.is_custom else "Package"
            iid = self._tree.insert(
                "",
                tk.END,
                values=(
                    unit.short_name,
                    unit.active_state,
                    unit.sub_state,
                    unit.unit_file_state,
                    timer_badge,
                    origin_badge,
                    unit.description,
                ),
                tags=(tag,),
            )
            self._units_by_iid[iid] = unit
            if preserve_unit and unit.name == preserve_unit:
                iid_to_select = iid

        if self._active_sort_col is not None:
            current_reverse = not self._sort_reverse[self._active_sort_col]
            self._apply_sort(self._active_sort_col, current_reverse)

        self._suppressed_selection_iid = None
        if iid_to_select:
            if not notify_select:
                self._suppressed_selection_iid = iid_to_select
            self._tree.selection_set(iid_to_select)
            if scroll_to_selection:
                self._tree.see(iid_to_select)
        elif notify_select or preserve_unit is not None:
            self._on_select(None)

    def get_selected_unit(self) -> Optional[ServiceUnit]:
        """Return the currently selected ServiceUnit, if any."""
        selection = self._tree.selection()
        if not selection:
            return None
        return self._units_by_iid.get(selection[0])

    @staticmethod
    def _tag_for_state(active_state: str) -> str:
        if active_state == "active":
            return "active"
        if active_state == "failed":
            return "failed"
        if active_state in ("activating", "deactivating", "reloading"):
            return "activating"
        return "inactive"

    def _handle_selection(self, _event: tk.Event) -> None:
        selection = self._tree.selection()
        if (
            self._suppressed_selection_iid is not None
            and selection == (self._suppressed_selection_iid,)
        ):
            self._suppressed_selection_iid = None
            return
        self._suppressed_selection_iid = None
        self._on_select(self.get_selected_unit())

    def _show_context_menu(self, event: tk.Event) -> None:
        iid = self._tree.identify_row(event.y)
        if not iid or iid not in self._units_by_iid:
            return
        self._tree.selection_set(iid)
        self._on_select(self._units_by_iid[iid])
        try:
            self._context_menu.tk_popup(event.x_root, event.y_root)
        finally:
            self._context_menu.grab_release()

    def _invoke_context_action(self, key: str) -> None:
        unit = self.get_selected_unit()
        if unit is None:
            return
        cb = self._context_actions.get(key)
        if cb is not None:
            cb(unit)

    def _apply_sort(self, col: str, reverse: bool) -> None:
        """Sort rows by col in the given direction and update column heading arrows."""
        col_index = self.COLUMNS.index(col)
        items = [
            (str(self._tree.item(iid, "values")[col_index]).lower(), iid)
            for iid in self._tree.get_children("")
        ]
        items.sort(reverse=reverse)

        for idx, (_, iid) in enumerate(items):
            self._tree.move(iid, "", idx)

        for c, (label, _) in self.HEADINGS.items():
            if c == col:
                arrow = " ▼" if reverse else " ▲"
                self._tree.heading(c, text=f"{label}{arrow}")
            else:
                self._tree.heading(c, text=label)

    def _sort_by_column(self, col: str) -> None:
        """Sort rows by the clicked column and toggle sort direction."""
        reverse = self._sort_reverse[col]
        self._active_sort_col = col
        self._apply_sort(col, reverse)
        self._sort_reverse[col] = not reverse

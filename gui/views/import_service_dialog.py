"""Modal dialog for importing/loading existing systemd services into the managed list."""

from pathlib import Path
import tkinter as tk
from tkinter import filedialog, ttk
from typing import Callable, List, Set

from core.systemd_cli import ScopeType, ServiceUnit
from gui.widgets.tooltip import attach_tooltip


class ImportServiceDialog(tk.Toplevel):
    """Lets the user pick existing systemd units or install a .service file from disk."""

    def __init__(
        self,
        parent: tk.Misc,
        units: List[ServiceUnit],
        already_managed: Set[str],
        scope: ScopeType,
        on_import: Callable[[List[str]], None],
        on_import_file: Callable[[Path], None],
    ) -> None:
        super().__init__(parent)
        self.title(f"Load Existing Services ({scope})")
        self.geometry("560x440")
        self.minsize(460, 360)
        self.transient(parent)
        self.grab_set()

        self._all_units = [u for u in units if u.name not in already_managed]
        self._filtered_units: List[ServiceUnit] = []
        self._on_import = on_import
        self._on_import_file = on_import_file
        self._search_var = tk.StringVar()

        self._build_ui()
        self._search_var.trace_add("write", lambda *_: self._refresh_list())
        self._refresh_list()

    def _build_ui(self) -> None:
        container = ttk.Frame(self, padding=14)
        container.pack(fill=tk.BOTH, expand=True)

        search_frame = ttk.Frame(container)
        search_frame.pack(fill=tk.X, pady=(0, 8))
        ttk.Label(search_frame, text="Search:").pack(side=tk.LEFT, padx=(0, 6))
        search_entry = ttk.Entry(search_frame, textvariable=self._search_var)
        search_entry.pack(side=tk.LEFT, fill=tk.X, expand=True)
        attach_tooltip(search_entry, "Filter existing systemd units by name or description.")

        list_frame = ttk.Frame(container)
        list_frame.pack(fill=tk.BOTH, expand=True)

        self._listbox = tk.Listbox(
            list_frame,
            selectmode=tk.EXTENDED,
            font=("TkDefaultFont", 10),
        )
        y_scroll = ttk.Scrollbar(
            list_frame, orient=tk.VERTICAL, command=self._listbox.yview
        )
        self._listbox.configure(yscrollcommand=y_scroll.set)

        self._listbox.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        y_scroll.pack(side=tk.RIGHT, fill=tk.Y)
        attach_tooltip(
            self._listbox,
            "Select one or more services (hold Ctrl or Shift for multi-select).",
        )

        footer = ttk.Frame(container)
        footer.pack(fill=tk.X, pady=(10, 0))

        file_btn = ttk.Button(
            footer,
            text="Load from .service File...",
            command=self._browse_unit_file,
        )
        file_btn.pack(side=tk.LEFT)
        attach_tooltip(
            file_btn,
            "Install a .service file from disk into systemd and add it to your managed list.",
        )

        cancel_btn = ttk.Button(footer, text="Cancel", command=self.destroy)
        cancel_btn.pack(side=tk.RIGHT, padx=(6, 0))
        attach_tooltip(cancel_btn, "Close without loading any services.")

        load_btn = ttk.Button(
            footer,
            text="Load Selected",
            style="Accent.TButton",
            command=self._import_selected,
        )
        load_btn.pack(side=tk.RIGHT)
        attach_tooltip(load_btn, "Add the selected services to your managed list.")

    def _refresh_list(self) -> None:
        query = self._search_var.get().strip().lower()
        self._listbox.delete(0, tk.END)
        self._filtered_units.clear()

        for unit in self._all_units:
            if query and (
                query not in unit.name.lower()
                and query not in unit.description.lower()
            ):
                continue
            self._filtered_units.append(unit)
            label = f"{unit.name}  [{unit.active_state}]"
            if unit.description:
                label = f"{label} - {unit.description}"
            self._listbox.insert(tk.END, label)

    def _import_selected(self) -> None:
        indices = self._listbox.curselection()
        if not indices:
            return
        selected_names = [self._filtered_units[i].name for i in indices]
        self.destroy()
        self._on_import(selected_names)

    def _browse_unit_file(self) -> None:
        path = filedialog.askopenfilename(
            parent=self,
            title="Select a systemd .service file",
            filetypes=[("Systemd Service", "*.service"), ("All files", "*.*")],
        )
        if not path:
            return
        selected_path = Path(path)
        self.destroy()
        self._on_import_file(selected_path)

"""Service details, metrics, live logs, security/deps viewer, and unit-files preview."""

from __future__ import annotations

from collections import deque
import queue
import subprocess
import threading
import tkinter as tk
from tkinter import filedialog, messagebox, ttk
from typing import Callable, Optional

from core.systemd_cli import ControlAction, ServiceUnit
from core.unit_file import timer_name_for_service
from gui.theme import COLORS, apply_text_widget_theme
from gui.widgets.tooltip import attach_tooltip


class ServiceDetailsPanel(ttk.Frame):
    """Displays selected service info, metrics, controls, live logs, security/deps, and files."""

    LOG_PRIORITIES = ("All", "err", "warning", "info")
    MAX_LIVE_LOG_LINES = 2000

    def __init__(
        self,
        parent: tk.Widget,
        on_action: Callable[[str, ControlAction], None],
        on_timer_action: Callable[[str, ControlAction], None],
        on_refresh_details: Callable[[str], None],
        on_toggle_managed: Callable[[str], None],
        on_edit_unit: Callable[[str], None],
        on_delete_unit: Callable[[str], None],
        on_fetch_logs: Optional[Callable[[str, str], None]] = None,
        start_live_logs_fn: Optional[Callable[[str, str], subprocess.Popen]] = None,
        on_load_security_deps: Optional[Callable[[str], None]] = None,
    ) -> None:
        super().__init__(parent, padding=(8, 6))
        self._on_action = on_action
        self._on_timer_action = on_timer_action
        self._on_refresh_details = on_refresh_details
        self._on_toggle_managed = on_toggle_managed
        self._on_edit_unit = on_edit_unit
        self._on_delete_unit = on_delete_unit
        self._on_fetch_logs = on_fetch_logs
        self._start_live_logs_fn = start_live_logs_fn
        self._on_load_security_deps = on_load_security_deps

        self._current_unit: Optional[ServiceUnit] = None
        self._has_timer = False
        self._can_delete = False

        self._raw_logs_cache: str = ""
        self._live_lines: deque[str] = deque(maxlen=self.MAX_LIVE_LOG_LINES)
        self._live_proc: Optional[subprocess.Popen] = None
        self._live_stop_event: Optional[threading.Event] = None
        self._live_queue: "queue.Queue[str]" = queue.Queue()
        self._live_poll_after_id: Optional[str] = None
        self._all_text_widgets: list[tk.Text] = []

        # Header section
        header = ttk.Frame(self)
        header.pack(fill=tk.X, pady=(0, 4))

        self._title_var = tk.StringVar(value="Select a service")
        self._meta_var = tk.StringVar(
            value="Click any unit in the list to inspect or control it."
        )
        self._metrics_var = tk.StringVar(value="")
        self._timer_meta_var = tk.StringVar(value="")

        ttk.Label(header, textvariable=self._title_var, style="Title.TLabel").pack(
            anchor="w"
        )
        ttk.Label(header, textvariable=self._meta_var, style="Muted.TLabel").pack(
            anchor="w"
        )
        ttk.Label(header, textvariable=self._metrics_var, style="Muted.TLabel").pack(
            anchor="w"
        )
        ttk.Label(
            header, textvariable=self._timer_meta_var, style="Muted.TLabel"
        ).pack(anchor="w")

        # Row 1: Service lifecycle actions
        lifecycle_row = ttk.Frame(self)
        lifecycle_row.pack(fill=tk.X, pady=(4, 3))

        self._action_buttons = {}
        button_specs: list[tuple[str, ControlAction, str]] = [
            ("Start", "start", "Start the selected service immediately."),
            ("Stop", "stop", "Stop the running service."),
            ("Restart", "restart", "Restart the service (stop then start)."),
            ("Reload", "reload", "Reload service configuration without full restart."),
            ("Enable", "enable", "Enable automatic startup on system boot."),
            ("Disable", "disable", "Disable automatic startup on system boot."),
            ("Mask", "mask", "Mask the unit to prevent manual or automatic start."),
            ("Unmask", "unmask", "Remove unit mask so it can be started again."),
        ]

        for label, action, tip in button_specs:
            btn = ttk.Button(
                lifecycle_row,
                text=label,
                command=lambda a=action: self._trigger_action(a),
                state=tk.DISABLED,
            )
            btn.pack(side=tk.LEFT, padx=(0, 5))
            attach_tooltip(btn, tip)
            self._action_buttons[action] = btn

        # Row 2: Management & Timer actions
        manage_row = ttk.Frame(self)
        manage_row.pack(fill=tk.X, pady=(0, 6))

        ttk.Label(manage_row, text="Timer:", style="Muted.TLabel").pack(
            side=tk.LEFT, padx=(0, 6)
        )
        self._timer_buttons = {}
        for label, action, tip in (
            ("Start", "start", "Activate the accompanying .timer unit."),
            ("Stop", "stop", "Stop the accompanying .timer unit."),
            ("Enable", "enable", "Enable the .timer unit on boot."),
            ("Disable", "disable", "Disable the .timer unit on boot."),
        ):
            tbtn = ttk.Button(
                manage_row,
                text=label,
                command=lambda a=action: self._trigger_timer_action(a),
                state=tk.DISABLED,
            )
            tbtn.pack(side=tk.LEFT, padx=(0, 5))
            attach_tooltip(tbtn, tip)
            self._timer_buttons[action] = tbtn

        self._inspect_btn = ttk.Button(
            manage_row,
            text="Reload Info",
            command=self._trigger_refresh_details,
            state=tk.DISABLED,
        )
        self._inspect_btn.pack(side=tk.RIGHT)
        attach_tooltip(
            self._inspect_btn,
            "Refresh status, recent logs, timer info, and unit files.",
        )

        self._delete_btn = ttk.Button(
            manage_row,
            text="Delete Custom",
            command=self._trigger_delete_unit,
            state=tk.DISABLED,
        )
        self._delete_btn.pack(side=tk.RIGHT, padx=(0, 5))
        attach_tooltip(
            self._delete_btn,
            "Stop, disable, and delete this custom .service and .timer from disk.",
        )

        self._edit_btn = ttk.Button(
            manage_row,
            text="Edit Service & Timer",
            command=self._trigger_edit_unit,
            state=tk.DISABLED,
        )
        self._edit_btn.pack(side=tk.RIGHT, padx=(0, 5))
        attach_tooltip(
            self._edit_btn,
            "Open the split-view editor (or drop-in override for package services).",
        )

        self._manage_btn = ttk.Button(
            manage_row,
            text="Load to List",
            command=self._trigger_toggle_managed,
            state=tk.DISABLED,
        )
        self._manage_btn.pack(side=tk.RIGHT, padx=(0, 5))
        attach_tooltip(
            self._manage_btn,
            "Add or remove this service from your default managed services list.",
        )

        # Notebook for Status, Logs, Security & Deps, and Unit/Timer Files
        self._notebook = ttk.Notebook(self)
        self._notebook.pack(fill=tk.BOTH, expand=True)

        self._status_text = self._create_readonly_text(self._notebook)
        self._logs_tab, self._logs_text = self._create_logs_tab(self._notebook)
        sec_tab, self._security_text, self._deps_text = self._create_security_deps_tab(
            self._notebook
        )
        (
            files_tab,
            self._service_file_text,
            self._timer_file_text,
            self._svc_path_var,
            self._tmr_path_var,
        ) = self._create_split_files_tab(self._notebook)

        self._notebook.add(self._status_text.master, text="Status")
        self._notebook.add(self._logs_tab, text="Recent Logs")
        self._notebook.add(sec_tab, text="Security & Deps")
        self._notebook.add(files_tab, text="Service & Timer Files")

    def _create_readonly_text(self, parent: tk.Widget) -> tk.Text:
        container = ttk.Frame(parent)
        text = tk.Text(
            container,
            wrap=tk.NONE,
            height=10,
            font=("TkFixedFont", 9),
            state=tk.DISABLED,
            relief=tk.FLAT,
            padx=6,
            pady=6,
            bg=COLORS["input_bg"],
            fg=COLORS["input_fg"],
            selectbackground=COLORS["select_bg"],
            selectforeground=COLORS["select_fg"],
        )
        y_scroll = ttk.Scrollbar(container, orient=tk.VERTICAL, command=text.yview)
        x_scroll = ttk.Scrollbar(container, orient=tk.HORIZONTAL, command=text.xview)
        text.configure(yscrollcommand=y_scroll.set, xscrollcommand=x_scroll.set)

        text.grid(row=0, column=0, sticky="nsew")
        y_scroll.grid(row=0, column=1, sticky="ns")
        x_scroll.grid(row=1, column=0, sticky="ew")
        container.rowconfigure(0, weight=1)
        container.columnconfigure(0, weight=1)

        self._attach_copy_menu(text)
        self._all_text_widgets.append(text)
        return text

    def _attach_copy_menu(self, widget: tk.Text) -> None:
        menu = tk.Menu(widget, tearoff=0)
        menu.add_command(label="Copy Selection", command=lambda: self._copy_text(widget, False))
        menu.add_command(label="Copy All", command=lambda: self._copy_text(widget, True))

        def _popup(event: tk.Event) -> None:
            try:
                menu.tk_popup(event.x_root, event.y_root)
            finally:
                menu.grab_release()

        widget.bind("<Button-3>", _popup)

    def _copy_text(self, widget: tk.Text, copy_all: bool) -> None:
        try:
            if copy_all:
                content = widget.get("1.0", tk.END).strip()
            else:
                content = widget.get(tk.SEL_FIRST, tk.SEL_LAST)
        except tk.TclError:
            content = widget.get("1.0", tk.END).strip()
        if content:
            self.clipboard_clear()
            self.clipboard_append(content)

    def _create_logs_tab(self, parent: tk.Widget) -> tuple[ttk.Frame, tk.Text]:
        tab = ttk.Frame(parent)
        top = ttk.Frame(tab, padding=(4, 4))
        top.pack(fill=tk.X)

        self._live_follow_var = tk.BooleanVar(value=False)
        self._live_cb = ttk.Checkbutton(
            top,
            text="Live Follow (journalctl -f)",
            variable=self._live_follow_var,
            command=self._on_live_follow_toggled,
            state=tk.DISABLED,
        )
        self._live_cb.pack(side=tk.LEFT, padx=(0, 10))
        attach_tooltip(
            self._live_cb,
            "Stream live journalctl log lines as they arrive.",
        )

        ttk.Label(top, text="Priority:").pack(side=tk.LEFT, padx=(0, 4))
        self._priority_var = tk.StringVar(value="All")
        prio_cb = ttk.Combobox(
            top,
            textvariable=self._priority_var,
            values=self.LOG_PRIORITIES,
            state="readonly",
            width=9,
        )
        prio_cb.pack(side=tk.LEFT, padx=(0, 10))
        prio_cb.bind("<<ComboboxSelected>>", self._on_priority_changed)
        attach_tooltip(prio_cb, "Filter journalctl output by severity level.")

        ttk.Label(top, text="Filter:").pack(side=tk.LEFT, padx=(0, 4))
        self._log_search_var = tk.StringVar()
        self._log_search_var.trace_add("write", lambda *_: self._apply_log_filter())
        log_search_entry = ttk.Entry(top, textvariable=self._log_search_var, width=22)
        log_search_entry.pack(side=tk.LEFT, padx=(0, 8))
        attach_tooltip(log_search_entry, "Filter displayed log lines by keyword.")

        export_btn = ttk.Button(
            top, text="Export Logs...", command=self._export_logs
        )
        export_btn.pack(side=tk.RIGHT)
        attach_tooltip(
            export_btn,
            "Save the currently displayed journalctl logs to a .txt file.",
        )

        logs_text = self._create_readonly_text(tab)
        logs_text.master.pack(fill=tk.BOTH, expand=True)
        return tab, logs_text

    def _create_security_deps_tab(
        self, parent: tk.Widget
    ) -> tuple[ttk.Frame, tk.Text, tk.Text]:
        tab = ttk.Frame(parent, padding=4)
        top = ttk.Frame(tab)
        top.pack(fill=tk.X, pady=(0, 4))

        self._sec_btn = ttk.Button(
            top,
            text="Run Security & Dependency Check",
            command=self._trigger_security_deps,
            state=tk.DISABLED,
        )
        self._sec_btn.pack(side=tk.LEFT)
        attach_tooltip(
            self._sec_btn,
            "Run systemd-analyze security and systemctl list-dependencies for the selected service.",
        )

        paned = ttk.PanedWindow(tab, orient=tk.HORIZONTAL)
        paned.pack(fill=tk.BOTH, expand=True)

        left = ttk.Frame(paned)
        ttk.Label(
            left, text="Security Analysis (systemd-analyze security)", style="Muted.TLabel"
        ).pack(anchor="w", padx=4, pady=(0, 2))
        sec_text = self._create_readonly_text(left)
        sec_text.master.pack(fill=tk.BOTH, expand=True)

        right = ttk.Frame(paned)
        ttk.Label(
            right, text="Dependencies (systemctl list-dependencies)", style="Muted.TLabel"
        ).pack(anchor="w", padx=4, pady=(0, 2))
        deps_text = self._create_readonly_text(right)
        deps_text.master.pack(fill=tk.BOTH, expand=True)

        paned.add(left, weight=1)
        paned.add(right, weight=1)
        return tab, sec_text, deps_text

    def _create_split_files_tab(
        self, parent: tk.Widget
    ) -> tuple[ttk.Frame, tk.Text, tk.Text, tk.StringVar, tk.StringVar]:
        tab = ttk.Frame(parent, padding=4)
        paned = ttk.PanedWindow(tab, orient=tk.HORIZONTAL)
        paned.pack(fill=tk.BOTH, expand=True)

        svc_path_var = tk.StringVar(value=".service file")
        tmr_path_var = tk.StringVar(value=".timer file")

        left = ttk.Frame(paned)
        ttk.Label(left, textvariable=svc_path_var, style="Muted.TLabel").pack(
            anchor="w", padx=4, pady=(0, 2)
        )
        svc_text = self._create_readonly_text(left)
        svc_text.master.pack(fill=tk.BOTH, expand=True)

        right = ttk.Frame(paned)
        ttk.Label(right, textvariable=tmr_path_var, style="Muted.TLabel").pack(
            anchor="w", padx=4, pady=(0, 2)
        )
        tmr_text = self._create_readonly_text(right)
        tmr_text.master.pack(fill=tk.BOTH, expand=True)

        paned.add(left, weight=1)
        paned.add(right, weight=1)
        return tab, svc_text, tmr_text, svc_path_var, tmr_path_var

    def refresh_theme(self, mode: str) -> None:
        """Update all text boxes to match the active light/dark theme."""
        for widget in self._all_text_widgets:
            apply_text_widget_theme(widget, mode)

    def focus_logs_tab(self) -> None:
        """Switch notebook selection to the Recent Logs tab."""
        self._notebook.select(self._logs_tab)

    def get_selected_log_priority(self) -> str:
        """Return currently selected log priority filter."""
        return self._priority_var.get()

    def current_unit_name(self) -> Optional[str]:
        """Return the name of the currently displayed unit, if any."""
        return self._current_unit.name if self._current_unit is not None else None

    def update_unit_meta(
        self, unit: ServiceUnit, is_managed: bool = False
    ) -> None:
        """Refresh header metadata without clearing tabs or interrupting live logs."""
        self._current_unit = unit
        origin = "Custom" if unit.is_custom else "Package"
        self._meta_var.set(
            f"Scope: {unit.scope} | Origin: {origin} | Load: {unit.load_state} | "
            f"Active: {unit.active_state} ({unit.sub_state}) | Boot: {unit.unit_file_state}"
        )
        self._manage_btn.configure(
            text="Remove from List" if is_managed else "Load to List"
        )

    def set_unit(
        self, unit: Optional[ServiceUnit], is_managed: bool = False
    ) -> None:
        """Update panel header and button states for the selected unit."""
        changed = (
            self._current_unit is None
            or unit is None
            or self._current_unit.name != unit.name
            or self._current_unit.scope != unit.scope
        )
        if changed:
            self.stop_live_follow()
            self.set_security_deps_output("", "")

        self._current_unit = unit
        self._has_timer = False
        self._can_delete = False

        if unit is None:
            self._title_var.set("Select a service")
            self._meta_var.set("Click any unit in the list to inspect or control it.")
            self._metrics_var.set("")
            self._timer_meta_var.set("")
            self._manage_btn.configure(text="Load to List")
            self.set_buttons_enabled(False)
            self.set_status_output("")
            self.set_logs_output("")
            self.set_security_deps_output("", "")
            self.set_unit_files_output(".service file", "", ".timer file", "")
            return

        self._title_var.set(unit.name)
        origin = "Custom" if unit.is_custom else "Package"
        self._meta_var.set(
            f"Scope: {unit.scope} | Origin: {origin} | Load: {unit.load_state} | "
            f"Active: {unit.active_state} ({unit.sub_state}) | Boot: {unit.unit_file_state}"
        )
        self._manage_btn.configure(
            text="Remove from List" if is_managed else "Load to List"
        )
        self.set_buttons_enabled(True)

    def set_metrics_text(self, metrics: str) -> None:
        """Display PID, memory, and active-since metrics in the header."""
        self._metrics_var.set(metrics)

    def set_unit_capabilities(
        self, has_timer: bool, can_delete: bool, timer_summary: str = ""
    ) -> None:
        """Enable timer controls and delete button based on detected unit files."""
        self._has_timer = has_timer
        self._can_delete = can_delete
        self._timer_meta_var.set(timer_summary if has_timer else "")
        self.set_buttons_enabled(self._current_unit is not None)

    def set_buttons_enabled(self, enabled: bool) -> None:
        """Enable or disable control buttons."""
        base_state = (
            tk.NORMAL if enabled and self._current_unit is not None else tk.DISABLED
        )
        for btn in self._action_buttons.values():
            btn.configure(state=base_state)
        self._inspect_btn.configure(state=base_state)
        self._manage_btn.configure(state=base_state)
        self._edit_btn.configure(state=base_state)
        self._live_cb.configure(state=base_state)
        self._sec_btn.configure(state=base_state)

        del_state = (
            tk.NORMAL
            if enabled and self._current_unit is not None and self._can_delete
            else tk.DISABLED
        )
        self._delete_btn.configure(state=del_state)

        tmr_state = (
            tk.NORMAL
            if enabled and self._current_unit is not None and self._has_timer
            else tk.DISABLED
        )
        for tbtn in self._timer_buttons.values():
            tbtn.configure(state=tmr_state)

    def set_status_output(self, content: str) -> None:
        self._write_text(self._status_text, content)

    def set_logs_output(self, content: str) -> None:
        self._raw_logs_cache = content
        self._apply_log_filter()

    def set_security_deps_output(self, security_text: str, deps_text: str) -> None:
        self._write_text(self._security_text, security_text)
        self._write_text(self._deps_text, deps_text)

    def set_unit_files_output(
        self,
        service_label: str,
        service_content: str,
        timer_label: str,
        timer_content: str,
    ) -> None:
        self._svc_path_var.set(service_label)
        self._tmr_path_var.set(timer_label)
        self._write_text(self._service_file_text, service_content)
        self._write_text(self._timer_file_text, timer_content)

    def _apply_log_filter(self) -> None:
        if self._live_follow_var.get() and self._live_lines:
            self._raw_logs_cache = "\n".join(self._live_lines)
        needle = self._log_search_var.get().strip().lower()
        if not needle:
            filtered = self._raw_logs_cache
        else:
            lines = [
                line
                for line in self._raw_logs_cache.splitlines()
                if needle in line.lower()
            ]
            filtered = "\n".join(lines)
        self._write_text(self._logs_text, filtered)
        if self._live_follow_var.get():
            self._logs_text.see(tk.END)

    def _on_priority_changed(self, _event: Optional[tk.Event] = None) -> None:
        if self._current_unit is None:
            return
        if self._live_follow_var.get():
            self._restart_live_follow()
        elif self._on_fetch_logs is not None:
            self._on_fetch_logs(self._current_unit.name, self._priority_var.get())

    def _on_live_follow_toggled(self) -> None:
        if self._live_follow_var.get():
            self._restart_live_follow()
        else:
            self.stop_live_follow()

    def _restart_live_follow(self) -> None:
        self._terminate_live_process()
        if self._current_unit is None or self._start_live_logs_fn is None:
            self._live_follow_var.set(False)
            return

        unit_name = self._current_unit.name
        priority = self._priority_var.get()
        try:
            proc = self._start_live_logs_fn(unit_name, priority)
        except Exception as exc:
            self._live_follow_var.set(False)
            messagebox.showerror("Live Logs Error", str(exc), parent=self)
            return

        stop_event = threading.Event()
        line_queue: "queue.Queue[str]" = queue.Queue()
        self._live_proc = proc
        self._live_stop_event = stop_event
        self._live_queue = line_queue
        self._raw_logs_cache = ""
        self._live_lines.clear()
        self._write_text(self._logs_text, "")

        def _reader() -> None:
            assert proc.stdout is not None
            try:
                for line in proc.stdout:
                    if stop_event.is_set():
                        break
                    line_queue.put(line.rstrip("\n"))
            except Exception:
                pass

        thread = threading.Thread(target=_reader, daemon=True)
        thread.start()
        try:
            self._live_poll_after_id = self.after(50, self._poll_live_queue)
        except tk.TclError:
            self._live_poll_after_id = None

    def _poll_live_queue(self) -> None:
        self._live_poll_after_id = None
        if not self._live_follow_var.get() or self._live_proc is None:
            return
        try:
            if not self.winfo_exists():
                return
        except tk.TclError:
            return

        batch: list[str] = []
        for _ in range(200):
            try:
                batch.append(self._live_queue.get_nowait())
            except queue.Empty:
                break
        if batch:
            self._append_live_batch(batch)

        if self._live_follow_var.get() and self._live_proc is not None:
            try:
                self._live_poll_after_id = self.after(50, self._poll_live_queue)
            except tk.TclError:
                self._live_poll_after_id = None

    def _append_live_batch(self, lines: list[str]) -> None:
        if not self._live_follow_var.get() or not lines:
            return
        self._live_lines.extend(lines)
        needle = self._log_search_var.get().strip().lower()
        visible = (
            [ln for ln in lines if needle in ln.lower()] if needle else lines
        )
        if not visible:
            return
        chunk = "\n".join(visible)
        self._logs_text.configure(state=tk.NORMAL)
        if self._logs_text.index("end-1c") != "1.0":
            self._logs_text.insert(tk.END, "\n" + chunk)
        else:
            self._logs_text.insert(tk.END, chunk)
        line_count = int(self._logs_text.index("end-1c").split(".")[0])
        if line_count > self.MAX_LIVE_LOG_LINES:
            excess = line_count - self.MAX_LIVE_LOG_LINES
            self._logs_text.delete("1.0", f"{excess + 1}.0")
        self._logs_text.configure(state=tk.DISABLED)
        self._logs_text.see(tk.END)

    def _terminate_live_process(self) -> None:
        if self._live_poll_after_id is not None:
            try:
                self.after_cancel(self._live_poll_after_id)
            except tk.TclError:
                pass
            self._live_poll_after_id = None

        if self._live_stop_event is not None:
            self._live_stop_event.set()
            self._live_stop_event = None

        proc = self._live_proc
        self._live_proc = None
        if proc is not None:
            def _cleanup() -> None:
                try:
                    proc.terminate()
                except OSError:
                    pass
                try:
                    proc.wait(timeout=1.5)
                except subprocess.TimeoutExpired:
                    try:
                        proc.kill()
                        proc.wait(timeout=1.0)
                    except (OSError, subprocess.TimeoutExpired):
                        pass
                except OSError:
                    pass
                try:
                    if proc.stdout is not None:
                        proc.stdout.close()
                except OSError:
                    pass

            threading.Thread(target=_cleanup, daemon=True).start()

    def stop_live_follow(self) -> None:
        """Stop any running journalctl -f stream and reset checkbox."""
        self._terminate_live_process()
        if hasattr(self, "_live_follow_var"):
            self._live_follow_var.set(False)

    @staticmethod
    def _write_text(widget: tk.Text, content: str) -> None:
        widget.configure(state=tk.NORMAL)
        widget.delete("1.0", tk.END)
        widget.insert("1.0", content)
        widget.configure(state=tk.DISABLED)

    def _export_logs(self) -> None:
        if self._current_unit is None:
            return
        content = self._logs_text.get("1.0", tk.END).strip()
        if not content:
            messagebox.showinfo("No Logs", "There are no logs to export.", parent=self)
            return

        default_name = f"{self._current_unit.short_name}-logs.txt"
        path = filedialog.asksaveasfilename(
            parent=self,
            title="Export Service Logs",
            initialfile=default_name,
            defaultextension=".txt",
            filetypes=[("Text Files", "*.txt"), ("All Files", "*.*")],
        )
        if path:
            try:
                with open(path, "w", encoding="utf-8") as fh:
                    fh.write(content + "\n")
                messagebox.showinfo("Exported", f"Logs saved to {path}", parent=self)
            except OSError as exc:
                messagebox.showerror("Export Failed", str(exc), parent=self)

    def _trigger_action(self, action: ControlAction) -> None:
        if self._current_unit is not None:
            self._on_action(self._current_unit.name, action)

    def _trigger_timer_action(self, action: ControlAction) -> None:
        if self._current_unit is not None:
            self._on_timer_action(
                timer_name_for_service(self._current_unit.name), action
            )

    def _trigger_refresh_details(self) -> None:
        if self._current_unit is not None:
            self._on_refresh_details(self._current_unit.name)

    def _trigger_toggle_managed(self) -> None:
        if self._current_unit is not None:
            self._on_toggle_managed(self._current_unit.name)

    def _trigger_edit_unit(self) -> None:
        if self._current_unit is not None:
            self._on_edit_unit(self._current_unit.name)

    def _trigger_delete_unit(self) -> None:
        if self._current_unit is not None:
            self._on_delete_unit(self._current_unit.name)

    def _trigger_security_deps(self) -> None:
        if self._current_unit is not None and self._on_load_security_deps is not None:
            self._on_load_security_deps(self._current_unit.name)

"""Main Tkinter application window for systemd-gui."""

from pathlib import Path
import subprocess
import tkinter as tk
from tkinter import filedialog, messagebox, ttk
from typing import Callable, List, Optional, Tuple

from core.distro_compat import detect_environment
from core.registry import ManagedServicesRegistry
from core.settings import AppSettings, SettingsStore
from core.systemd_cli import (
    CommandResult,
    ControlAction,
    ScopeType,
    ServiceUnit,
    SystemdClient,
)
from core.unit_file import (
    delete_custom_units,
    export_custom_backup_zip,
    find_unit_file_path,
    get_target_unit_path,
    import_custom_backup_zip,
    install_unit_file_from_disk,
    is_custom_unit_path,
    read_dropin_file,
    read_unit_and_timer_files,
    save_dropin_file,
    save_raw_unit_text,
    timer_name_for_service,
    verify_unit_texts,
)
from gui.theme import apply_theme
from gui.views.import_service_dialog import ImportServiceDialog
from gui.views.service_details import ServiceDetailsPanel
from gui.views.services_table import ServicesTable
from gui.views.split_unit_editor import DropInEditorDialog, UnitEditorDialog
from gui.views.unit_wizard import CreateServiceWizard
from gui.widgets.status_bar import StatusBar
from gui.widgets.tooltip import attach_tooltip
from utils.async_runner import AsyncTaskRunner
from utils.validators import normalize_service_name


class SystemdManagerApp(tk.Tk):
    """Main desktop window for browsing and controlling systemd services."""

    FILTER_OPTIONS = (
        "All",
        "Active",
        "Inactive",
        "Failed",
        "Enabled",
        "Disabled",
    )
    AUTO_REFRESH_OPTIONS = ("Off", "5s", "10s", "30s")

    def __init__(self) -> None:
        super().__init__()
        self.title("Systemd Simple Manager")
        self.geometry("1160x740")
        self.minsize(920, 600)

        self._settings_store = SettingsStore()
        self._settings: AppSettings = self._settings_store.load()
        apply_theme(self, self._settings.theme)

        self._env = detect_environment()
        self._client = SystemdClient(env=self._env)
        self._registry = ManagedServicesRegistry()
        self._runner = AsyncTaskRunner(self)

        self._all_units: List[ServiceUnit] = []
        self._scope_var = tk.StringVar(value="system")
        self._search_var = tk.StringVar()
        self._filter_var = tk.StringVar(value="All")
        self._auto_refresh_var = tk.StringVar(
            value=self._format_refresh_label(self._settings.auto_refresh_sec)
        )
        self._auto_refresh_after_id: Optional[str] = None
        self._suppress_scope_refresh = False
        self._in_quiet_refresh = False
        self._refresh_in_progress = False
        self._refresh_generation = 0
        self._details_generation = 0

        self._build_ui()
        self._bind_events()

        if not self._env.is_systemd_available:
            self._status_bar.set_message("Error: systemctl not found on this system.")
            for w in (
                self._new_btn,
                self._load_btn,
                self._restore_btn,
                self._refresh_btn,
                self._auto_combo,
            ):
                w.configure(state=tk.DISABLED)
            messagebox.showerror(
                "systemd Not Found",
                "The 'systemctl' binary was not found. This application requires systemd.",
            )
            return

        self._status_bar.set_environment_info(
            f"{self._env.pretty_name} ({self._env.distro_id})"
        )
        self.refresh_services()
        self._schedule_auto_refresh()

    @staticmethod
    def _format_refresh_label(seconds: int) -> str:
        mapping = {5: "5s", 10: "10s", 30: "30s"}
        return mapping.get(seconds, "Off")

    @staticmethod
    def _parse_refresh_label(label: str) -> int:
        mapping = {"Off": 0, "5s": 5, "10s": 10, "30s": 30}
        return mapping.get(label, 0)

    def _build_ui(self) -> None:
        toolbar = ttk.Frame(self, padding=(10, 8))
        toolbar.pack(fill=tk.X)

        ttk.Label(toolbar, text="Scope:").pack(side=tk.LEFT, padx=(0, 4))
        scope_combo = ttk.Combobox(
            toolbar,
            textvariable=self._scope_var,
            values=("system", "user"),
            state="readonly",
            width=7,
        )
        scope_combo.pack(side=tk.LEFT, padx=(0, 8))
        attach_tooltip(
            scope_combo,
            "Switch between system-wide services and your personal user session services.",
        )

        ttk.Label(toolbar, text="Search All:").pack(side=tk.LEFT, padx=(0, 4))
        self._search_entry = ttk.Entry(toolbar, textvariable=self._search_var, width=20)
        self._search_entry.pack(side=tk.LEFT, padx=(0, 8))
        attach_tooltip(
            self._search_entry,
            "Ctrl+F: Leave empty to view managed services. Type to search all services.",
        )

        ttk.Label(toolbar, text="Filter:").pack(side=tk.LEFT, padx=(0, 4))
        filter_combo = ttk.Combobox(
            toolbar,
            textvariable=self._filter_var,
            values=self.FILTER_OPTIONS,
            state="readonly",
            width=9,
        )
        filter_combo.pack(side=tk.LEFT, padx=(0, 10))
        attach_tooltip(filter_combo, "Filter displayed services by active or boot state.")

        self._new_btn = ttk.Button(
            toolbar,
            text="+ New Service",
            style="Accent.TButton",
            command=self._open_create_wizard,
        )
        self._new_btn.pack(side=tk.LEFT, padx=(0, 5))
        attach_tooltip(
            self._new_btn,
            "Ctrl+N: Open the split-view wizard to create a new .service and optional .timer unit.",
        )

        self._load_btn = ttk.Button(
            toolbar,
            text="Load Existing",
            command=self._open_import_dialog,
        )
        self._load_btn.pack(side=tk.LEFT, padx=(0, 5))
        attach_tooltip(
            self._load_btn,
            "Import existing systemd services or install a .service file from disk.",
        )

        backup_btn = ttk.Button(
            toolbar,
            text="Backup",
            command=self._export_backup_zip,
        )
        backup_btn.pack(side=tk.LEFT, padx=(0, 4))
        attach_tooltip(
            backup_btn,
            "Export all custom .service/.timer units and managed list to a .zip backup.",
        )

        self._restore_btn = ttk.Button(
            toolbar,
            text="Restore",
            command=self._import_backup_zip,
        )
        self._restore_btn.pack(side=tk.LEFT, padx=(0, 8))
        attach_tooltip(
            self._restore_btn,
            "Restore custom .service/.timer units from a .zip backup into the active scope.",
        )

        self._refresh_btn = ttk.Button(
            toolbar, text="Refresh", command=self.refresh_services
        )
        self._refresh_btn.pack(side=tk.RIGHT)
        attach_tooltip(self._refresh_btn, "F5: Reload the service list from systemd.")

        self._theme_btn = ttk.Button(
            toolbar,
            text="Light Mode" if self._settings.theme == "dark" else "Dark Mode",
            command=self._toggle_theme,
        )
        self._theme_btn.pack(side=tk.RIGHT, padx=(0, 6))
        attach_tooltip(self._theme_btn, "Toggle between Light and Dark theme.")

        self._auto_combo = ttk.Combobox(
            toolbar,
            textvariable=self._auto_refresh_var,
            values=self.AUTO_REFRESH_OPTIONS,
            state="readonly",
            width=5,
        )
        self._auto_combo.pack(side=tk.RIGHT, padx=(0, 6))
        self._auto_combo.bind("<<ComboboxSelected>>", self._on_auto_refresh_changed)
        attach_tooltip(self._auto_combo, "Automatically refresh service states every N seconds.")
        ttk.Label(toolbar, text="Auto:").pack(side=tk.RIGHT, padx=(0, 3))

        paned = ttk.PanedWindow(self, orient=tk.VERTICAL)
        paned.pack(fill=tk.BOTH, expand=True, padx=10, pady=(0, 4))

        self._table = ServicesTable(
            paned,
            on_select=self._on_service_selected,
            context_actions={
                "start": lambda u: self._on_control_action(u.name, "start"),
                "stop": lambda u: self._on_control_action(u.name, "stop"),
                "restart": lambda u: self._on_control_action(u.name, "restart"),
                "edit": lambda u: self._open_edit_dialog(u.name),
                "logs": lambda u: self._view_logs_for_unit(u.name),
            },
        )
        self._details = ServiceDetailsPanel(
            paned,
            on_action=self._on_control_action,
            on_timer_action=self._on_timer_control_action,
            on_refresh_details=self._load_unit_details,
            on_toggle_managed=self._toggle_managed_service,
            on_edit_unit=self._open_edit_dialog,
            on_delete_unit=self._handle_delete_unit,
            on_fetch_logs=self._fetch_logs_only,
            start_live_logs_fn=self._start_live_logs,
            on_load_security_deps=self._load_security_and_deps,
        )

        paned.add(self._table, weight=3)
        paned.add(self._details, weight=2)

        self._status_bar = StatusBar(self)
        self._status_bar.pack(fill=tk.X, side=tk.BOTTOM)

    def _bind_events(self) -> None:
        self._scope_var.trace_add("write", lambda *_: self._on_scope_changed())
        self._search_var.trace_add("write", lambda *_: self._apply_filters())
        self._filter_var.trace_add("write", lambda *_: self._apply_filters())

        self.bind("<F5>", lambda _e: self.refresh_services())
        self.bind("<Control-f>", lambda _e: self._focus_search())
        self.bind("<Control-n>", lambda _e: self._open_create_wizard())
        self.protocol("WM_DELETE_WINDOW", self._on_close)

    def _on_close(self) -> None:
        if self._auto_refresh_after_id is not None:
            try:
                self.after_cancel(self._auto_refresh_after_id)
            except tk.TclError:
                pass
        self._details.stop_live_follow()
        self.destroy()

    def _focus_search(self) -> None:
        self._search_entry.focus_set()
        self._search_entry.select_range(0, tk.END)

    def _toggle_theme(self) -> None:
        new_mode = "light" if self._settings.theme == "dark" else "dark"
        self._settings.theme = new_mode
        self._settings_store.save(self._settings)
        apply_theme(self, new_mode)
        self._table.refresh_theme()
        self._details.refresh_theme(new_mode)
        self._theme_btn.configure(
            text="Light Mode" if new_mode == "dark" else "Dark Mode"
        )

    def _on_auto_refresh_changed(self, _event: Optional[tk.Event] = None) -> None:
        seconds = self._parse_refresh_label(self._auto_refresh_var.get())
        self._settings.auto_refresh_sec = seconds
        self._settings_store.save(self._settings)
        self._schedule_auto_refresh()

    def _schedule_auto_refresh(self) -> None:
        if self._auto_refresh_after_id is not None:
            try:
                self.after_cancel(self._auto_refresh_after_id)
            except tk.TclError:
                pass
            self._auto_refresh_after_id = None

        seconds = self._settings.auto_refresh_sec
        if seconds > 0:
            self._auto_refresh_after_id = self.after(
                seconds * 1000, self._auto_refresh_tick
            )

    def _auto_refresh_tick(self) -> None:
        self._auto_refresh_after_id = None
        if not self._refresh_in_progress:
            self.refresh_services(quiet=True)
        self._schedule_auto_refresh()

    def _on_scope_changed(self) -> None:
        if not self._suppress_scope_refresh:
            self.refresh_services()

    def _current_scope(self) -> ScopeType:
        value = self._scope_var.get()
        return "user" if value == "user" else "system"

    def refresh_services(
        self, preserve_unit: Optional[str] = None, quiet: bool = False
    ) -> None:
        """Fetch service units in the background and update the table."""
        scope = self._current_scope()
        self._refresh_generation += 1
        gen = self._refresh_generation
        self._refresh_in_progress = True
        if not quiet:
            self._refresh_btn.configure(state=tk.DISABLED)
            self._status_bar.set_message(f"Loading {scope} services...")

        def _task() -> List[ServiceUnit]:
            return self._client.list_services(scope=scope)

        def _on_done(units: List[ServiceUnit]) -> None:
            if gen != self._refresh_generation or self._current_scope() != scope:
                return
            self._refresh_in_progress = False
            self._all_units = units
            self._refresh_btn.configure(state=tk.NORMAL)
            self._in_quiet_refresh = quiet
            try:
                self._apply_filters(
                    preserve_unit=preserve_unit,
                    scroll_to_selection=not quiet,
                )
                if quiet:
                    selected = self._table.get_selected_unit()
                    if selected is not None and self._details.current_unit_name() == selected.name:
                        self._details.update_unit_meta(
                            selected,
                            is_managed=self._registry.is_managed(selected.name, scope),
                        )
            finally:
                self._in_quiet_refresh = False

        def _on_error(exc: Exception) -> None:
            if gen != self._refresh_generation or self._current_scope() != scope:
                return
            self._refresh_in_progress = False
            self._refresh_btn.configure(state=tk.NORMAL)
            if not quiet:
                self._status_bar.set_message(f"Failed to load services: {exc}")

        self._runner.submit(_task, on_success=_on_done, on_error=_on_error)

    def _apply_filters(self, preserve_unit: Optional[str] = None, scroll_to_selection: bool = True) -> None:
        """Show only managed services by default; search all services when query is non-empty."""
        scope = self._current_scope()
        query = self._search_var.get().strip().lower()
        mode = self._filter_var.get()
        managed_names = self._registry.get_names(scope)

        if preserve_unit is None:
            selected = self._table.get_selected_unit()
            preserve_unit = selected.name if selected else None

        filtered: List[ServiceUnit] = []
        for unit in self._all_units:
            if not query and unit.name not in managed_names:
                continue

            if query and (
                query not in unit.name.lower()
                and query not in unit.description.lower()
            ):
                continue

            if mode == "Active" and unit.active_state != "active":
                continue
            if mode == "Inactive" and unit.active_state != "inactive":
                continue
            if mode == "Failed" and unit.active_state != "failed":
                continue
            if mode == "Enabled" and unit.unit_file_state != "enabled":
                continue
            if mode == "Disabled" and unit.unit_file_state != "disabled":
                continue

            filtered.append(unit)

        empty_msg = ""
        if not filtered:
            if query:
                empty_msg = f"No {scope} services matched '{query}'."
            elif not managed_names:
                empty_msg = (
                    f"No managed {scope} services yet.\n"
                    "Click '+ New Service', 'Load Existing', or type in 'Search All' above to browse all services."
                )
            else:
                empty_msg = f"No managed {scope} services match filter '{mode}'."

        self._table.set_units(
            filtered,
            preserve_unit=preserve_unit,
            empty_message=empty_msg,
            scroll_to_selection=scroll_to_selection,
            notify_select=not self._in_quiet_refresh,
        )

        if query:
            self._status_bar.set_message(
                f"Search found {len(filtered)} matching {scope} services."
            )
        elif not managed_names:
            self._status_bar.set_message(
                "No managed services yet. Use '+ New Service', 'Load Existing', or Search."
            )
        else:
            self._status_bar.set_message(
                f"Showing {len(filtered)} managed {scope} services."
            )

    def _run_verify_then(
        self,
        unit_name: str,
        scope: ScopeType,
        service_text: str,
        timer_text: Optional[str],
        on_proceed: Callable[[], None],
        on_cancel: Optional[Callable[[], None]] = None,
        parent_window: Optional[tk.Misc] = None,
    ) -> None:
        """Run systemd-analyze verify asynchronously before saving."""
        self._status_bar.set_message(f"Verifying {unit_name}...")

        def _verify_task() -> Tuple[bool, str]:
            return verify_unit_texts(
                unit_name, service_text, timer_text, scope, self._env
            )

        def _on_verified(res: Tuple[bool, str]) -> None:
            ok, verify_out = res
            if not ok:
                msg_parent = (
                    parent_window
                    if parent_window is not None and parent_window.winfo_exists()
                    else self
                )
                proceed = messagebox.askyesno(
                    "systemd-analyze verify Warning",
                    f"Verification reported the following:\n\n{verify_out}\n\nSave anyway?",
                    parent=msg_parent,
                )
                if not proceed:
                    self._status_bar.set_message("Save cancelled after verification.")
                    if on_cancel is not None:
                        on_cancel()
                    return
            on_proceed()

        def _on_verify_err(_exc: Exception) -> None:
            on_proceed()

        self._runner.submit(
            _verify_task, on_success=_on_verified, on_error=_on_verify_err
        )

    def _open_create_wizard(self) -> None:
        if not self._env.is_systemd_available:
            return
        wizard: Optional[CreateServiceWizard] = None
        wizard = CreateServiceWizard(
            self,
            default_scope=self._current_scope(),
            on_submit=lambda n, s, sv, tm, st: self._handle_create_service(
                n, s, sv, tm, st, dialog=wizard
            ),
        )

    def _handle_create_service(
        self,
        unit_name: str,
        scope: ScopeType,
        service_text: str,
        timer_text: Optional[str],
        start_now: bool,
        dialog: Optional[CreateServiceWizard] = None,
    ) -> None:
        def _restore_dialog() -> None:
            if dialog is not None and dialog.winfo_exists():
                dialog.set_busy(False)

        def _msg_parent() -> tk.Misc:
            return dialog if dialog is not None and dialog.winfo_exists() else self

        def _do_save() -> None:
            self._status_bar.set_message(f"Creating {unit_name}...")

            def _task() -> CommandResult:
                target_to_start: Optional[str] = None
                if start_now:
                    target_to_start = (
                        timer_name_for_service(unit_name) if timer_text else unit_name
                    )
                return save_raw_unit_text(
                    service_name=unit_name,
                    service_content=service_text,
                    timer_content=timer_text,
                    scope=scope,
                    client=self._client,
                    enable_and_start_target=target_to_start,
                )

            def _on_done(res: CommandResult) -> None:
                file_exists = get_target_unit_path(
                    unit_name, scope, self._env, is_timer=False
                ).is_file()
                if res.success or file_exists:
                    self._registry.add(unit_name, scope, origin="created")

                if res.cancelled:
                    self._status_bar.set_message("Authentication cancelled by user.")
                    _restore_dialog()
                    if file_exists:
                        self.refresh_services(preserve_unit=unit_name)
                    return

                if res.success:
                    if dialog is not None and dialog.winfo_exists():
                        dialog.destroy()
                    if self._current_scope() != scope:
                        self._suppress_scope_refresh = True
                        try:
                            self._scope_var.set(scope)
                        finally:
                            self._suppress_scope_refresh = False
                    self._status_bar.set_message(f"Created {unit_name} successfully.")
                    self.refresh_services(preserve_unit=unit_name)
                else:
                    err_msg = (
                        res.stderr.strip()
                        or f"Command exited with code {res.returncode}."
                    )
                    self._status_bar.set_message(f"Failed to create {unit_name}.")
                    _restore_dialog()
                    if file_exists:
                        self.refresh_services(preserve_unit=unit_name)
                    messagebox.showerror(
                        "Create Service Failed", err_msg, parent=_msg_parent()
                    )

            def _on_error(exc: Exception) -> None:
                self._status_bar.set_message(f"Error creating service: {exc}")
                _restore_dialog()
                messagebox.showerror(
                    "Unexpected Error", str(exc), parent=_msg_parent()
                )

            self._runner.submit(_task, on_success=_on_done, on_error=_on_error)

        self._run_verify_then(
            unit_name,
            scope,
            service_text,
            timer_text,
            _do_save,
            on_cancel=_restore_dialog,
            parent_window=dialog,
        )

    def _open_edit_dialog(self, unit_name: str) -> None:
        scope = self._current_scope()
        try:
            svc_path, svc_text, _, tmr_text = read_unit_and_timer_files(
                unit_name, scope, self._env, raise_on_error=True
            )
        except OSError as exc:
            messagebox.showerror(
                "Cannot Read Unit File",
                f"Unable to read unit files for '{unit_name}':\n{exc}",
                parent=self,
            )
            return
        if svc_path is not None and not is_custom_unit_path(svc_path, scope, self._env):
            target_dir = (
                self._env.user_units_dir
                if scope == "user"
                else self._env.system_custom_dir
            )
            choice = messagebox.askyesnocancel(
                "Package Service — Choose Edit Mode",
                f"'{unit_name}' is a package-managed service:\n{svc_path}\n\n"
                "• Yes: Edit a safe Drop-in Override (override.conf) [Recommended]\n"
                f"• No: Copy & edit the full unit file in {target_dir}/\n"
                "• Cancel: Do nothing",
                parent=self,
            )
            if choice is None:
                return
            if choice is True:
                dropin_path, starter = read_dropin_file(unit_name, scope, self._env)
                dropin_dlg: Optional[DropInEditorDialog] = None
                dropin_dlg = DropInEditorDialog(
                    self,
                    unit_name=unit_name,
                    scope=scope,
                    dropin_path=str(dropin_path),
                    initial_content=starter,
                    on_save=lambda u, sc, cnt: self._handle_save_dropin(
                        u, sc, cnt, dialog=dropin_dlg
                    ),
                )
                return

        unit_dlg: Optional[UnitEditorDialog] = None
        unit_dlg = UnitEditorDialog(
            self,
            unit_name=unit_name,
            scope=scope,
            service_raw=svc_text,
            timer_raw=tmr_text,
            on_save=lambda u, sc, sv, tm: self._handle_save_edited_unit(
                u, sc, sv, tm, dialog=unit_dlg
            ),
        )

    def _handle_save_dropin(
        self,
        unit_name: str,
        scope: ScopeType,
        content: str,
        dialog: Optional[DropInEditorDialog] = None,
    ) -> None:
        self._status_bar.set_message(f"Saving override for {unit_name}...")

        def _restore_dialog() -> None:
            if dialog is not None and dialog.winfo_exists():
                dialog.set_busy(False)

        def _msg_parent() -> tk.Misc:
            return dialog if dialog is not None and dialog.winfo_exists() else self

        def _task() -> CommandResult:
            return save_dropin_file(unit_name, content, scope, self._client)

        def _on_done(res: CommandResult) -> None:
            if res.cancelled:
                self._status_bar.set_message("Authentication cancelled by user.")
                _restore_dialog()
                return
            if res.success:
                if dialog is not None and dialog.winfo_exists():
                    dialog.destroy()
                self._status_bar.set_message(
                    f"Saved drop-in override for {unit_name} and reloaded systemd."
                )
                self._load_unit_details(unit_name)
            else:
                err_msg = (
                    res.stderr.strip()
                    or f"Command exited with code {res.returncode}."
                )
                self._status_bar.set_message(f"Failed to save override for {unit_name}.")
                _restore_dialog()
                messagebox.showerror(
                    "Save Override Failed", err_msg, parent=_msg_parent()
                )

        def _on_error(exc: Exception) -> None:
            self._status_bar.set_message(f"Error saving override: {exc}")
            _restore_dialog()
            messagebox.showerror("Unexpected Error", str(exc), parent=_msg_parent())

        self._runner.submit(_task, on_success=_on_done, on_error=_on_error)

    def _handle_save_edited_unit(
        self,
        unit_name: str,
        scope: ScopeType,
        service_text: str,
        timer_text: Optional[str],
        dialog: Optional[UnitEditorDialog] = None,
    ) -> None:
        def _restore_dialog() -> None:
            if dialog is not None and dialog.winfo_exists():
                dialog.set_busy(False)

        def _msg_parent() -> tk.Misc:
            return dialog if dialog is not None and dialog.winfo_exists() else self

        def _do_save() -> None:
            self._status_bar.set_message(f"Saving {unit_name}...")

            def _task() -> CommandResult:
                return save_raw_unit_text(
                    service_name=unit_name,
                    service_content=service_text,
                    timer_content=timer_text,
                    scope=scope,
                    client=self._client,
                    remove_disabled_timer=True,
                )

            def _on_done(res: CommandResult) -> None:
                if res.cancelled:
                    self._status_bar.set_message("Authentication cancelled by user.")
                    _restore_dialog()
                    return

                if res.success:
                    if dialog is not None and dialog.winfo_exists():
                        dialog.destroy()
                    self._status_bar.set_message(
                        f"Saved {unit_name} and reloaded systemd."
                    )
                    self.refresh_services(preserve_unit=unit_name)
                    self._load_unit_details(unit_name)
                else:
                    err_msg = (
                        res.stderr.strip()
                        or f"Command exited with code {res.returncode}."
                    )
                    self._status_bar.set_message(f"Failed to save {unit_name}.")
                    _restore_dialog()
                    messagebox.showerror("Save Failed", err_msg, parent=_msg_parent())

            def _on_error(exc: Exception) -> None:
                self._status_bar.set_message(f"Error saving unit: {exc}")
                _restore_dialog()
                messagebox.showerror("Unexpected Error", str(exc), parent=_msg_parent())

            self._runner.submit(_task, on_success=_on_done, on_error=_on_error)

        self._run_verify_then(
            unit_name,
            scope,
            service_text,
            timer_text,
            _do_save,
            on_cancel=_restore_dialog,
            parent_window=dialog,
        )

    def _handle_delete_unit(self, unit_name: str) -> None:
        scope = self._current_scope()
        confirmed = messagebox.askyesno(
            "Delete Custom Service",
            f"Stop, disable, and permanently delete custom unit files for '{unit_name}' ({scope})?",
            parent=self,
        )
        if not confirmed:
            return

        self._details.set_buttons_enabled(False)
        self._status_bar.set_message(f"Deleting {unit_name}...")

        def _task() -> CommandResult:
            return delete_custom_units(unit_name, scope, self._client)

        def _on_done(res: CommandResult) -> None:
            self._details.set_buttons_enabled(True)
            if res.cancelled:
                self._status_bar.set_message("Authentication cancelled by user.")
                return

            if res.success:
                self._registry.remove(unit_name, scope)
                self._status_bar.set_message(f"Deleted custom unit {unit_name}.")
                self.refresh_services()
            else:
                err_msg = (
                    res.stderr.strip()
                    or f"Command exited with code {res.returncode}."
                )
                self._status_bar.set_message(f"Failed to delete {unit_name}.")
                messagebox.showerror("Delete Failed", err_msg)

        def _on_error(exc: Exception) -> None:
            self._details.set_buttons_enabled(True)
            self._status_bar.set_message(f"Error deleting unit: {exc}")
            messagebox.showerror("Unexpected Error", str(exc))

        self._runner.submit(_task, on_success=_on_done, on_error=_on_error)

    def _export_backup_zip(self) -> None:
        path = filedialog.asksaveasfilename(
            parent=self,
            title="Export Custom Services Backup",
            initialfile="systemd-gui-backup.zip",
            defaultextension=".zip",
            filetypes=[("Zip Archives", "*.zip")],
        )
        if not path:
            return
        self._status_bar.set_message("Exporting custom units backup...")

        def _task() -> Tuple[int, List[str]]:
            skipped: List[str] = []
            count = export_custom_backup_zip(
                Path(path),
                self._env,
                self._registry.storage_path,
                skipped_out=skipped,
            )
            return count, skipped

        def _on_done(result: Tuple[int, List[str]]) -> None:
            count, skipped = result
            self._status_bar.set_message(f"Exported {count} unit file(s) to {path}.")
            msg = f"Saved {count} custom unit file(s) to:\n{path}"
            if skipped:
                msg += f"\n\nNote: {len(skipped)} file(s) were skipped due to read permissions."
            messagebox.showinfo("Backup Complete", msg, parent=self)

        def _on_error(exc: Exception) -> None:
            self._status_bar.set_message(f"Backup failed: {exc}")
            messagebox.showerror("Backup Failed", str(exc), parent=self)

        self._runner.submit(_task, on_success=_on_done, on_error=_on_error)

    def _import_backup_zip(self) -> None:
        path = filedialog.askopenfilename(
            parent=self,
            title="Restore Custom Services Backup",
            filetypes=[("Zip Archives", "*.zip"), ("All Files", "*.*")],
        )
        if not path:
            return
        scope = self._current_scope()
        self._status_bar.set_message(f"Restoring {scope} units from backup...")

        def _task() -> Tuple[CommandResult, List[str]]:
            return import_custom_backup_zip(Path(path), scope, self._client)

        def _on_done(res_tuple: Tuple[CommandResult, List[str]]) -> None:
            res, imported_services = res_tuple
            if res.cancelled:
                self._status_bar.set_message("Authentication cancelled by user.")
                return
            if res.success:
                for svc in imported_services:
                    self._registry.add(svc, scope, origin="imported")
                self._status_bar.set_message(
                    f"Restored {len(imported_services)} {scope} service(s)."
                )
                self.refresh_services()
            else:
                err_msg = (
                    res.stderr.strip()
                    or f"Command exited with code {res.returncode}."
                )
                messagebox.showerror("Restore Failed", err_msg, parent=self)

        def _on_error(exc: Exception) -> None:
            self._status_bar.set_message(f"Restore failed: {exc}")
            messagebox.showerror("Restore Failed", str(exc), parent=self)

        self._runner.submit(_task, on_success=_on_done, on_error=_on_error)

    def _open_import_dialog(self) -> None:
        scope = self._current_scope()
        managed = self._registry.get_names(scope)
        ImportServiceDialog(
            self,
            units=self._all_units,
            already_managed=managed,
            scope=scope,
            on_import=self._handle_import_services,
            on_import_file=self._handle_import_file,
        )

    def _handle_import_services(self, unit_names: List[str]) -> None:
        scope = self._current_scope()
        added_count = 0
        for name in unit_names:
            if self._registry.add(name, scope, origin="imported"):
                added_count += 1

        last_unit = unit_names[-1] if unit_names else None
        self._apply_filters(preserve_unit=last_unit)
        self._status_bar.set_message(
            f"Loaded {added_count} service(s) into {scope} list."
        )

    def _handle_import_file(self, source_path: Path) -> None:
        """Install an external .service file into systemd if needed, then track it."""
        scope = self._current_scope()
        unit_name = normalize_service_name(source_path.name)
        existing = find_unit_file_path(unit_name, scope, self._env)

        if existing is not None:
            try:
                if existing.resolve() == source_path.resolve():
                    self._handle_import_services([unit_name])
                    return
            except OSError:
                pass

        self._status_bar.set_message(f"Installing {unit_name} into systemd...")

        def _task() -> Tuple[CommandResult, str]:
            return install_unit_file_from_disk(source_path, scope, self._client)

        def _on_done(res_tuple: Tuple[CommandResult, str]) -> None:
            res, installed_name = res_tuple
            if res.cancelled:
                self._status_bar.set_message("Authentication cancelled by user.")
                return
            if res.success:
                self._registry.add(installed_name, scope, origin="imported")
                self._status_bar.set_message(
                    f"Installed and loaded {installed_name}."
                )
                self.refresh_services(preserve_unit=installed_name)
            else:
                err_msg = (
                    res.stderr.strip()
                    or f"Command exited with code {res.returncode}."
                )
                self._status_bar.set_message(f"Failed to install {installed_name}.")
                messagebox.showerror("Install Failed", err_msg)

        def _on_error(exc: Exception) -> None:
            self._status_bar.set_message(f"Error installing unit: {exc}")
            messagebox.showerror("Unexpected Error", str(exc))

        self._runner.submit(_task, on_success=_on_done, on_error=_on_error)

    def _toggle_managed_service(self, unit_name: str) -> None:
        scope = self._current_scope()
        if self._registry.is_managed(unit_name, scope):
            self._registry.remove(unit_name, scope)
            self._status_bar.set_message(f"Removed {unit_name} from managed list.")
        else:
            self._registry.add(unit_name, scope, origin="imported")
            self._status_bar.set_message(f"Loaded {unit_name} into managed list.")

        self._apply_filters(preserve_unit=unit_name)
        selected = self._table.get_selected_unit()
        self._details.set_unit(
            selected,
            is_managed=self._registry.is_managed(selected.name, scope)
            if selected
            else False,
        )

    def _view_logs_for_unit(self, unit_name: str) -> None:
        self._details.focus_logs_tab()
        self._load_unit_details(unit_name)

    def _on_service_selected(self, unit: Optional[ServiceUnit]) -> None:
        scope = self._current_scope()
        is_managed = (
            self._registry.is_managed(unit.name, scope) if unit is not None else False
        )
        if (
            self._in_quiet_refresh
            and unit is not None
            and self._details.current_unit_name() == unit.name
        ):
            self._details.update_unit_meta(unit, is_managed=is_managed)
            return

        self._details.set_unit(unit, is_managed=is_managed)
        if unit is not None:
            self._load_unit_details(unit.name)

    def _fetch_logs_only(self, unit_name: str, priority: str) -> None:
        scope = self._current_scope()
        self._details.set_logs_output("Loading logs...")

        def _task() -> CommandResult:
            return self._client.get_service_logs(
                unit_name, lines=100, scope=scope, priority=priority
            )

        def _on_done(logs_res: CommandResult) -> None:
            current = self._table.get_selected_unit()
            if (
                current is None
                or current.name != unit_name
                or self._current_scope() != scope
            ):
                return
            logs_text = (
                logs_res.stdout.strip()
                or logs_res.stderr.strip()
                or "No journal logs found for this unit."
            )
            self._details.set_logs_output(logs_text)

        def _on_error(exc: Exception) -> None:
            current = self._table.get_selected_unit()
            if (
                current is None
                or current.name != unit_name
                or self._current_scope() != scope
            ):
                return
            self._details.set_logs_output(f"Failed to load logs: {exc}")

        self._runner.submit(_task, on_success=_on_done, on_error=_on_error)

    def _start_live_logs(self, unit_name: str, priority: str) -> subprocess.Popen:
        return self._client.start_live_logs_process(
            unit_name, scope=self._current_scope(), priority=priority
        )

    def _load_security_and_deps(self, unit_name: str) -> None:
        scope = self._current_scope()
        self._details.set_security_deps_output(
            "Running systemd-analyze security...", "Loading dependencies..."
        )

        def _task() -> Tuple[str, str]:
            sec = self._client.get_security_analysis(unit_name, scope=scope)
            deps = self._client.get_dependencies(unit_name, scope=scope)
            return sec, deps

        def _on_done(res: Tuple[str, str]) -> None:
            current = self._table.get_selected_unit()
            if (
                current is None
                or current.name != unit_name
                or self._current_scope() != scope
            ):
                return
            self._details.set_security_deps_output(res[0], res[1])

        def _on_error(exc: Exception) -> None:
            current = self._table.get_selected_unit()
            if (
                current is None
                or current.name != unit_name
                or self._current_scope() != scope
            ):
                return
            self._details.set_security_deps_output(str(exc), str(exc))

        self._runner.submit(_task, on_success=_on_done, on_error=_on_error)

    def _load_unit_details(self, unit_name: str) -> None:
        """Load status, metrics, logs, timer summary, and unit files asynchronously."""
        scope = self._current_scope()
        self._details_generation += 1
        gen = self._details_generation
        priority = self._details.get_selected_log_priority()
        self._details.set_status_output("Loading status...")
        self._details.set_metrics_text("Loading metrics...")
        self._details.set_logs_output("Loading recent logs...")
        self._details.set_unit_files_output(
            ".service file", "Loading...", ".timer file", "Loading..."
        )

        def _task() -> Tuple[
            CommandResult,
            CommandResult,
            Tuple[Optional[Path], str, Optional[Path], str],
            str,
            str,
        ]:
            status_res = self._client.get_service_status_text(unit_name, scope=scope)
            logs_res = self._client.get_service_logs(
                unit_name, lines=100, scope=scope, priority=priority
            )
            files_data = read_unit_and_timer_files(unit_name, scope, self._env)
            tmr_path = files_data[2]
            timer_summary = (
                self._client.get_timer_summary(
                    timer_name_for_service(unit_name), scope=scope
                )
                if tmr_path is not None
                else ""
            )
            metrics = self._client.get_service_metrics(unit_name, scope=scope)
            return status_res, logs_res, files_data, timer_summary, metrics

        def _on_done(
            results: Tuple[
                CommandResult,
                CommandResult,
                Tuple[Optional[Path], str, Optional[Path], str],
                str,
                str,
            ]
        ) -> None:
            current = self._table.get_selected_unit()
            if (
                gen != self._details_generation
                or self._current_scope() != scope
                or current is None
                or current.name != unit_name
            ):
                return

            (
                status_res,
                logs_res,
                (svc_path, svc_text, tmr_path, tmr_text),
                timer_summary,
                metrics,
            ) = results
            status_text = (
                status_res.stdout.strip()
                or status_res.stderr.strip()
                or "No status output available."
            )
            logs_text = (
                logs_res.stdout.strip()
                or logs_res.stderr.strip()
                or "No journal logs found for this unit."
            )

            svc_label = str(svc_path) if svc_path else "Service file not found"
            tmr_label = str(tmr_path) if tmr_path else "No matching .timer file"
            self._details.set_status_output(status_text)
            self._details.set_metrics_text(metrics)
            self._details.set_logs_output(logs_text)
            self._details.set_unit_files_output(
                svc_label,
                svc_text or "No .service file content found.",
                tmr_label,
                tmr_text or "No .timer file exists for this service.",
            )
            self._details.set_unit_capabilities(
                has_timer=(tmr_path is not None),
                can_delete=is_custom_unit_path(svc_path, scope, self._env),
                timer_summary=timer_summary,
            )

        def _on_error(exc: Exception) -> None:
            current = self._table.get_selected_unit()
            if (
                gen != self._details_generation
                or self._current_scope() != scope
                or current is None
                or current.name != unit_name
            ):
                return
            err_text = f"Failed to load unit details: {exc}"
            self._details.set_status_output(err_text)
            self._details.set_metrics_text("")
            self._details.set_logs_output(err_text)
            self._details.set_unit_files_output(
                ".service file", err_text, ".timer file", err_text
            )
            self._status_bar.set_message(err_text)

        self._runner.submit(_task, on_success=_on_done, on_error=_on_error)

    def _on_control_action(self, unit_name: str, action: ControlAction) -> None:
        self._execute_unit_action(unit_name, action, preserve_unit=unit_name)

    def _on_timer_control_action(self, timer_name: str, action: ControlAction) -> None:
        selected = self._table.get_selected_unit()
        preserve = selected.name if selected else None
        self._execute_unit_action(timer_name, action, preserve_unit=preserve)

    def _execute_unit_action(
        self,
        target_unit: str,
        action: ControlAction,
        preserve_unit: Optional[str],
    ) -> None:
        """Execute a systemctl control action on a service or timer unit."""
        scope = self._current_scope()
        self._details.set_buttons_enabled(False)
        self._status_bar.set_message(f"Running '{action}' on {target_unit}...")

        def _task() -> CommandResult:
            return self._client.control_service(target_unit, action, scope=scope)

        def _on_done(res: CommandResult) -> None:
            self._details.set_buttons_enabled(True)
            if res.cancelled:
                self._status_bar.set_message("Authentication cancelled by user.")
                return

            if res.success:
                self._status_bar.set_message(
                    f"Action '{action}' succeeded on {target_unit}."
                )
                self.refresh_services(preserve_unit=preserve_unit)
            else:
                err_msg = (
                    res.stderr.strip()
                    or f"Command exited with code {res.returncode}."
                )
                self._status_bar.set_message(f"Action '{action}' failed.")
                messagebox.showerror("Operation Failed", err_msg)

        def _on_error(exc: Exception) -> None:
            self._details.set_buttons_enabled(True)
            self._status_bar.set_message(f"Error: {exc}")
            messagebox.showerror("Unexpected Error", str(exc))

        self._runner.submit(_task, on_success=_on_done, on_error=_on_error)

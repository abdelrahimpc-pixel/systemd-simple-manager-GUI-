"""Reusable split-view editor for .service (left) and .timer (right) configurations."""

import tkinter as tk
from tkinter import filedialog, messagebox, ttk
from typing import Callable, Dict, List, Optional, Tuple

from core.systemd_cli import ScopeType, SystemdClient
from core.unit_file import (
    COMMON_AFTER_TARGETS,
    COMMON_WANTED_BY_TARGETS,
    SERVICE_TYPES,
    ServiceUnitSpec,
    TimerUnitSpec,
    parse_service_text,
    parse_timer_text,
    render_timer_file,
    render_unit_file,
)
from gui.theme import COLORS
from gui.widgets.tooltip import attach_tooltip
from utils.async_runner import run_in_background
from utils.validators import normalize_service_name, validate_exec_start, validate_service_name


class AdvancedServiceOptionsDialog(tk.Toplevel):
    """Modal dialog for editing advanced [Service] and security hardening options."""

    OUTPUT_OPTIONS = ("", "journal", "syslog", "null", "inherit")
    PROTECT_SYSTEM_OPTIONS = ("", "strict", "full", "yes")

    def __init__(
        self,
        parent: tk.Misc,
        initial_values: Dict[str, object],
        on_apply: Callable[[Dict[str, object]], None],
    ) -> None:
        super().__init__(parent)
        self.title("Advanced Service Options")
        self.geometry("580x590")
        self.minsize(500, 500)
        self.configure(bg=COLORS["bg"])
        self.transient(parent)
        self.grab_set()

        self._on_apply = on_apply

        self._exec_pre_var = tk.StringVar(
            value=str(initial_values.get("exec_start_pre", ""))
        )
        self._exec_stop_var = tk.StringVar(
            value=str(initial_values.get("exec_stop", ""))
        )
        self._restart_sec_var = tk.StringVar(
            value=str(initial_values.get("restart_sec", "5"))
        )
        self._stdout_var = tk.StringVar(
            value=str(initial_values.get("standard_output", ""))
        )
        self._stderr_var = tk.StringVar(
            value=str(initial_values.get("standard_error", ""))
        )
        self._nice_var = tk.StringVar(value=str(initial_values.get("nice", "")))
        self._memory_max_var = tk.StringVar(
            value=str(initial_values.get("memory_max", ""))
        )
        self._no_new_privs_var = tk.BooleanVar(
            value=bool(initial_values.get("no_new_privileges", False))
        )
        self._private_tmp_var = tk.BooleanVar(
            value=bool(initial_values.get("private_tmp", False))
        )
        self._protect_system_var = tk.StringVar(
            value=str(initial_values.get("protect_system", ""))
        )

        env_list = initial_values.get("environment", [])
        initial_env_text = "\n".join(env_list) if isinstance(env_list, list) else ""

        self._build_ui(initial_env_text)

    def _build_ui(self, initial_env_text: str) -> None:
        container = ttk.Frame(self, padding=14)
        container.pack(fill=tk.BOTH, expand=True)

        row = 0
        ttk.Label(container, text="Environment Variables (one KEY=VALUE per line):").grid(
            row=row, column=0, columnspan=2, sticky="w", pady=(0, 4)
        )
        row += 1

        env_frame = ttk.Frame(container)
        env_frame.grid(row=row, column=0, columnspan=2, sticky="nsew", pady=(0, 8))
        self._env_text = tk.Text(
            env_frame,
            height=5,
            font=("TkFixedFont", 9),
            padx=6,
            pady=6,
            bg=COLORS["input_bg"],
            fg=COLORS["input_fg"],
            insertbackground=COLORS["fg"],
        )
        env_scroll = ttk.Scrollbar(
            env_frame, orient=tk.VERTICAL, command=self._env_text.yview
        )
        self._env_text.configure(yscrollcommand=env_scroll.set)
        self._env_text.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        env_scroll.pack(side=tk.RIGHT, fill=tk.Y)
        self._env_text.insert("1.0", initial_env_text)
        attach_tooltip(
            self._env_text,
            "One environment variable per line, e.g. APP_ENV=production or PORT=8080.",
        )
        row += 1

        ttk.Label(container, text="ExecStartPre:").grid(
            row=row, column=0, sticky="w", pady=4
        )
        pre_e = ttk.Entry(container, textvariable=self._exec_pre_var)
        pre_e.grid(row=row, column=1, sticky="ew", pady=4)
        attach_tooltip(
            pre_e,
            "Optional command executed before ExecStart (e.g., database migration or directory check).",
        )
        row += 1

        ttk.Label(container, text="ExecStop:").grid(
            row=row, column=0, sticky="w", pady=4
        )
        stop_e = ttk.Entry(container, textvariable=self._exec_stop_var)
        stop_e.grid(row=row, column=1, sticky="ew", pady=4)
        attach_tooltip(
            stop_e,
            "Optional custom command to cleanly stop the service.",
        )
        row += 1

        ttk.Label(container, text="RestartSec (seconds):").grid(
            row=row, column=0, sticky="w", pady=4
        )
        rsec_e = ttk.Entry(container, textvariable=self._restart_sec_var, width=12)
        rsec_e.grid(row=row, column=1, sticky="w", pady=4)
        attach_tooltip(
            rsec_e,
            "Time to sleep before restarting the service (e.g., 5 or 10s).",
        )
        row += 1

        ttk.Label(container, text="StandardOutput:").grid(
            row=row, column=0, sticky="w", pady=4
        )
        out_cb = ttk.Combobox(
            container,
            textvariable=self._stdout_var,
            values=self.OUTPUT_OPTIONS,
            width=18,
        )
        out_cb.grid(row=row, column=1, sticky="w", pady=4)
        attach_tooltip(
            out_cb,
            "Where standard output goes (e.g., journal, null, or append:/var/log/app.log).",
        )
        row += 1

        ttk.Label(container, text="StandardError:").grid(
            row=row, column=0, sticky="w", pady=4
        )
        err_cb = ttk.Combobox(
            container,
            textvariable=self._stderr_var,
            values=self.OUTPUT_OPTIONS,
            width=18,
        )
        err_cb.grid(row=row, column=1, sticky="w", pady=4)
        attach_tooltip(
            err_cb,
            "Where standard error goes (e.g., journal, inherit, or append:/var/log/err.log).",
        )
        row += 1

        ttk.Label(container, text="CPU Nice (-20 to 19):").grid(
            row=row, column=0, sticky="w", pady=4
        )
        nice_e = ttk.Entry(container, textvariable=self._nice_var, width=12)
        nice_e.grid(row=row, column=1, sticky="w", pady=4)
        attach_tooltip(
            nice_e,
            "Process scheduling priority: -20 (highest) to 19 (lowest). Leave empty for default.",
        )
        row += 1

        ttk.Label(container, text="MemoryMax (e.g. 512M, 2G):").grid(
            row=row, column=0, sticky="w", pady=4
        )
        mem_e = ttk.Entry(container, textvariable=self._memory_max_var, width=16)
        mem_e.grid(row=row, column=1, sticky="w", pady=4)
        attach_tooltip(
            mem_e,
            "Maximum memory limit enforced by cgroups (e.g., 256M, 1G). Leave empty for unlimited.",
        )
        row += 1

        sec_box = ttk.LabelFrame(
            container, text=" Security Hardening ", padding=8
        )
        sec_box.grid(row=row, column=0, columnspan=2, sticky="ew", pady=(6, 4))

        priv_cb = ttk.Checkbutton(
            sec_box,
            text="NoNewPrivileges=true",
            variable=self._no_new_privs_var,
        )
        priv_cb.pack(side=tk.LEFT, padx=(0, 12))
        attach_tooltip(
            priv_cb,
            "Prevent the service and its children from gaining new privileges (setuid/setgid).",
        )

        tmp_cb = ttk.Checkbutton(
            sec_box,
            text="PrivateTmp=true",
            variable=self._private_tmp_var,
        )
        tmp_cb.pack(side=tk.LEFT, padx=(0, 12))
        attach_tooltip(
            tmp_cb,
            "Mount an isolated private /tmp and /var/tmp namespace for this service.",
        )

        ttk.Label(sec_box, text="ProtectSystem:").pack(side=tk.LEFT, padx=(0, 4))
        prot_cb = ttk.Combobox(
            sec_box,
            textvariable=self._protect_system_var,
            values=self.PROTECT_SYSTEM_OPTIONS,
            state="readonly",
            width=8,
        )
        prot_cb.pack(side=tk.LEFT)
        attach_tooltip(
            prot_cb,
            "Mount OS directories read-only ('strict' mounts the entire hierarchy read-only except /dev, /proc, /sys).",
        )
        row += 1

        footer = ttk.Frame(container)
        footer.grid(row=row, column=0, columnspan=2, sticky="e", pady=(10, 0))
        cancel_btn = ttk.Button(footer, text="Cancel", command=self.destroy)
        cancel_btn.pack(side=tk.LEFT, padx=(0, 8))
        apply_btn = ttk.Button(
            footer, text="Apply", style="Accent.TButton", command=self._handle_apply
        )
        apply_btn.pack(side=tk.LEFT)
        attach_tooltip(apply_btn, "Apply advanced options to the service configuration.")

        container.rowconfigure(1, weight=1)
        container.columnconfigure(1, weight=1)

    def _handle_apply(self) -> None:
        raw_env = self._env_text.get("1.0", tk.END)
        env_lines = [line.strip() for line in raw_env.splitlines() if line.strip()]
        values: Dict[str, object] = {
            "environment": env_lines,
            "exec_start_pre": self._exec_pre_var.get().strip(),
            "exec_stop": self._exec_stop_var.get().strip(),
            "restart_sec": self._restart_sec_var.get().strip() or "5",
            "standard_output": self._stdout_var.get().strip(),
            "standard_error": self._stderr_var.get().strip(),
            "nice": self._nice_var.get().strip(),
            "memory_max": self._memory_max_var.get().strip(),
            "no_new_privileges": self._no_new_privs_var.get(),
            "private_tmp": self._private_tmp_var.get(),
            "protect_system": self._protect_system_var.get().strip(),
        }
        self.destroy()
        self._on_apply(values)


class SplitUnitEditorFrame(ttk.Frame):
    """Two-column split editor supporting both Advanced GUI and Manual Raw Text modes."""

    RESTART_POLICIES = ("", "on-failure", "always", "no")
    QUICK_TEMPLATES = (
        "Blank",
        "Python / venv",
        "Periodic Bash Script (with Timer)",
        "Node.js App",
        "Docker / Podman Container",
    )
    SCHEDULE_TYPES = (
        "Custom",
        "Daily",
        "Weekly (Days)",
        "Monthly (Months)",
        "After Boot",
        "Every Interval",
    )
    WEEKDAYS = ("Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun")
    MONTHS = (
        ("Jan", "01"),
        ("Feb", "02"),
        ("Mar", "03"),
        ("Apr", "04"),
        ("May", "05"),
        ("Jun", "06"),
        ("Jul", "07"),
        ("Aug", "08"),
        ("Sep", "09"),
        ("Oct", "10"),
        ("Nov", "11"),
        ("Dec", "12"),
    )

    def __init__(
        self,
        parent: tk.Misc,
        is_create: bool,
        initial_service: ServiceUnitSpec,
        initial_timer: TimerUnitSpec,
        initial_service_raw: str = "",
        initial_timer_raw: str = "",
        preview_calendar_fn: Optional[Callable[[str], str]] = None,
    ) -> None:
        super().__init__(parent)
        self._is_create = is_create
        self._preview_calendar_fn = preview_calendar_fn or SystemdClient().preview_calendar
        self._mode_var = tk.StringVar(value="gui")
        self._template_choice_var = tk.StringVar(value="Blank")
        self._service_gui_dirty = False
        self._timer_gui_dirty = False
        self._syncing_wanted = False
        self._cal_preview_after_id: Optional[str] = None
        self._cal_preview_var = tk.StringVar(value="")

        # Service fields
        self._name_var = tk.StringVar(value=initial_service.name)
        self._scope_var = tk.StringVar(value=initial_service.scope)
        self._type_var = tk.StringVar(value=initial_service.service_type or "simple")
        self._desc_var = tk.StringVar(value=initial_service.description)
        self._exec_var = tk.StringVar(value=initial_service.exec_start)
        self._workdir_var = tk.StringVar(value=initial_service.working_directory)
        self._user_var = tk.StringVar(value=initial_service.user)
        self._restart_var = tk.StringVar(value=initial_service.restart_policy)
        self._wanted_by_var = tk.StringVar(value=initial_service.wanted_by)

        # Preserved unknown directives & sections
        self._extra_exec_starts: List[str] = list(initial_service.extra_exec_starts)
        self._extra_unit_lines: List[str] = list(initial_service.extra_unit_lines)
        self._extra_service_lines: List[str] = list(initial_service.extra_service_lines)
        self._extra_install_lines: List[str] = list(initial_service.extra_install_lines)
        self._extra_sections: List[Tuple[str, List[str]]] = list(
            initial_service.extra_sections
        )

        # Advanced service options state
        self._advanced_opts: Dict[str, object] = {
            "environment": list(initial_service.environment),
            "exec_start_pre": initial_service.exec_start_pre,
            "exec_stop": initial_service.exec_stop,
            "restart_sec": initial_service.restart_sec or "5",
            "standard_output": initial_service.standard_output,
            "standard_error": initial_service.standard_error,
            "nice": initial_service.nice,
            "memory_max": initial_service.memory_max,
            "no_new_privileges": initial_service.no_new_privileges,
            "private_tmp": initial_service.private_tmp,
            "protect_system": initial_service.protect_system,
        }

        # Target checkboxes (After= and WantedBy=)
        known_after = {t for t, _ in COMMON_AFTER_TARGETS}
        self._extra_after_targets: List[str] = [
            t for t in initial_service.after_targets if t not in known_after
        ]
        self._after_target_vars: Dict[str, tk.BooleanVar] = {
            target: tk.BooleanVar(value=(target in initial_service.after_targets))
            for target, _ in COMMON_AFTER_TARGETS
        }

        initial_wanted_tokens = set(initial_service.wanted_by.split())
        if not initial_wanted_tokens and is_create:
            default_wb = (
                "default.target" if initial_service.scope == "user" else "multi-user.target"
            )
            initial_wanted_tokens = {default_wb}
            self._wanted_by_var.set(default_wb)

        self._wanted_target_vars: Dict[str, tk.BooleanVar] = {
            target: tk.BooleanVar(value=(target in initial_wanted_tokens))
            for target, _ in COMMON_WANTED_BY_TARGETS
        }

        # Timer core fields
        self._timer_enabled_var = tk.BooleanVar(value=initial_timer.enabled)
        self._schedule_type_var = tk.StringVar(value="Custom")
        self._timer_desc_var = tk.StringVar(value=initial_timer.description)
        self._on_calendar_var = tk.StringVar(value=initial_timer.on_calendar)
        self._on_boot_var = tk.StringVar(value=initial_timer.on_boot_sec)
        self._on_active_var = tk.StringVar(value=initial_timer.on_unit_active_sec)
        self._accuracy_var = tk.StringVar(value=initial_timer.accuracy_sec)
        self._persistent_var = tk.BooleanVar(value=initial_timer.persistent)
        self._timer_wanted_by = initial_timer.wanted_by
        self._timer_unit_target = initial_timer.unit_target
        self._timer_extra_unit_lines: List[str] = list(initial_timer.extra_unit_lines)
        self._timer_extra_timer_lines: List[str] = list(initial_timer.extra_timer_lines)
        self._timer_extra_install_lines: List[str] = list(initial_timer.extra_install_lines)
        self._timer_extra_sections: List[Tuple[str, List[str]]] = list(
            initial_timer.extra_sections
        )

        # Dynamic schedule builder variables
        self._hour_var = tk.StringVar(value="09")
        self._minute_var = tk.StringVar(value="00")
        self._month_day_var = tk.StringVar(value="01")
        self._weekday_vars: Dict[str, tk.BooleanVar] = {
            day: tk.BooleanVar(value=(day in ("Mon", "Wed", "Fri")))
            for day in self.WEEKDAYS
        }
        self._month_vars: Dict[str, tk.BooleanVar] = {
            code: tk.BooleanVar(value=(code == "01")) for _, code in self.MONTHS
        }
        self._boot_val_var = tk.StringVar(value="5")
        self._boot_unit_var = tk.StringVar(value="min")
        self._interval_val_var = tk.StringVar(value="30")
        self._interval_unit_var = tk.StringVar(value="min")

        self._timer_widgets: List[tk.Widget] = []
        self._initial_service_raw = initial_service_raw
        self._initial_timer_raw = initial_timer_raw

        self._build_ui()
        self._bind_events()
        self._toggle_user_field()
        self._on_schedule_type_changed()
        self._toggle_timer_fields()
        self._update_advanced_summary()
        self._schedule_calendar_preview()
        self._service_gui_dirty = False
        self._timer_gui_dirty = False

        if initial_service_raw:
            self._set_text(self._raw_service_text, initial_service_raw)
        if initial_timer_raw:
            self._set_text(self._raw_timer_text, initial_timer_raw)

    def _build_ui(self) -> None:
        mode_bar = ttk.Frame(self)
        mode_bar.pack(fill=tk.X, pady=(0, 8))

        ttk.Label(mode_bar, text="Editor Mode:", style="Title.TLabel").pack(
            side=tk.LEFT, padx=(0, 10)
        )
        gui_rb = ttk.Radiobutton(
            mode_bar,
            text="Advanced GUI (Split)",
            variable=self._mode_var,
            value="gui",
            command=lambda: self._switch_mode("gui"),
        )
        gui_rb.pack(side=tk.LEFT, padx=(0, 12))
        attach_tooltip(
            gui_rb,
            "Edit .service and .timer settings using structured form fields, targets, and schedule templates.",
        )

        raw_rb = ttk.Radiobutton(
            mode_bar,
            text="Manual Raw Text (Split)",
            variable=self._mode_var,
            value="raw",
            command=lambda: self._switch_mode("raw"),
        )
        raw_rb.pack(side=tk.LEFT)
        attach_tooltip(
            raw_rb,
            "Directly edit the raw .service and .timer INI configuration files side by side.",
        )

        if self._is_create:
            tpl_box = ttk.Frame(mode_bar)
            tpl_box.pack(side=tk.RIGHT)
            ttk.Label(tpl_box, text="Quick Template:").pack(side=tk.LEFT, padx=(0, 6))
            tpl_cb = ttk.Combobox(
                tpl_box,
                textvariable=self._template_choice_var,
                values=self.QUICK_TEMPLATES,
                state="readonly",
                width=28,
            )
            tpl_cb.pack(side=tk.LEFT)
            tpl_cb.bind("<<ComboboxSelected>>", self._apply_quick_template)
            attach_tooltip(
                tpl_cb,
                "Pre-fill common service configurations (Python venv, Bash script + timer, Node.js, Docker/Podman).",
            )

        self._stack = ttk.Frame(self)
        self._stack.pack(fill=tk.BOTH, expand=True)

        self._gui_frame = self._build_gui_split(self._stack)
        self._raw_frame = self._build_raw_split(self._stack)

        self._gui_frame.pack(fill=tk.BOTH, expand=True)

    @staticmethod
    def _create_scrollable_labelframe(
        parent: tk.Widget, title: str
    ) -> Tuple[ttk.LabelFrame, ttk.Frame]:
        """Create a LabelFrame containing a vertically scrollable inner Frame."""
        outer = ttk.LabelFrame(parent, text=title, padding=4)
        canvas = tk.Canvas(
            outer,
            highlightthickness=0,
            borderwidth=0,
            background=COLORS["bg"],
        )
        v_scroll = ttk.Scrollbar(outer, orient=tk.VERTICAL, command=canvas.yview)
        canvas.configure(yscrollcommand=v_scroll.set)

        inner = ttk.Frame(canvas, padding=6)
        win_id = canvas.create_window((0, 0), window=inner, anchor="nw")

        inner.bind(
            "<Configure>",
            lambda _e: canvas.configure(scrollregion=canvas.bbox("all")),
        )
        canvas.bind(
            "<Configure>",
            lambda e: canvas.itemconfigure(win_id, width=e.width),
        )

        def _is_descendant(widget: Optional[tk.Misc]) -> bool:
            while widget is not None:
                if widget == outer:
                    return True
                widget = getattr(widget, "master", None)
            return False

        def _on_mousewheel(event: tk.Event) -> None:
            if not canvas.winfo_exists():
                return
            if not _is_descendant(getattr(event, "widget", None)):
                return
            if event.num == 4:
                canvas.yview_scroll(-1, "units")
            elif event.num == 5:
                canvas.yview_scroll(1, "units")
            elif event.delta:
                canvas.yview_scroll(int(-1 * (event.delta / 120)), "units")

        outer.bind("<MouseWheel>", _on_mousewheel, add="+")
        outer.bind("<Button-4>", _on_mousewheel, add="+")
        outer.bind("<Button-5>", _on_mousewheel, add="+")

        def _bind_recursive(widget: tk.Misc) -> None:
            if not isinstance(widget, (ttk.Combobox, ttk.Spinbox, tk.Text)):
                widget.bind("<MouseWheel>", _on_mousewheel, add="+")
                widget.bind("<Button-4>", _on_mousewheel, add="+")
                widget.bind("<Button-5>", _on_mousewheel, add="+")
            for child in widget.winfo_children():
                _bind_recursive(child)

        outer.after_idle(lambda: _bind_recursive(outer) if outer.winfo_exists() else None)

        canvas.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        v_scroll.pack(side=tk.RIGHT, fill=tk.Y)
        return outer, inner

    def _build_gui_split(self, parent: tk.Widget) -> ttk.Frame:
        frame = ttk.Frame(parent)
        paned = ttk.PanedWindow(frame, orient=tk.HORIZONTAL)
        paned.pack(fill=tk.BOTH, expand=True)

        left_outer, left_inner = self._create_scrollable_labelframe(
            paned, " Service Settings (.service) "
        )
        self._build_service_form(left_inner)

        right_outer, right_inner = self._create_scrollable_labelframe(
            paned, " Timer Settings (.timer) "
        )
        self._build_timer_form(right_inner)

        paned.add(left_outer, weight=1)
        paned.add(right_outer, weight=1)
        return frame

    def _build_service_form(self, container: ttk.Frame) -> None:
        row = 0
        ttk.Label(container, text="Service Name:*").grid(
            row=row, column=0, sticky="w", pady=3
        )
        name_entry = ttk.Entry(container, textvariable=self._name_var)
        if not self._is_create:
            name_entry.configure(state="readonly")
        name_entry.grid(row=row, column=1, columnspan=2, sticky="ew", pady=3)
        attach_tooltip(
            name_entry,
            "Unique unit name (e.g., my-backup). The .service suffix is added automatically.",
        )
        row += 1

        ttk.Label(container, text="Scope & Type:").grid(
            row=row, column=0, sticky="w", pady=3
        )
        scope_type_row = ttk.Frame(container)
        scope_type_row.grid(row=row, column=1, columnspan=2, sticky="w", pady=3)
        scope_combo = ttk.Combobox(
            scope_type_row,
            textvariable=self._scope_var,
            values=("system", "user"),
            state="readonly" if self._is_create else "disabled",
            width=10,
        )
        scope_combo.pack(side=tk.LEFT, padx=(0, 8))
        attach_tooltip(
            scope_combo,
            "system: runs globally (/etc/systemd/system, requires root). user: runs for your login session.",
        )

        type_combo = ttk.Combobox(
            scope_type_row,
            textvariable=self._type_var,
            values=SERVICE_TYPES,
            state="readonly",
            width=10,
        )
        type_combo.pack(side=tk.LEFT)
        attach_tooltip(
            type_combo,
            "systemd process startup type (simple, forking, oneshot, exec, notify, idle).",
        )
        row += 1

        ttk.Label(container, text="Description:").grid(
            row=row, column=0, sticky="w", pady=3
        )
        desc_e = ttk.Entry(container, textvariable=self._desc_var)
        desc_e.grid(row=row, column=1, columnspan=2, sticky="ew", pady=3)
        attach_tooltip(desc_e, "Short human-readable description shown in systemctl status.")
        row += 1

        ttk.Label(container, text="ExecStart:*").grid(
            row=row, column=0, sticky="w", pady=3
        )
        exec_e = ttk.Entry(container, textvariable=self._exec_var)
        exec_e.grid(row=row, column=1, sticky="ew", pady=3)
        attach_tooltip(
            exec_e,
            "Full path to the executable or script and its arguments (e.g., /usr/bin/python3 /opt/app.py).",
        )
        browse_exec = ttk.Button(container, text="Browse...", command=self._browse_exec)
        browse_exec.grid(row=row, column=2, padx=(6, 0), pady=3)
        attach_tooltip(browse_exec, "Pick an executable or script file from disk.")
        row += 1

        ttk.Label(container, text="WorkingDir:").grid(
            row=row, column=0, sticky="w", pady=3
        )
        wd_e = ttk.Entry(container, textvariable=self._workdir_var)
        wd_e.grid(row=row, column=1, sticky="ew", pady=3)
        attach_tooltip(wd_e, "Optional working directory before starting the command.")
        browse_wd = ttk.Button(
            container, text="Browse...", command=self._browse_workdir
        )
        browse_wd.grid(row=row, column=2, padx=(6, 0), pady=3)
        attach_tooltip(browse_wd, "Select the working directory folder.")
        row += 1

        ttk.Label(container, text="Run As User:").grid(
            row=row, column=0, sticky="w", pady=3
        )
        self._user_entry = ttk.Entry(container, textvariable=self._user_var, width=18)
        self._user_entry.grid(row=row, column=1, sticky="w", pady=3)
        attach_tooltip(
            self._user_entry,
            "Linux user account to run this system service (leave empty for root).",
        )
        row += 1

        ttk.Label(container, text="Restart:").grid(row=row, column=0, sticky="w", pady=3)
        restart_row = ttk.Frame(container)
        restart_row.grid(row=row, column=1, columnspan=2, sticky="ew", pady=3)
        restart_cb = ttk.Combobox(
            restart_row,
            textvariable=self._restart_var,
            values=self.RESTART_POLICIES,
            state="readonly",
            width=12,
        )
        restart_cb.pack(side=tk.LEFT)
        attach_tooltip(
            restart_cb,
            "When systemd should automatically restart the service if it exits.",
        )

        adv_btn = ttk.Button(
            restart_row,
            text="Advanced Options...",
            command=self._open_advanced_options,
        )
        adv_btn.pack(side=tk.RIGHT)
        attach_tooltip(
            adv_btn,
            "Configure Environment=, ExecStartPre=, ExecStop=, StandardOutput/Error, Nice, MemoryMax, and Security Hardening.",
        )
        row += 1

        self._adv_summary_var = tk.StringVar(value="")
        ttk.Label(
            container, textvariable=self._adv_summary_var, style="Muted.TLabel"
        ).grid(row=row, column=1, columnspan=2, sticky="w", pady=(0, 2))
        row += 1

        after_box = ttk.LabelFrame(
            container, text=" Start After Targets (After=) ", padding=6
        )
        after_box.grid(row=row, column=0, columnspan=3, sticky="ew", pady=(4, 4))
        for idx, (target, tip) in enumerate(COMMON_AFTER_TARGETS):
            cb = ttk.Checkbutton(
                after_box,
                text=target,
                variable=self._after_target_vars[target],
                command=self._mark_service_dirty,
            )
            cb.grid(row=idx // 2, column=idx % 2, sticky="w", padx=(0, 10), pady=1)
            attach_tooltip(cb, tip)
        row += 1

        wanted_box = ttk.LabelFrame(
            container, text=" Install Targets (WantedBy=) ", padding=6
        )
        wanted_box.grid(row=row, column=0, columnspan=3, sticky="ew", pady=(2, 2))
        wb_checks = ttk.Frame(wanted_box)
        wb_checks.pack(fill=tk.X)
        for target, tip in COMMON_WANTED_BY_TARGETS:
            cb = ttk.Checkbutton(
                wb_checks,
                text=target,
                variable=self._wanted_target_vars[target],
                command=self._sync_wanted_checkboxes_to_entry,
            )
            cb.pack(side=tk.LEFT, padx=(0, 8))
            attach_tooltip(cb, tip)

        wb_entry_row = ttk.Frame(wanted_box)
        wb_entry_row.pack(fill=tk.X, pady=(4, 0))
        ttk.Label(wb_entry_row, text="Custom / Combined:").pack(
            side=tk.LEFT, padx=(0, 6)
        )
        wb_e = ttk.Entry(wb_entry_row, textvariable=self._wanted_by_var)
        wb_e.pack(side=tk.LEFT, fill=tk.X, expand=True)
        attach_tooltip(
            wb_e,
            "Space-separated [Install] WantedBy targets (synced both ways with checkboxes above).",
        )

        container.columnconfigure(1, weight=1)

    def _build_timer_form(self, container: ttk.Frame) -> None:
        row = 0
        enable_cb = ttk.Checkbutton(
            container,
            text="Enable / Manage accompanying .timer file",
            variable=self._timer_enabled_var,
            command=self._on_timer_toggle_clicked,
        )
        enable_cb.grid(row=row, column=0, columnspan=2, sticky="w", pady=(0, 6))
        attach_tooltip(
            enable_cb,
            "Create or update a matching .timer unit to schedule this service automatically.",
        )
        row += 1

        ttk.Label(container, text="Schedule Template:").grid(
            row=row, column=0, sticky="w", pady=4
        )
        sched_combo = ttk.Combobox(
            container,
            textvariable=self._schedule_type_var,
            values=self.SCHEDULE_TYPES,
            state="readonly",
            width=20,
        )
        sched_combo.grid(row=row, column=1, sticky="ew", pady=4)
        attach_tooltip(
            sched_combo,
            "Choose a ready-made schedule template (Weekly, Monthly, After Boot, Interval) or Custom.",
        )
        self._timer_widgets.append(sched_combo)
        row += 1

        self._template_box = ttk.LabelFrame(
            container, text=" Template Options ", padding=8
        )
        self._template_box.grid(
            row=row, column=0, columnspan=2, sticky="ew", pady=(4, 6)
        )
        self._build_template_subpanels(self._template_box)
        row += 1

        ttk.Label(container, text="Timer Description:").grid(
            row=row, column=0, sticky="w", pady=3
        )
        tdesc_e = ttk.Entry(container, textvariable=self._timer_desc_var)
        tdesc_e.grid(row=row, column=1, sticky="ew", pady=3)
        attach_tooltip(tdesc_e, "Optional description for the .timer unit.")
        self._timer_widgets.append(tdesc_e)
        row += 1

        ttk.Label(container, text="OnCalendar:").grid(
            row=row, column=0, sticky="w", pady=3
        )
        cal_e = ttk.Entry(container, textvariable=self._on_calendar_var)
        cal_e.grid(row=row, column=1, sticky="ew", pady=3)
        attach_tooltip(
            cal_e,
            "Calendar expression (e.g., 'daily', 'Mon,Fri *-*-* 09:00:00', '*-01-01 00:00:00').",
        )
        self._timer_widgets.append(cal_e)
        row += 1

        cal_preview_lbl = ttk.Label(
            container,
            textvariable=self._cal_preview_var,
            style="Muted.TLabel",
            wraplength=360,
        )
        cal_preview_lbl.grid(row=row, column=1, sticky="w", pady=(0, 3))
        row += 1

        ttk.Label(container, text="OnBootSec:").grid(
            row=row, column=0, sticky="w", pady=3
        )
        boot_e = ttk.Entry(container, textvariable=self._on_boot_var)
        boot_e.grid(row=row, column=1, sticky="ew", pady=3)
        attach_tooltip(
            boot_e,
            "Delay after system boot before running the service (e.g., 5min, 30s, 1h).",
        )
        self._timer_widgets.append(boot_e)
        row += 1

        ttk.Label(container, text="OnUnitActiveSec:").grid(
            row=row, column=0, sticky="w", pady=3
        )
        active_e = ttk.Entry(container, textvariable=self._on_active_var)
        active_e.grid(row=row, column=1, sticky="ew", pady=3)
        attach_tooltip(
            active_e,
            "Repeat interval relative to the last time the service became active (e.g., 15min, 2h).",
        )
        self._timer_widgets.append(active_e)
        row += 1

        ttk.Label(container, text="AccuracySec:").grid(
            row=row, column=0, sticky="w", pady=3
        )
        acc_e = ttk.Entry(container, textvariable=self._accuracy_var)
        acc_e.grid(row=row, column=1, sticky="ew", pady=3)
        attach_tooltip(
            acc_e,
            "Optional timer accuracy window (e.g., 1min or 1s) to save power.",
        )
        self._timer_widgets.append(acc_e)
        row += 1

        pers_cb = ttk.Checkbutton(
            container,
            text="Persistent (run missed schedules on boot)",
            variable=self._persistent_var,
            command=self._mark_timer_dirty,
        )
        pers_cb.grid(row=row, column=0, columnspan=2, sticky="w", pady=(4, 2))
        attach_tooltip(
            pers_cb,
            "If enabled, missed runs while the machine was powered off are triggered at next boot.",
        )
        self._timer_widgets.append(pers_cb)

        container.columnconfigure(1, weight=1)

    def _build_template_subpanels(self, parent: ttk.LabelFrame) -> None:
        self._time_frame = ttk.Frame(parent)
        ttk.Label(self._time_frame, text="Time (HH:MM):").pack(side=tk.LEFT, padx=(0, 6))
        hour_spin = ttk.Spinbox(
            self._time_frame,
            from_=0,
            to=23,
            format="%02.0f",
            textvariable=self._hour_var,
            width=4,
            command=self._sync_template_to_fields,
        )
        hour_spin.pack(side=tk.LEFT)
        ttk.Label(self._time_frame, text=":").pack(side=tk.LEFT, padx=2)
        min_spin = ttk.Spinbox(
            self._time_frame,
            from_=0,
            to=59,
            format="%02.0f",
            textvariable=self._minute_var,
            width=4,
            command=self._sync_template_to_fields,
        )
        min_spin.pack(side=tk.LEFT)
        attach_tooltip(hour_spin, "Hour of day (00-23) to run the service.")
        attach_tooltip(min_spin, "Minute of hour (00-59) to run the service.")
        self._timer_widgets.extend([hour_spin, min_spin])

        self._weekly_frame = ttk.Frame(parent)
        ttk.Label(self._weekly_frame, text="Days of Week:").pack(anchor="w", pady=(0, 4))
        days_row = ttk.Frame(self._weekly_frame)
        days_row.pack(fill=tk.X)
        for day in self.WEEKDAYS:
            cb = ttk.Checkbutton(
                days_row,
                text=day,
                variable=self._weekday_vars[day],
                command=self._sync_template_to_fields,
            )
            cb.pack(side=tk.LEFT, padx=(0, 4))
            attach_tooltip(cb, f"Run on {day}.")
            self._timer_widgets.append(cb)

        self._monthly_frame = ttk.Frame(parent)
        day_row = ttk.Frame(self._monthly_frame)
        day_row.pack(fill=tk.X, pady=(0, 4))
        ttk.Label(day_row, text="Day of Month (1-31):").pack(side=tk.LEFT, padx=(0, 6))
        dom_spin = ttk.Spinbox(
            day_row,
            from_=1,
            to=31,
            format="%02.0f",
            textvariable=self._month_day_var,
            width=4,
            command=self._sync_template_to_fields,
        )
        dom_spin.pack(side=tk.LEFT)
        attach_tooltip(dom_spin, "Day of the month (01-31) when the timer triggers.")
        self._timer_widgets.append(dom_spin)

        months_grid = ttk.Frame(self._monthly_frame)
        months_grid.pack(fill=tk.X)
        for idx, (label, code) in enumerate(self.MONTHS):
            cb = ttk.Checkbutton(
                months_grid,
                text=label,
                variable=self._month_vars[code],
                command=self._sync_template_to_fields,
            )
            cb.grid(row=idx // 6, column=idx % 6, sticky="w", padx=(0, 6), pady=1)
            attach_tooltip(cb, f"Include {label} in the monthly schedule.")
            self._timer_widgets.append(cb)

        self._boot_frame = ttk.Frame(parent)
        ttk.Label(self._boot_frame, text="Delay after boot:").pack(
            side=tk.LEFT, padx=(0, 6)
        )
        boot_spin = ttk.Spinbox(
            self._boot_frame,
            from_=1,
            to=999,
            textvariable=self._boot_val_var,
            width=6,
            command=self._sync_template_to_fields,
        )
        boot_spin.pack(side=tk.LEFT, padx=(0, 6))
        boot_unit = ttk.Combobox(
            self._boot_frame,
            textvariable=self._boot_unit_var,
            values=("sec", "min", "h"),
            state="readonly",
            width=6,
        )
        boot_unit.pack(side=tk.LEFT)
        attach_tooltip(boot_spin, "Numeric delay duration after system boot.")
        attach_tooltip(boot_unit, "Time unit for boot delay (seconds, minutes, hours).")
        self._timer_widgets.extend([boot_spin, boot_unit])

        self._interval_frame = ttk.Frame(parent)
        ttk.Label(self._interval_frame, text="Repeat every:").pack(
            side=tk.LEFT, padx=(0, 6)
        )
        int_spin = ttk.Spinbox(
            self._interval_frame,
            from_=1,
            to=999,
            textvariable=self._interval_val_var,
            width=6,
            command=self._sync_template_to_fields,
        )
        int_spin.pack(side=tk.LEFT, padx=(0, 6))
        int_unit = ttk.Combobox(
            self._interval_frame,
            textvariable=self._interval_unit_var,
            values=("sec", "min", "h", "d"),
            state="readonly",
            width=6,
        )
        int_unit.pack(side=tk.LEFT)
        attach_tooltip(int_spin, "Numeric interval between consecutive runs.")
        attach_tooltip(int_unit, "Time unit for repeat interval (sec, min, hours, days).")
        self._timer_widgets.extend([int_spin, int_unit])

        self._custom_hint = ttk.Label(
            parent,
            text="Edit OnCalendar, OnBootSec, or OnUnitActiveSec directly below.",
            style="Muted.TLabel",
        )

    def _build_raw_split(self, parent: tk.Widget) -> ttk.Frame:
        frame = ttk.Frame(parent)
        paned = ttk.PanedWindow(frame, orient=tk.HORIZONTAL)
        paned.pack(fill=tk.BOTH, expand=True)

        left = ttk.LabelFrame(paned, text=" Raw .service File ", padding=6)
        self._raw_service_text = self._create_editor_text(left)
        attach_tooltip(
            self._raw_service_text,
            "Raw systemd .service unit file text. Changes here sync back when switching to GUI mode.",
        )

        right = ttk.LabelFrame(paned, text=" Raw .timer File ", padding=6)
        include_cb = ttk.Checkbutton(
            right,
            text="Include / Save .timer file",
            variable=self._timer_enabled_var,
        )
        include_cb.pack(anchor="w", pady=(0, 4))
        attach_tooltip(include_cb, "Check to save the accompanying .timer unit file.")
        self._raw_timer_text = self._create_editor_text(right)
        attach_tooltip(self._raw_timer_text, "Raw systemd .timer unit file text.")

        paned.add(left, weight=1)
        paned.add(right, weight=1)
        return frame

    @staticmethod
    def _create_editor_text(parent: tk.Widget) -> tk.Text:
        container = ttk.Frame(parent)
        container.pack(fill=tk.BOTH, expand=True)
        text = tk.Text(
            container,
            wrap=tk.NONE,
            font=("TkFixedFont", 9),
            padx=6,
            pady=6,
            undo=True,
            bg=COLORS["input_bg"],
            fg=COLORS["input_fg"],
            insertbackground=COLORS["fg"],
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
        return text

    def _bind_events(self) -> None:
        self._scope_var.trace_add("write", lambda *_: self._toggle_user_field())
        self._schedule_type_var.trace_add("write", lambda *_: self._on_schedule_type_changed())
        self._wanted_by_var.trace_add("write", lambda *_: self._on_wanted_entry_changed())
        self._on_calendar_var.trace_add("write", lambda *_: self._schedule_calendar_preview())

        for var in (
            self._name_var,
            self._scope_var,
            self._type_var,
            self._desc_var,
            self._exec_var,
            self._workdir_var,
            self._user_var,
            self._restart_var,
            self._wanted_by_var,
        ):
            var.trace_add("write", lambda *_: self._mark_service_dirty())

        for var in (
            self._timer_desc_var,
            self._on_calendar_var,
            self._on_boot_var,
            self._on_active_var,
            self._accuracy_var,
        ):
            var.trace_add("write", lambda *_: self._mark_timer_dirty())

        for var in (
            self._hour_var,
            self._minute_var,
            self._month_day_var,
            self._boot_val_var,
            self._boot_unit_var,
            self._interval_val_var,
            self._interval_unit_var,
        ):
            var.trace_add("write", lambda *_: self._sync_template_to_fields())

    def _apply_quick_template(self, _event: Optional[tk.Event] = None) -> None:
        choice = self._template_choice_var.get()
        self._advanced_opts["exec_stop"] = ""
        if choice == "Blank":
            self._desc_var.set("")
            self._exec_var.set("")
            self._workdir_var.set("")
            self._type_var.set("simple")
            self._restart_var.set("on-failure")
            self._timer_enabled_var.set(False)
        elif choice == "Python / venv":
            self._desc_var.set("Python Application Service")
            self._exec_var.set("/opt/myapp/venv/bin/python /opt/myapp/main.py")
            self._workdir_var.set("/opt/myapp")
            self._type_var.set("simple")
            self._restart_var.set("on-failure")
            self._timer_enabled_var.set(False)
        elif choice == "Periodic Bash Script (with Timer)":
            self._desc_var.set("Periodic Maintenance Script")
            self._exec_var.set("/bin/bash /opt/scripts/task.sh")
            self._workdir_var.set("/opt/scripts")
            self._type_var.set("oneshot")
            self._restart_var.set("no")
            self._timer_enabled_var.set(True)
            self._schedule_type_var.set("Daily")
            self._on_schedule_type_changed()
        elif choice == "Node.js App":
            self._desc_var.set("Node.js Web Service")
            self._exec_var.set("/usr/bin/node /opt/nodeapp/server.js")
            self._workdir_var.set("/opt/nodeapp")
            self._type_var.set("simple")
            self._restart_var.set("always")
            self._timer_enabled_var.set(False)
        elif choice == "Docker / Podman Container":
            self._desc_var.set("Containerized Service")
            self._exec_var.set("/usr/bin/podman start -a my-container")
            self._workdir_var.set("")
            self._type_var.set("simple")
            self._restart_var.set("always")
            self._advanced_opts["exec_stop"] = "/usr/bin/podman stop -t 10 my-container"
            self._timer_enabled_var.set(False)

        self._update_advanced_summary()
        self._toggle_timer_fields()
        self._schedule_calendar_preview()
        self._mark_service_dirty()
        self._mark_timer_dirty()

    def _schedule_calendar_preview(self) -> None:
        if self._cal_preview_after_id is not None:
            try:
                self.after_cancel(self._cal_preview_after_id)
            except tk.TclError:
                pass
            self._cal_preview_after_id = None

        if not self._timer_enabled_var.get():
            self._cal_preview_var.set("")
            return

        expr = self._on_calendar_var.get().strip()
        if not expr:
            self._cal_preview_var.set("")
            return

        self._cal_preview_after_id = self.after(
            450, lambda e=expr: self._run_calendar_preview(e)
        )

    def _run_calendar_preview(self, expr: str) -> None:
        self._cal_preview_after_id = None

        def _on_done(preview: str) -> None:
            if self._on_calendar_var.get().strip() == expr and self._timer_enabled_var.get():
                self._cal_preview_var.set(preview)

        def _on_err(_exc: Exception) -> None:
            self._cal_preview_var.set("")

        run_in_background(
            self,
            lambda: self._preview_calendar_fn(expr),
            on_success=_on_done,
            on_error=_on_err,
        )

    def _mark_service_dirty(self) -> None:
        self._service_gui_dirty = True

    def _mark_timer_dirty(self) -> None:
        self._timer_gui_dirty = True

    def _on_timer_toggle_clicked(self) -> None:
        self._mark_timer_dirty()
        self._toggle_timer_fields()
        self._schedule_calendar_preview()

    def _open_advanced_options(self) -> None:
        def _on_apply(updated: Dict[str, object]) -> None:
            self._advanced_opts = updated
            self._update_advanced_summary()
            self._mark_service_dirty()

        AdvancedServiceOptionsDialog(
            self, initial_values=self._advanced_opts, on_apply=_on_apply
        )

    def _update_advanced_summary(self) -> None:
        parts = []
        env_list = self._advanced_opts.get("environment", [])
        if isinstance(env_list, list) and env_list:
            parts.append(f"{len(env_list)} env var(s)")
        for key, label in (
            ("exec_start_pre", "Pre"),
            ("exec_stop", "Stop"),
            ("memory_max", "Mem"),
            ("nice", "Nice"),
        ):
            if self._advanced_opts.get(key):
                parts.append(label)
        if (
            self._advanced_opts.get("no_new_privileges")
            or self._advanced_opts.get("private_tmp")
            or self._advanced_opts.get("protect_system")
        ):
            parts.append("Hardening")
        self._adv_summary_var.set(
            f"Advanced active: {', '.join(parts)}" if parts else ""
        )

    def _sync_wanted_checkboxes_to_entry(self) -> None:
        if self._syncing_wanted:
            return
        self._syncing_wanted = True
        try:
            known_wanted = {t for t, _ in COMMON_WANTED_BY_TARGETS}
            custom_tokens = [
                tok for tok in self._wanted_by_var.get().split() if tok not in known_wanted
            ]
            selected = [
                target
                for target, _ in COMMON_WANTED_BY_TARGETS
                if self._wanted_target_vars[target].get()
            ]
            self._wanted_by_var.set(" ".join([*selected, *custom_tokens]))
            self._mark_service_dirty()
        finally:
            self._syncing_wanted = False

    def _on_wanted_entry_changed(self) -> None:
        if self._syncing_wanted:
            return
        self._syncing_wanted = True
        try:
            tokens = set(self._wanted_by_var.get().split())
            for target, _ in COMMON_WANTED_BY_TARGETS:
                self._wanted_target_vars[target].set(target in tokens)
        finally:
            self._syncing_wanted = False

    def _toggle_user_field(self) -> None:
        if self._scope_var.get() == "user":
            self._user_entry.configure(state=tk.DISABLED)
        else:
            self._user_entry.configure(state=tk.NORMAL)

    def _toggle_timer_fields(self) -> None:
        state = tk.NORMAL if self._timer_enabled_var.get() else tk.DISABLED
        for widget in self._timer_widgets:
            if isinstance(widget, ttk.Combobox):
                widget.configure(state="readonly" if state == tk.NORMAL else tk.DISABLED)
            else:
                widget.configure(state=state)

    def _on_schedule_type_changed(self) -> None:
        for child in self._template_box.winfo_children():
            child.pack_forget()

        stype = self._schedule_type_var.get()
        if stype == "Daily":
            self._time_frame.pack(fill=tk.X, pady=2)
        elif stype == "Weekly (Days)":
            self._weekly_frame.pack(fill=tk.X, pady=(0, 4))
            self._time_frame.pack(fill=tk.X, pady=2)
        elif stype == "Monthly (Months)":
            self._monthly_frame.pack(fill=tk.X, pady=(0, 4))
            self._time_frame.pack(fill=tk.X, pady=2)
        elif stype == "After Boot":
            self._boot_frame.pack(fill=tk.X, pady=2)
        elif stype == "Every Interval":
            self._interval_frame.pack(fill=tk.X, pady=2)
        else:
            self._custom_hint.pack(anchor="w", pady=2)

        self._sync_template_to_fields()

    def _sync_template_to_fields(self) -> None:
        stype = self._schedule_type_var.get()
        if stype == "Custom":
            return

        hh = self._safe_padded(self._hour_var.get(), 0, 23, "09")
        mm = self._safe_padded(self._minute_var.get(), 0, 59, "00")

        if stype == "Daily":
            self._on_calendar_var.set(f"*-*-* {hh}:{mm}:00")
            self._on_boot_var.set("")
            self._on_active_var.set("")
        elif stype == "Weekly (Days)":
            selected_days = [d for d in self.WEEKDAYS if self._weekday_vars[d].get()]
            day_expr = ",".join(selected_days) if selected_days else "*"
            self._on_calendar_var.set(f"{day_expr} *-*-* {hh}:{mm}:00")
            self._on_boot_var.set("")
            self._on_active_var.set("")
        elif stype == "Monthly (Months)":
            selected_months = [
                code for _, code in self.MONTHS if self._month_vars[code].get()
            ]
            month_expr = ",".join(selected_months) if selected_months else "*"
            dom = self._safe_padded(self._month_day_var.get(), 1, 31, "01")
            self._on_calendar_var.set(f"*-{month_expr}-{dom} {hh}:{mm}:00")
            self._on_boot_var.set("")
            self._on_active_var.set("")
        elif stype == "After Boot":
            val = self._safe_positive_int(self._boot_val_var.get(), "5")
            unit = self._boot_unit_var.get() or "min"
            self._on_calendar_var.set("")
            self._on_boot_var.set(f"{val}{unit}")
            self._on_active_var.set("")
        elif stype == "Every Interval":
            val = self._safe_positive_int(self._interval_val_var.get(), "30")
            unit = self._interval_unit_var.get() or "min"
            self._on_calendar_var.set("")
            self._on_active_var.set(f"{val}{unit}")
            if not self._on_boot_var.get().strip():
                self._on_boot_var.set("1min")

    @staticmethod
    def _safe_padded(raw: str, min_v: int, max_v: int, default: str) -> str:
        try:
            num = int(raw.strip())
            num = max(min_v, min(max_v, num))
            return f"{num:02d}"
        except ValueError:
            return default

    @staticmethod
    def _safe_positive_int(raw: str, default: str) -> str:
        try:
            num = int(raw.strip())
            return str(max(1, num))
        except ValueError:
            return default

    def _browse_exec(self) -> None:
        path = filedialog.askopenfilename(
            parent=self, title="Select Executable or Script"
        )
        if path:
            self._exec_var.set(path)

    def _browse_workdir(self) -> None:
        path = filedialog.askdirectory(
            parent=self, title="Select Working Directory"
        )
        if path:
            self._workdir_var.set(path)

    def _switch_mode(self, target_mode: str) -> None:
        if target_mode == "raw":
            svc_spec, tmr_spec = self._collect_specs()
            if self._is_create or self._service_gui_dirty or not self._initial_service_raw.strip():
                self._set_text(self._raw_service_text, render_unit_file(svc_spec))
            if tmr_spec.enabled:
                if self._is_create or self._timer_gui_dirty or not self._initial_timer_raw.strip():
                    svc_name = svc_spec.resolved_name() or "example.service"
                    self._set_text(
                        self._raw_timer_text, render_timer_file(svc_name, tmr_spec)
                    )
            elif not self._get_text(self._raw_timer_text).strip():
                svc_name = svc_spec.resolved_name() or "example.service"
                self._set_text(
                    self._raw_timer_text,
                    render_timer_file(
                        svc_name,
                        TimerUnitSpec(enabled=True, on_calendar="daily"),
                    ),
                )
            self._gui_frame.pack_forget()
            self._raw_frame.pack(fill=tk.BOTH, expand=True)
        else:
            scope = self._current_scope()
            svc_raw = self._get_text(self._raw_service_text)
            if svc_raw.strip():
                parsed_svc = parse_service_text(svc_raw, self._name_var.get(), scope)
                self._type_var.set(parsed_svc.service_type or "simple")
                self._desc_var.set(parsed_svc.description)
                self._exec_var.set(parsed_svc.exec_start)
                self._workdir_var.set(parsed_svc.working_directory)
                self._user_var.set(parsed_svc.user)
                self._restart_var.set(parsed_svc.restart_policy)
                self._wanted_by_var.set(parsed_svc.wanted_by)
                self._on_wanted_entry_changed()

                known_after = {t for t, _ in COMMON_AFTER_TARGETS}
                self._extra_after_targets = [
                    t for t in parsed_svc.after_targets if t not in known_after
                ]
                for target, _ in COMMON_AFTER_TARGETS:
                    self._after_target_vars[target].set(target in parsed_svc.after_targets)

                self._extra_exec_starts = list(parsed_svc.extra_exec_starts)
                self._extra_unit_lines = list(parsed_svc.extra_unit_lines)
                self._extra_service_lines = list(parsed_svc.extra_service_lines)
                self._extra_install_lines = list(parsed_svc.extra_install_lines)
                self._extra_sections = list(parsed_svc.extra_sections)

                self._advanced_opts = {
                    "environment": list(parsed_svc.environment),
                    "exec_start_pre": parsed_svc.exec_start_pre,
                    "exec_stop": parsed_svc.exec_stop,
                    "restart_sec": parsed_svc.restart_sec or "5",
                    "standard_output": parsed_svc.standard_output,
                    "standard_error": parsed_svc.standard_error,
                    "nice": parsed_svc.nice,
                    "memory_max": parsed_svc.memory_max,
                    "no_new_privileges": parsed_svc.no_new_privileges,
                    "private_tmp": parsed_svc.private_tmp,
                    "protect_system": parsed_svc.protect_system,
                }
                self._update_advanced_summary()
                self._service_gui_dirty = False

            tmr_raw = self._get_text(self._raw_timer_text)
            if tmr_raw.strip() and self._timer_enabled_var.get():
                parsed_tmr = parse_timer_text(tmr_raw)
                self._schedule_type_var.set("Custom")
                self._timer_desc_var.set(parsed_tmr.description)
                self._on_calendar_var.set(parsed_tmr.on_calendar)
                self._on_boot_var.set(parsed_tmr.on_boot_sec)
                self._on_active_var.set(parsed_tmr.on_unit_active_sec)
                self._accuracy_var.set(parsed_tmr.accuracy_sec)
                self._persistent_var.set(parsed_tmr.persistent)
                self._timer_wanted_by = parsed_tmr.wanted_by
                self._timer_unit_target = parsed_tmr.unit_target
                self._timer_extra_unit_lines = list(parsed_tmr.extra_unit_lines)
                self._timer_extra_timer_lines = list(parsed_tmr.extra_timer_lines)
                self._timer_extra_install_lines = list(parsed_tmr.extra_install_lines)
                self._timer_extra_sections = list(parsed_tmr.extra_sections)
                self._timer_gui_dirty = False

            self._raw_frame.pack_forget()
            self._gui_frame.pack(fill=tk.BOTH, expand=True)
            self._toggle_timer_fields()
            self._schedule_calendar_preview()

    def _current_scope(self) -> ScopeType:
        return "user" if self._scope_var.get() == "user" else "system"

    def _collect_specs(self) -> Tuple[ServiceUnitSpec, TimerUnitSpec]:
        scope = self._current_scope()
        selected_after = [
            target
            for target, _ in COMMON_AFTER_TARGETS
            if self._after_target_vars[target].get()
        ]
        after_targets = [*selected_after, *self._extra_after_targets]

        env_list = self._advanced_opts.get("environment", [])
        svc_spec = ServiceUnitSpec(
            name=self._name_var.get().strip(),
            description=self._desc_var.get().strip(),
            exec_start=self._exec_var.get().strip(),
            working_directory=self._workdir_var.get().strip(),
            user=self._user_var.get().strip(),
            restart_policy=self._restart_var.get().strip(),
            scope=scope,
            service_type=self._type_var.get().strip() or "simple",
            after_targets=after_targets,
            wanted_by=self._wanted_by_var.get().strip(),
            environment=list(env_list) if isinstance(env_list, list) else [],
            exec_start_pre=str(self._advanced_opts.get("exec_start_pre", "")),
            exec_stop=str(self._advanced_opts.get("exec_stop", "")),
            restart_sec=str(self._advanced_opts.get("restart_sec", "5")),
            standard_output=str(self._advanced_opts.get("standard_output", "")),
            standard_error=str(self._advanced_opts.get("standard_error", "")),
            nice=str(self._advanced_opts.get("nice", "")),
            memory_max=str(self._advanced_opts.get("memory_max", "")),
            no_new_privileges=bool(self._advanced_opts.get("no_new_privileges", False)),
            private_tmp=bool(self._advanced_opts.get("private_tmp", False)),
            protect_system=str(self._advanced_opts.get("protect_system", "")),
            extra_exec_starts=list(self._extra_exec_starts),
            extra_unit_lines=list(self._extra_unit_lines),
            extra_service_lines=list(self._extra_service_lines),
            extra_install_lines=list(self._extra_install_lines),
            extra_sections=list(self._extra_sections),
        )
        tmr_spec = TimerUnitSpec(
            enabled=self._timer_enabled_var.get(),
            description=self._timer_desc_var.get().strip(),
            on_calendar=self._on_calendar_var.get().strip(),
            on_boot_sec=self._on_boot_var.get().strip(),
            on_unit_active_sec=self._on_active_var.get().strip(),
            persistent=self._persistent_var.get(),
            accuracy_sec=self._accuracy_var.get().strip(),
            wanted_by=self._timer_wanted_by,
            unit_target=self._timer_unit_target,
            extra_unit_lines=list(self._timer_extra_unit_lines),
            extra_timer_lines=list(self._timer_extra_timer_lines),
            extra_install_lines=list(self._timer_extra_install_lines),
            extra_sections=list(self._timer_extra_sections),
        )
        return svc_spec, tmr_spec

    @staticmethod
    def _set_text(widget: tk.Text, content: str) -> None:
        widget.delete("1.0", tk.END)
        widget.insert("1.0", content)

    @staticmethod
    def _get_text(widget: tk.Text) -> str:
        return widget.get("1.0", tk.END)

    def validate_and_get_payload(
        self,
    ) -> Optional[Tuple[str, ScopeType, str, Optional[str]]]:
        """Validate inputs and return (normalized_name, scope, service_text, timer_text_or_none)."""
        name = self._name_var.get().strip()
        valid_name, name_err = validate_service_name(name)
        if not valid_name:
            messagebox.showwarning("Invalid Service Name", name_err, parent=self)
            return None

        normalized = normalize_service_name(name)
        scope = self._current_scope()

        if self._mode_var.get() == "raw":
            svc_text = self._get_text(self._raw_service_text).strip() + "\n"
            if not svc_text.strip():
                messagebox.showwarning(
                    "Empty Service File",
                    "Service file content cannot be empty.",
                    parent=self,
                )
                return None

            tmr_text: Optional[str] = None
            if self._timer_enabled_var.get():
                raw_t = self._get_text(self._raw_timer_text).strip()
                if not raw_t:
                    messagebox.showwarning(
                        "Empty Timer File",
                        "Timer is enabled, so timer file content cannot be empty.",
                        parent=self,
                    )
                    return None
                tmr_text = raw_t + "\n"

            return normalized, scope, svc_text, tmr_text

        svc_spec, tmr_spec = self._collect_specs()
        valid_exec, exec_err = validate_exec_start(svc_spec.exec_start)
        if not valid_exec:
            messagebox.showwarning("Invalid Command", exec_err, parent=self)
            return None

        svc_text = render_unit_file(svc_spec)
        tmr_text = None
        if tmr_spec.enabled:
            if not (
                tmr_spec.on_calendar
                or tmr_spec.on_boot_sec
                or tmr_spec.on_unit_active_sec
            ):
                messagebox.showwarning(
                    "Invalid Timer Schedule",
                    "Specify at least one schedule (OnCalendar, OnBootSec, or OnUnitActiveSec).",
                    parent=self,
                )
                return None
            tmr_text = render_timer_file(normalized, tmr_spec)

        return normalized, scope, svc_text, tmr_text


class UnitEditorDialog(tk.Toplevel):
    """Modal split-view dialog for editing an existing .service and .timer unit."""

    def __init__(
        self,
        parent: tk.Misc,
        unit_name: str,
        scope: ScopeType,
        service_raw: str,
        timer_raw: str,
        on_save: Callable[[str, ScopeType, str, Optional[str]], None],
    ) -> None:
        super().__init__(parent)
        self.title(f"Edit Service & Timer — {unit_name}")
        self.geometry("1040x720")
        self.minsize(860, 560)
        self.configure(bg=COLORS["bg"])
        self.transient(parent)
        self.grab_set()

        self._on_save = on_save

        parsed_svc = parse_service_text(service_raw, unit_name, scope)
        parsed_tmr = parse_timer_text(timer_raw)

        wrapper = ttk.Frame(self, padding=12)
        wrapper.pack(fill=tk.BOTH, expand=True)

        self._editor = SplitUnitEditorFrame(
            wrapper,
            is_create=False,
            initial_service=parsed_svc,
            initial_timer=parsed_tmr,
            initial_service_raw=service_raw,
            initial_timer_raw=timer_raw,
        )
        self._editor.pack(fill=tk.BOTH, expand=True)

        footer = ttk.Frame(wrapper)
        footer.pack(fill=tk.X, pady=(10, 0))

        self._cancel_btn = ttk.Button(footer, text="Cancel", command=self.destroy)
        self._cancel_btn.pack(side=tk.RIGHT, padx=(8, 0))
        attach_tooltip(self._cancel_btn, "Discard unsaved changes and close.")

        self._save_btn = ttk.Button(
            footer,
            text="Save & Reload",
            style="Accent.TButton",
            command=self._handle_save,
        )
        self._save_btn.pack(side=tk.RIGHT)
        attach_tooltip(
            self._save_btn,
            "Verify unit files, write to disk, and run systemctl daemon-reload.",
        )

    def set_busy(self, busy: bool) -> None:
        """Disable or re-enable dialog buttons while verifying/saving."""
        state = tk.DISABLED if busy else tk.NORMAL
        if self.winfo_exists():
            self._save_btn.configure(state=state)
            self._cancel_btn.configure(state=state)

    def _handle_save(self) -> None:
        payload = self._editor.validate_and_get_payload()
        if payload is None:
            return
        name, scope, svc_text, tmr_text = payload
        self.set_busy(True)
        self._on_save(name, scope, svc_text, tmr_text)


class DropInEditorDialog(tk.Toplevel):
    """Modal dialog for editing a systemd drop-in override.conf safely."""

    def __init__(
        self,
        parent: tk.Misc,
        unit_name: str,
        scope: ScopeType,
        dropin_path: str,
        initial_content: str,
        on_save: Callable[[str, ScopeType, str], None],
    ) -> None:
        super().__init__(parent)
        self.title(f"Drop-in Override — {unit_name}")
        self.geometry("760x520")
        self.minsize(600, 400)
        self.configure(bg=COLORS["bg"])
        self.transient(parent)
        self.grab_set()

        self._unit_name = unit_name
        self._scope = scope
        self._on_save = on_save

        wrapper = ttk.Frame(self, padding=12)
        wrapper.pack(fill=tk.BOTH, expand=True)

        ttk.Label(
            wrapper,
            text=f"Override file: {dropin_path}",
            style="Title.TLabel",
        ).pack(anchor="w")
        ttk.Label(
            wrapper,
            text="Drop-in overrides safely extend package services without losing upstream package updates.",
            style="Muted.TLabel",
        ).pack(anchor="w", pady=(2, 8))

        text_frame = ttk.Frame(wrapper)
        text_frame.pack(fill=tk.BOTH, expand=True)
        self._text = tk.Text(
            text_frame,
            wrap=tk.NONE,
            font=("TkFixedFont", 9),
            padx=8,
            pady=8,
            undo=True,
            bg=COLORS["input_bg"],
            fg=COLORS["input_fg"],
            insertbackground=COLORS["fg"],
            selectbackground=COLORS["select_bg"],
            selectforeground=COLORS["select_fg"],
        )
        y_scroll = ttk.Scrollbar(text_frame, orient=tk.VERTICAL, command=self._text.yview)
        self._text.configure(yscrollcommand=y_scroll.set)
        self._text.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        y_scroll.pack(side=tk.RIGHT, fill=tk.Y)
        self._text.insert("1.0", initial_content)

        footer = ttk.Frame(wrapper)
        footer.pack(fill=tk.X, pady=(10, 0))
        self._cancel_btn = ttk.Button(footer, text="Cancel", command=self.destroy)
        self._cancel_btn.pack(side=tk.RIGHT, padx=(8, 0))
        self._save_btn = ttk.Button(
            footer,
            text="Save Override & Reload",
            style="Accent.TButton",
            command=self._handle_save,
        )
        self._save_btn.pack(side=tk.RIGHT)
        attach_tooltip(
            self._save_btn,
            "Write override.conf and run systemctl daemon-reload.",
        )

    def set_busy(self, busy: bool) -> None:
        """Disable or re-enable dialog buttons while saving."""
        state = tk.DISABLED if busy else tk.NORMAL
        if self.winfo_exists():
            self._save_btn.configure(state=state)
            self._cancel_btn.configure(state=state)

    def _handle_save(self) -> None:
        content = self._text.get("1.0", tk.END).strip() + "\n"
        if not content.strip():
            messagebox.showwarning(
                "Empty Override",
                "Override file content cannot be empty.",
                parent=self,
            )
            return
        self.set_busy(True)
        self._on_save(self._unit_name, self._scope, content)

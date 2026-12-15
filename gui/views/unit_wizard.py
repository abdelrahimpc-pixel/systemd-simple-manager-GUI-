"""Modal wizard dialog for creating a new systemd .service and optional .timer unit."""

import tkinter as tk
from tkinter import ttk
from typing import Callable, Optional

from core.systemd_cli import ScopeType
from core.unit_file import ServiceUnitSpec, TimerUnitSpec
from gui.views.split_unit_editor import SplitUnitEditorFrame
from gui.widgets.tooltip import attach_tooltip


class CreateServiceWizard(tk.Toplevel):
    """Split-view dialog for creating a .service (left) and .timer (right) unit."""

    def __init__(
        self,
        parent: tk.Misc,
        default_scope: ScopeType,
        on_submit: Callable[[str, ScopeType, str, Optional[str], bool], None],
    ) -> None:
        super().__init__(parent)
        self.title("Create New Systemd Service & Timer")
        self.geometry("1040x720")
        self.minsize(860, 560)
        self.transient(parent)
        self.grab_set()

        self._on_submit = on_submit
        self._start_now_var = tk.BooleanVar(value=True)

        wrapper = ttk.Frame(self, padding=12)
        wrapper.pack(fill=tk.BOTH, expand=True)

        self._editor = SplitUnitEditorFrame(
            wrapper,
            is_create=True,
            initial_service=ServiceUnitSpec(name="", scope=default_scope),
            initial_timer=TimerUnitSpec(enabled=False, persistent=True),
        )
        self._editor.pack(fill=tk.BOTH, expand=True)

        footer = ttk.Frame(wrapper)
        footer.pack(fill=tk.X, pady=(10, 0))

        start_cb = ttk.Checkbutton(
            footer,
            text="Enable on boot and start immediately after creation",
            variable=self._start_now_var,
        )
        start_cb.pack(side=tk.LEFT)
        attach_tooltip(
            start_cb,
            "Automatically enables and starts the new service (or its .timer if enabled).",
        )

        self._cancel_btn = ttk.Button(footer, text="Cancel", command=self.destroy)
        self._cancel_btn.pack(side=tk.RIGHT, padx=(8, 0))
        attach_tooltip(self._cancel_btn, "Close without creating any unit files.")

        self._create_btn = ttk.Button(
            footer,
            text="Create",
            style="Accent.TButton",
            command=self._handle_submit,
        )
        self._create_btn.pack(side=tk.RIGHT)
        attach_tooltip(self._create_btn, "Save the .service (and optional .timer) unit files.")

    def set_busy(self, busy: bool) -> None:
        """Disable or re-enable action buttons while verifying/saving."""
        state = tk.DISABLED if busy else tk.NORMAL
        if self.winfo_exists():
            self._create_btn.configure(state=state)
            self._cancel_btn.configure(state=state)

    def _handle_submit(self) -> None:
        payload = self._editor.validate_and_get_payload()
        if payload is None:
            return
        name, scope, svc_text, tmr_text = payload
        start_now = self._start_now_var.get()
        self.set_busy(True)
        self._on_submit(name, scope, svc_text, tmr_text, start_now)

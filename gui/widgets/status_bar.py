"""Bottom status bar widget for displaying environment and operation state."""

import tkinter as tk
from tkinter import ttk


class StatusBar(ttk.Frame):
    """Displays current operation status on the left and OS/scope info on the right."""

    def __init__(self, parent: tk.Widget) -> None:
        super().__init__(parent, padding=(8, 4))
        self._message_var = tk.StringVar(value="Ready")
        self._env_var = tk.StringVar(value="")

        self._message_label = ttk.Label(
            self, textvariable=self._message_var, anchor="w"
        )
        self._message_label.pack(side=tk.LEFT, fill=tk.X, expand=True)

        self._env_label = ttk.Label(
            self, textvariable=self._env_var, style="Muted.TLabel", anchor="e"
        )
        self._env_label.pack(side=tk.RIGHT)

    def set_message(self, message: str) -> None:
        """Update the left-hand status message."""
        self._message_var.set(message)

    def set_environment_info(self, info: str) -> None:
        """Update the right-hand environment summary."""
        self._env_var.set(info)

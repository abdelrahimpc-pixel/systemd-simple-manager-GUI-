"""Lightweight hover tooltip widget for Tkinter/ttk controls."""

import tkinter as tk
from typing import Optional


class ToolTip:
    """Displays a floating tooltip window when hovering over a Tkinter widget."""

    def __init__(
        self,
        widget: tk.Misc,
        text: str,
        delay_ms: int = 450,
    ) -> None:
        self._widget = widget
        self._text = text
        self._delay_ms = delay_ms
        self._after_id: Optional[str] = None
        self._tip_window: Optional[tk.Toplevel] = None

        self._widget.bind("<Enter>", self._schedule_show, add="+")
        self._widget.bind("<Leave>", self._hide, add="+")
        self._widget.bind("<ButtonPress>", self._hide, add="+")

    def update_text(self, text: str) -> None:
        """Update the tooltip text dynamically."""
        self._text = text

    def _schedule_show(self, _event: tk.Event) -> None:
        self._cancel_pending()
        self._after_id = self._widget.after(self._delay_ms, self._show)

    def _cancel_pending(self) -> None:
        if self._after_id is not None:
            try:
                self._widget.after_cancel(self._after_id)
            except tk.TclError:
                pass
            self._after_id = None

    def _show(self) -> None:
        if self._tip_window is not None or not self._text:
            return
        try:
            if not self._widget.winfo_exists():
                return
            x = self._widget.winfo_rootx() + 16
            y = self._widget.winfo_rooty() + self._widget.winfo_height() + 6
        except tk.TclError:
            return

        tip = tk.Toplevel(self._widget)
        tip.wm_overrideredirect(True)

        label = tk.Label(
            tip,
            text=self._text,
            justify=tk.LEFT,
            background="#1f2328",
            foreground="#ffffff",
            relief=tk.SOLID,
            borderwidth=1,
            padx=8,
            pady=5,
            wraplength=290,
            font=("TkDefaultFont", 8),
        )
        label.pack()

        # Clamp position so tooltip stays inside the visible screen
        tip.update_idletasks()
        tip_w = tip.winfo_reqwidth()
        tip_h = tip.winfo_reqheight()
        screen_w = tip.winfo_screenwidth()
        screen_h = tip.winfo_screenheight()

        if x + tip_w > screen_w - 8:
            x = max(8, screen_w - tip_w - 8)
        if y + tip_h > screen_h - 8:
            y = max(8, self._widget.winfo_rooty() - tip_h - 6)

        tip.wm_geometry(f"+{x}+{y}")
        self._tip_window = tip

    def _hide(self, _event: Optional[tk.Event] = None) -> None:
        self._cancel_pending()
        if self._tip_window is not None:
            try:
                self._tip_window.destroy()
            except tk.TclError:
                pass
            self._tip_window = None


def attach_tooltip(widget: tk.Misc, text: str, delay_ms: int = 450) -> ToolTip:
    """Attach a hover tooltip to any Tkinter/ttk widget and return it."""
    return ToolTip(widget, text, delay_ms=delay_ms)

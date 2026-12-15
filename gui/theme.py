"""Visual theme and styling helpers for Tkinter/ttk (Light & Dark modes)."""

import tkinter as tk
from tkinter import ttk
from typing import Dict

LIGHT_COLORS: Dict[str, str] = {
    "bg": "#f5f6f8",
    "surface": "#ffffff",
    "fg": "#1f2328",
    "muted": "#59636e",
    "accent": "#0969da",
    "active": "#1a7f37",
    "failed": "#cf222e",
    "inactive": "#6e7781",
    "activating": "#9a6700",
    "border": "#d0d7de",
    "select_bg": "#ddf4ff",
    "select_fg": "#1f2328",
    "input_bg": "#ffffff",
    "input_fg": "#1f2328",
    "heading_bg": "#eaeef2",
}

DARK_COLORS: Dict[str, str] = {
    "bg": "#1e222a",
    "surface": "#282c34",
    "fg": "#e6edf3",
    "muted": "#9da5b4",
    "accent": "#58a6ff",
    "active": "#3fb950",
    "failed": "#f85149",
    "inactive": "#8b949e",
    "activating": "#d29922",
    "border": "#3b4048",
    "select_bg": "#2c4c7c",
    "select_fg": "#ffffff",
    "input_bg": "#21252b",
    "input_fg": "#e6edf3",
    "heading_bg": "#2c313c",
}

# Active palette mutated in-place by apply_theme so existing references stay synced.
COLORS: Dict[str, str] = dict(LIGHT_COLORS)


def get_colors(mode: str = "light") -> Dict[str, str]:
    """Return a copy of the color palette for 'light' or 'dark'."""
    return dict(DARK_COLORS if mode == "dark" else LIGHT_COLORS)


def apply_theme(root: tk.Tk, mode: str = "light") -> ttk.Style:
    """Configure a clean, cross-distro ttk theme in light or dark mode."""
    palette = get_colors(mode)
    COLORS.clear()
    COLORS.update(palette)

    style = ttk.Style(root)
    available = style.theme_names()
    if "clam" in available:
        style.theme_use("clam")

    root.configure(bg=palette["bg"])

    style.configure("TFrame", background=palette["bg"])
    style.configure("Card.TFrame", background=palette["surface"])
    style.configure("TLabelframe", background=palette["bg"], foreground=palette["fg"])
    style.configure(
        "TLabelframe.Label",
        background=palette["bg"],
        foreground=palette["fg"],
        font=("TkDefaultFont", 9, "bold"),
    )
    style.configure("TLabel", background=palette["bg"], foreground=palette["fg"])
    style.configure("Muted.TLabel", background=palette["bg"], foreground=palette["muted"])
    style.configure(
        "Title.TLabel",
        background=palette["bg"],
        foreground=palette["fg"],
        font=("TkDefaultFont", 11, "bold"),
    )
    style.configure(
        "TButton",
        padding=(10, 5),
        background=palette["surface"],
        foreground=palette["fg"],
        bordercolor=palette["border"],
    )
    style.map(
        "TButton",
        background=[("active", palette["heading_bg"]), ("disabled", palette["bg"])],
        foreground=[("disabled", palette["muted"])],
    )
    style.configure(
        "Accent.TButton",
        padding=(10, 5),
        background=palette["surface"],
        foreground=palette["accent"],
        bordercolor=palette["accent"],
    )
    style.configure(
        "TCheckbutton",
        background=palette["bg"],
        foreground=palette["fg"],
    )
    style.map(
        "TCheckbutton",
        background=[("active", palette["bg"])],
    )
    style.configure(
        "TRadiobutton",
        background=palette["bg"],
        foreground=palette["fg"],
    )
    style.map(
        "TRadiobutton",
        background=[("active", palette["bg"])],
    )
    style.configure(
        "TEntry",
        fieldbackground=palette["input_bg"],
        foreground=palette["input_fg"],
        insertcolor=palette["fg"],
        bordercolor=palette["border"],
    )
    style.configure(
        "TCombobox",
        fieldbackground=palette["input_bg"],
        background=palette["surface"],
        foreground=palette["input_fg"],
        bordercolor=palette["border"],
    )
    style.map(
        "TCombobox",
        fieldbackground=[("readonly", palette["input_bg"])],
        foreground=[("readonly", palette["input_fg"])],
    )
    style.configure(
        "TNotebook",
        background=palette["bg"],
        bordercolor=palette["border"],
    )
    style.configure(
        "TNotebook.Tab",
        background=palette["heading_bg"],
        foreground=palette["fg"],
        padding=(10, 4),
    )
    style.map(
        "TNotebook.Tab",
        background=[("selected", palette["surface"])],
        foreground=[("selected", palette["accent"])],
    )
    style.configure(
        "Treeview",
        rowheight=26,
        background=palette["surface"],
        fieldbackground=palette["surface"],
        foreground=palette["fg"],
        bordercolor=palette["border"],
    )
    style.map(
        "Treeview",
        background=[("selected", palette["select_bg"])],
        foreground=[("selected", palette["select_fg"])],
    )
    style.configure(
        "Treeview.Heading",
        background=palette["heading_bg"],
        foreground=palette["fg"],
        font=("TkDefaultFont", 9, "bold"),
    )

    return style


def apply_text_widget_theme(widget: tk.Text, mode: str = "light") -> None:
    """Update a tk.Text widget's colors to match the active theme."""
    palette = get_colors(mode)
    widget.configure(
        bg=palette["input_bg"],
        fg=palette["input_fg"],
        insertbackground=palette["fg"],
        selectbackground=palette["select_bg"],
        selectforeground=palette["select_fg"],
    )

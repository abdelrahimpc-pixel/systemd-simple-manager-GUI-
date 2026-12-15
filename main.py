"""Application entry point for systemd-gui."""

import sys


def main() -> int:
    """Launch the Tkinter GUI or report missing Tkinter dependency."""
    try:
        from gui.app import SystemdManagerApp
    except ImportError as exc:
        if "tkinter" in str(exc).lower():
            print(
                "Error: Python Tkinter is not installed. "
                "On Debian/Ubuntu, install it with: sudo apt install python3-tk",
                file=sys.stderr,
            )
            return 1
        raise

    app = SystemdManagerApp()
    app.mainloop()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

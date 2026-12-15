"""Persistent application settings (theme, auto-refresh) stored in XDG_CONFIG_HOME."""

from dataclasses import asdict, dataclass
import json
import os
from pathlib import Path
from typing import Literal, Optional

ThemeMode = Literal["light", "dark"]


@dataclass
class AppSettings:
    """User preferences persisted across sessions."""

    theme: ThemeMode = "light"
    auto_refresh_sec: int = 0


class SettingsStore:
    """Loads and saves AppSettings to ~/.config/systemd-gui/settings.json."""

    def __init__(self, path: Optional[Path] = None) -> None:
        if path is None:
            config_home = Path(
                os.environ.get("XDG_CONFIG_HOME", Path.home() / ".config")
            )
            path = config_home / "systemd-gui" / "settings.json"
        self._path = path

    def load(self) -> AppSettings:
        """Load settings from disk, falling back to defaults on error."""
        if not self._path.is_file():
            return AppSettings()
        try:
            data = json.loads(self._path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return AppSettings()

        if not isinstance(data, dict):
            return AppSettings()

        theme: ThemeMode = "dark" if data.get("theme") == "dark" else "light"
        raw_refresh = data.get("auto_refresh_sec", 0)
        refresh_sec = raw_refresh if (not isinstance(raw_refresh, bool) and isinstance(raw_refresh, int) and raw_refresh >= 0) else 0
        return AppSettings(theme=theme, auto_refresh_sec=refresh_sec)

    def save(self, settings: AppSettings) -> None:
        """Persist settings to disk."""
        try:
            self._path.parent.mkdir(parents=True, exist_ok=True)
            self._path.write_text(
                json.dumps(asdict(settings), indent=2), encoding="utf-8"
            )
        except OSError:
            pass

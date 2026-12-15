"""Persistent registry for user-created and imported systemd services."""

from dataclasses import asdict, dataclass
import json
import os
from pathlib import Path
import tempfile
from typing import List, Literal, Optional, Set

from core.systemd_cli import ScopeType

OriginType = Literal["created", "imported"]


@dataclass
class ManagedServiceEntry:
    """Represents a service tracked by the application."""

    name: str
    scope: ScopeType
    origin: OriginType = "imported"


class ManagedServicesRegistry:
    """Stores and retrieves the curated list of created and imported services."""

    def __init__(self, storage_path: Optional[Path] = None) -> None:
        if storage_path is None:
            config_home = Path(
                os.environ.get("XDG_CONFIG_HOME", Path.home() / ".config")
            )
            storage_path = config_home / "systemd-gui" / "managed_services.json"

        self._storage_path = storage_path
        self._entries: List[ManagedServiceEntry] = []
        self.load()

    @property
    def storage_path(self) -> Path:
        """Return path to the JSON registry file."""
        return self._storage_path

    def load(self) -> None:
        """Load managed service entries from disk."""
        self._entries.clear()
        if not self._storage_path.is_file():
            return

        try:
            raw = json.loads(self._storage_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return

        if not isinstance(raw, list):
            return

        for item in raw:
            if not isinstance(item, dict):
                continue
            name = str(item.get("name", "")).strip()
            scope = item.get("scope", "system")
            origin = item.get("origin", "imported")
            if name and scope in ("system", "user"):
                self._entries.append(
                    ManagedServiceEntry(
                        name=name,
                        scope=scope,
                        origin="created" if origin == "created" else "imported",
                    )
                )

    def save(self) -> bool:
        """Persist managed service entries to disk atomically."""
        payload = [asdict(entry) for entry in self._entries]
        content = json.dumps(payload, indent=2)
        tmp_path: Optional[str] = None
        try:
            self._storage_path.parent.mkdir(parents=True, exist_ok=True)
            with tempfile.NamedTemporaryFile(
                mode="w",
                encoding="utf-8",
                dir=str(self._storage_path.parent),
                delete=False,
            ) as tf:
                tmp_path = tf.name
                tf.write(content)
            os.replace(tmp_path, self._storage_path)
            return True
        except OSError:
            if tmp_path and os.path.exists(tmp_path):
                try:
                    os.unlink(tmp_path)
                except OSError:
                    pass
            return False

    def add(
        self,
        name: str,
        scope: ScopeType,
        origin: OriginType = "imported",
    ) -> bool:
        """Add a service to the managed registry if not already present."""
        cleaned = name.strip()
        if not cleaned:
            return False

        for existing in self._entries:
            if existing.name == cleaned and existing.scope == scope:
                if origin == "created" and existing.origin != "created":
                    existing.origin = "created"
                    self.save()
                return False

        self._entries.append(
            ManagedServiceEntry(name=cleaned, scope=scope, origin=origin)
        )
        self.save()
        return True

    def remove(self, name: str, scope: ScopeType) -> bool:
        """Remove a service from the managed registry (does not delete the unit file)."""
        before = len(self._entries)
        self._entries = [
            e for e in self._entries if not (e.name == name and e.scope == scope)
        ]
        if len(self._entries) != before:
            self.save()
            return True
        return False

    def is_managed(self, name: str, scope: ScopeType) -> bool:
        """Return True if the given unit is in the managed list for the scope."""
        return any(e.name == name and e.scope == scope for e in self._entries)

    def get_names(self, scope: ScopeType) -> Set[str]:
        """Return the set of managed unit names for the given scope."""
        return {e.name for e in self._entries if e.scope == scope}

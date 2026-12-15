"""Distribution compatibility and systemd path detection utilities."""

import os
from pathlib import Path
import shutil
from typing import Dict, List, Optional


from dataclasses import dataclass


@dataclass(frozen=True)
class SystemEnvironment:
    """Holds detected binaries, OS metadata, and unit file directories."""

    distro_id: str
    distro_like: List[str]
    pretty_name: str
    systemctl_path: Optional[str]
    journalctl_path: Optional[str]
    systemd_analyze_path: Optional[str]
    pkexec_path: Optional[str]
    system_custom_dir: Path
    system_package_dirs: List[Path]
    user_units_dir: Path

    @property
    def is_systemd_available(self) -> bool:
        """Return True if systemctl binary is present on the system."""
        return self.systemctl_path is not None

    @property
    def is_debian_based(self) -> bool:
        """Return True if the host OS is Debian or derived from Debian."""
        return self.distro_id == "debian" or "debian" in self.distro_like


def _parse_os_release(path: Path = Path("/etc/os-release")) -> Dict[str, str]:
    """Parse key-value pairs from /etc/os-release safely."""
    data: Dict[str, str] = {}
    if not path.is_file():
        return data

    try:
        for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, value = line.split("=", 1)
            data[key.strip()] = value.strip().strip('"').strip("'")
    except OSError:
        return data
    return data


def _resolve_existing_unique_dirs(candidates: List[Path]) -> List[Path]:
    """Return existing directories deduplicated by resolved real path (handles usrmerge)."""
    seen_real_paths = set()
    unique_dirs: List[Path] = []

    for candidate in candidates:
        if not candidate.is_dir():
            continue
        try:
            real_path = candidate.resolve()
        except OSError:
            real_path = candidate

        if real_path not in seen_real_paths:
            seen_real_paths.add(real_path)
            unique_dirs.append(candidate)

    return unique_dirs


def detect_environment() -> SystemEnvironment:
    """Detect host distribution details, systemd tools, and unit directories."""
    os_info = _parse_os_release()
    distro_id = os_info.get("ID", "unknown").lower()
    distro_like = [
        item.strip().lower()
        for item in os_info.get("ID_LIKE", "").split()
        if item.strip()
    ]
    pretty_name = os_info.get("PRETTY_NAME", "Linux")

    system_custom_dir = Path("/etc/systemd/system")
    package_candidates = [
        Path("/lib/systemd/system"),
        Path("/usr/lib/systemd/system"),
        Path("/usr/local/lib/systemd/system"),
    ]
    xdg_config = Path(os.environ.get("XDG_CONFIG_HOME", Path.home() / ".config"))
    user_units_dir = xdg_config / "systemd" / "user"

    return SystemEnvironment(
        distro_id=distro_id,
        distro_like=distro_like,
        pretty_name=pretty_name,
        systemctl_path=shutil.which("systemctl"),
        journalctl_path=shutil.which("journalctl"),
        systemd_analyze_path=shutil.which("systemd-analyze"),
        pkexec_path=shutil.which("pkexec"),
        system_custom_dir=system_custom_dir,
        system_package_dirs=_resolve_existing_unique_dirs(package_candidates),
        user_units_dir=user_units_dir,
    )

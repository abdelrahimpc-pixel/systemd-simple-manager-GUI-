"""Input validation helpers for service names and unit configuration fields."""

import re
from typing import Tuple

_VALID_UNIT_NAME_RE = re.compile(r"^[a-zA-Z0-9:_.@-]+$")


def normalize_service_name(name: str) -> str:
    """Ensure the service name ends with the .service suffix."""
    cleaned = name.strip()
    if not cleaned:
        return ""
    if not cleaned.endswith(".service"):
        return f"{cleaned}.service"
    return cleaned


def validate_service_name(name: str) -> Tuple[bool, str]:
    """Validate a systemd service unit name according to systemd rules."""
    cleaned = name.strip()
    if not cleaned:
        return False, "Service name cannot be empty."

    if cleaned.startswith("-"):
        return False, "Service name cannot start with '-'."

    normalized = normalize_service_name(cleaned)
    base_name = normalized[:-8] if normalized.endswith(".service") else normalized
    if not base_name or all(ch == "." for ch in base_name):
        return False, "Service name must contain at least one valid character."

    if len(normalized) > 255:
        return False, "Service name must not exceed 255 characters."

    if not _VALID_UNIT_NAME_RE.match(normalized):
        return (
            False,
            "Service name may only contain letters, digits, ':', '_', '.', '@', and '-'.",
        )

    return True, ""


def validate_exec_start(command: str) -> Tuple[bool, str]:
    """Validate the ExecStart command string."""
    cleaned = command.strip()
    if not cleaned:
        return False, "ExecStart command cannot be empty."
    if "\n" in cleaned or "\r" in cleaned:
        return False, "ExecStart command must be a single line."
    return True, ""


def validate_single_line(value: str, field_name: str = "Field") -> Tuple[bool, str]:
    """Validate that an optional unit directive value contains no newline characters."""
    if "\n" in value or "\r" in value:
        return False, f"{field_name} must be a single line (no newline characters)."
    return True, ""


def sanitize_single_line(value: str) -> str:
    """Strip and collapse any CR/LF characters into spaces to prevent INI directive injection."""
    if "\n" not in value and "\r" not in value:
        return value.strip()
    parts = [p.strip() for p in value.replace("\r\n", "\n").replace("\r", "\n").splitlines() if p.strip()]
    return " ".join(parts)

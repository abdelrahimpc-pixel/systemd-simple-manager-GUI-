"""Privilege elevation helpers using PolicyKit (pkexec) for safe GUI operations."""

import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
from typing import Dict, List, Optional


class PrivilegeError(RuntimeError):
    """Raised when root privileges are required but no elevation mechanism is available."""


_BATCH_PRIVILEGED_HELPER = """
import json, os, pathlib, subprocess, sys, tempfile
payload = json.load(sys.stdin)
for item in payload.get("writes", []):
    p = pathlib.Path(item["path"])
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w", encoding="utf-8", dir=str(p.parent), delete=False
        ) as tf:
            tmp_path = tf.name
            tf.write(item["content"])
        os.chmod(tmp_path, 0o644)
        os.replace(tmp_path, p)
    except Exception as exc:
        if tmp_path and os.path.exists(tmp_path):
            try:
                os.unlink(tmp_path)
            except OSError:
                pass
        sys.stderr.write(f"Failed to write {p}: {exc}\\n")
        sys.exit(1)
for cmd in payload.get("pre_commands", []):
    subprocess.run(cmd, capture_output=True, text=True, check=False)
for rm_path in payload.get("removes", []):
    p = pathlib.Path(rm_path)
    try:
        if p.exists() or p.is_symlink():
            p.unlink()
    except OSError as exc:
        sys.stderr.write(f"Failed to remove {p}: {exc}\\n")
        sys.exit(1)
for cmd in payload.get("post_commands", []):
    res = subprocess.run(cmd, capture_output=True, text=True, check=False)
    if res.returncode != 0:
        sys.stderr.write(res.stderr or res.stdout)
        sys.exit(res.returncode)
"""


def is_root() -> bool:
    """Return True if the current process is running with effective UID 0."""
    return hasattr(os, "geteuid") and os.geteuid() == 0


def build_privileged_command(
    command: List[str],
    pkexec_path: Optional[str] = None,
) -> List[str]:
    """Wrap a command with pkexec if not already running as root."""
    if is_root():
        return command

    resolved_pkexec = pkexec_path or shutil.which("pkexec")
    if not resolved_pkexec:
        raise PrivilegeError(
            "Root privileges are required, but 'pkexec' was not found on this system."
        )

    return [resolved_pkexec, *command]


def is_pkexec_cancelled(returncode: int) -> bool:
    """Return True if pkexec exited because the user dismissed the auth dialog."""
    return returncode in (126, 127)


def run_privileged_batch(
    writes: Optional[List[Dict[str, str]]] = None,
    removes: Optional[List[str]] = None,
    pre_commands: Optional[List[List[str]]] = None,
    post_commands: Optional[List[List[str]]] = None,
    pkexec_path: Optional[str] = None,
    timeout: int = 180,
) -> subprocess.CompletedProcess:
    """Execute file writes, removals, and systemctl commands in a single pkexec call."""
    payload = {
        "writes": writes or [],
        "removes": removes or [],
        "pre_commands": pre_commands or [],
        "post_commands": post_commands or [],
    }
    cmd = build_privileged_command(
        [sys.executable, "-c", _BATCH_PRIVILEGED_HELPER],
        pkexec_path=pkexec_path,
    )
    return subprocess.run(
        cmd,
        input=json.dumps(payload),
        text=True,
        capture_output=True,
        timeout=timeout,
        check=False,
    )


def write_privileged_file(
    target_path: Path,
    content: str,
    pkexec_path: Optional[str] = None,
) -> subprocess.CompletedProcess:
    """Write text content to a root-owned path atomically, creating parent dirs if needed."""
    if is_root():
        target_path.parent.mkdir(parents=True, exist_ok=True)
        tmp_path = None
        try:
            with tempfile.NamedTemporaryFile(
                mode="w", encoding="utf-8", dir=str(target_path.parent), delete=False
            ) as tf:
                tmp_path = tf.name
                tf.write(content)
            os.chmod(tmp_path, 0o644)
            os.replace(tmp_path, target_path)
            return subprocess.CompletedProcess(
                args=["direct-write", str(target_path)],
                returncode=0,
                stdout="",
                stderr="",
            )
        except OSError as exc:
            if tmp_path and os.path.exists(tmp_path):
                try:
                    os.unlink(tmp_path)
                except OSError:
                    pass
            return subprocess.CompletedProcess(
                args=["direct-write", str(target_path)],
                returncode=1,
                stdout="",
                stderr=str(exc),
            )

    return run_privileged_batch(
        writes=[{"path": str(target_path), "content": content}],
        pkexec_path=pkexec_path,
    )


def remove_privileged_file(
    target_path: Path,
    pkexec_path: Optional[str] = None,
    timeout: int = 60,
) -> subprocess.CompletedProcess:
    """Delete a root-owned file safely using pkexec rm -f with a timeout."""
    if is_root():
        try:
            if target_path.exists() or target_path.is_symlink():
                target_path.unlink()
            return subprocess.CompletedProcess(
                args=["direct-unlink", str(target_path)],
                returncode=0,
                stdout="",
                stderr="",
            )
        except OSError as exc:
            return subprocess.CompletedProcess(
                args=["direct-unlink", str(target_path)],
                returncode=1,
                stdout="",
                stderr=str(exc),
            )

    cmd = build_privileged_command(
        ["rm", "-f", "--", str(target_path)], pkexec_path=pkexec_path
    )
    return subprocess.run(
        cmd,
        capture_output=True,
        text=True,
        timeout=timeout,
        check=False,
    )

"""Wrapper around systemctl, journalctl, and systemd-analyze for querying and managing services."""

from dataclasses import dataclass
import json
import subprocess
from typing import Dict, List, Literal, Optional, Set

from core.distro_compat import SystemEnvironment, detect_environment
from core.privilege import (
    PrivilegeError,
    build_privileged_command,
    is_pkexec_cancelled,
)

ScopeType = Literal["system", "user"]
ControlAction = Literal[
    "start", "stop", "restart", "reload", "enable", "disable", "mask", "unmask"
]


@dataclass
class ServiceUnit:
    """Represents a single systemd service unit and its current states."""

    name: str
    load_state: str
    active_state: str
    sub_state: str
    unit_file_state: str = "unknown"
    description: str = ""
    scope: ScopeType = "system"
    has_timer: bool = False
    is_custom: bool = False

    @property
    def short_name(self) -> str:
        """Return unit name without the .service suffix."""
        return self.name[:-8] if self.name.endswith(".service") else self.name


@dataclass
class CommandResult:
    """Structured result for executed systemd commands."""

    success: bool
    stdout: str
    stderr: str
    returncode: int
    cancelled: bool = False


def format_memory_bytes(raw_value: str) -> str:
    """Format systemctl MemoryCurrent byte string into human-readable units."""
    cleaned = raw_value.strip()
    if not cleaned or cleaned in ("[not set]", "18446744073709551615"):
        return "N/A"
    try:
        num = int(cleaned)
    except ValueError:
        return "N/A"
    if num <= 0:
        return "0 B"
    for unit in ("B", "KB", "MB", "GB"):
        if num < 1024 or unit == "GB":
            return f"{num:.1f} {unit}" if unit != "B" else f"{num} B"
        num /= 1024.0
    return f"{num:.1f} GB"


class SystemdClient:
    """Provides safe, cross-distro access to systemctl, journalctl, and systemd-analyze."""

    def __init__(self, env: Optional[SystemEnvironment] = None) -> None:
        self.env = env or detect_environment()

    def _base_systemctl_cmd(self, scope: ScopeType) -> List[str]:
        if not self.env.systemctl_path:
            raise FileNotFoundError("systemctl binary not found on this system.")
        cmd = [self.env.systemctl_path]
        if scope == "user":
            cmd.append("--user")
        return cmd

    def _run_readonly(self, cmd: List[str], timeout: int = 15) -> CommandResult:
        """Execute a read-only command without privilege elevation."""
        try:
            proc = subprocess.run(
                cmd,
                capture_output=True,
                text=True,
                timeout=timeout,
                check=False,
            )
            return CommandResult(
                success=(proc.returncode == 0),
                stdout=proc.stdout,
                stderr=proc.stderr,
                returncode=proc.returncode,
            )
        except (OSError, subprocess.TimeoutExpired) as exc:
            return CommandResult(
                success=False,
                stdout="",
                stderr=str(exc),
                returncode=-1,
            )

    def _fetch_unit_file_states(self, scope: ScopeType) -> Dict[str, str]:
        """Fetch enabled/disabled/static/masked states via list-unit-files."""
        cmd = [
            *self._base_systemctl_cmd(scope),
            "list-unit-files",
            "--type=service",
            "--no-pager",
            "--no-legend",
        ]
        result = self._run_readonly(cmd)
        states: Dict[str, str] = {}
        if not result.success:
            return states

        for line in result.stdout.splitlines():
            parts = line.split()
            if len(parts) >= 2:
                states[parts[0]] = parts[1]
        return states

    def list_timer_unit_names(self, scope: ScopeType = "system") -> Set[str]:
        """Return set of service base names (without .timer) that have a .timer unit."""
        cmd = [
            *self._base_systemctl_cmd(scope),
            "list-unit-files",
            "--type=timer",
            "--no-pager",
            "--no-legend",
        ]
        res = self._run_readonly(cmd)
        names: Set[str] = set()
        if not res.success:
            return names
        for line in res.stdout.splitlines():
            parts = line.split()
            if parts and parts[0].endswith(".timer"):
                names.add(f"{parts[0][:-6]}.service")
        return names

    def _parse_json_units(
        self,
        raw_json: str,
        file_states: Dict[str, str],
        scope: ScopeType,
    ) -> List[ServiceUnit]:
        entries = json.loads(raw_json)
        units: List[ServiceUnit] = []
        for item in entries:
            unit_name = item.get("unit", "")
            if not unit_name:
                continue
            units.append(
                ServiceUnit(
                    name=unit_name,
                    load_state=item.get("load", "unknown"),
                    active_state=item.get("active", "unknown"),
                    sub_state=item.get("sub", "unknown"),
                    unit_file_state=file_states.get(unit_name, "unknown"),
                    description=item.get("description", ""),
                    scope=scope,
                )
            )
        return units

    def _parse_plain_units(
        self,
        raw_text: str,
        file_states: Dict[str, str],
        scope: ScopeType,
    ) -> List[ServiceUnit]:
        units: List[ServiceUnit] = []
        for line in raw_text.splitlines():
            stripped = line.strip()
            if not stripped:
                continue
            if stripped.startswith("●"):
                stripped = stripped[1:].strip()

            parts = stripped.split(None, 4)
            if len(parts) < 4:
                continue

            unit_name, load_state, active_state, sub_state = parts[:4]
            description = parts[4] if len(parts) > 4 else ""
            units.append(
                ServiceUnit(
                    name=unit_name,
                    load_state=load_state,
                    active_state=active_state,
                    sub_state=sub_state,
                    unit_file_state=file_states.get(unit_name, "unknown"),
                    description=description,
                    scope=scope,
                )
            )
        return units

    def list_services(self, scope: ScopeType = "system") -> List[ServiceUnit]:
        """List all service units and annotate timer/custom flags."""
        file_states = self._fetch_unit_file_states(scope)
        timer_services = self.list_timer_unit_names(scope)
        custom_dir = (
            self.env.user_units_dir
            if scope == "user"
            else self.env.system_custom_dir
        )

        base_cmd = self._base_systemctl_cmd(scope)
        json_cmd = [
            *base_cmd,
            "list-units",
            "--type=service",
            "--all",
            "--no-pager",
            "--no-legend",
            "--output=json",
        ]
        json_res = self._run_readonly(json_cmd)
        units: List[ServiceUnit] = []

        if json_res.success and json_res.stdout.strip():
            try:
                units = self._parse_json_units(json_res.stdout, file_states, scope)
            except json.JSONDecodeError:
                units = []

        if not units:
            plain_cmd = [
                *base_cmd,
                "list-units",
                "--type=service",
                "--all",
                "--no-pager",
                "--no-legend",
                "--plain",
            ]
            plain_res = self._run_readonly(plain_cmd)
            if plain_res.success:
                units = self._parse_plain_units(plain_res.stdout, file_states, scope)

        loaded_names = {u.name for u in units}
        for unit_name, file_state in file_states.items():
            if unit_name not in loaded_names:
                units.append(
                    ServiceUnit(
                        name=unit_name,
                        load_state="unloaded",
                        active_state="inactive",
                        sub_state="dead",
                        unit_file_state=file_state,
                        description="",
                        scope=scope,
                    )
                )

        for unit in units:
            unit.has_timer = unit.name in timer_services
            try:
                unit.is_custom = (custom_dir / unit.name).is_file()
            except OSError:
                unit.is_custom = False

        units.sort(key=lambda u: u.name.lower())
        return units

    def control_service(
        self,
        unit_name: str,
        action: ControlAction,
        scope: ScopeType = "system",
    ) -> CommandResult:
        """Execute a lifecycle action on a service or timer unit."""
        cmd = [*self._base_systemctl_cmd(scope), action, "--", unit_name]
        timeout = 180 if scope == "system" else 60

        if scope == "system":
            try:
                cmd = build_privileged_command(cmd, pkexec_path=self.env.pkexec_path)
            except PrivilegeError as exc:
                return CommandResult(
                    success=False,
                    stdout="",
                    stderr=str(exc),
                    returncode=-1,
                )

        try:
            proc = subprocess.run(
                cmd,
                capture_output=True,
                text=True,
                timeout=timeout,
                check=False,
            )
            cancelled = scope == "system" and is_pkexec_cancelled(proc.returncode)
            return CommandResult(
                success=(proc.returncode == 0),
                stdout=proc.stdout,
                stderr=proc.stderr,
                returncode=proc.returncode,
                cancelled=cancelled,
            )
        except (OSError, subprocess.TimeoutExpired) as exc:
            return CommandResult(
                success=False,
                stdout="",
                stderr=str(exc),
                returncode=-1,
            )

    def daemon_reload(self, scope: ScopeType = "system") -> CommandResult:
        """Reload systemd manager configuration."""
        cmd = [*self._base_systemctl_cmd(scope), "daemon-reload"]
        timeout = 120 if scope == "system" else 30

        if scope == "system":
            try:
                cmd = build_privileged_command(cmd, pkexec_path=self.env.pkexec_path)
            except PrivilegeError as exc:
                return CommandResult(
                    success=False,
                    stdout="",
                    stderr=str(exc),
                    returncode=-1,
                )

        try:
            proc = subprocess.run(
                cmd,
                capture_output=True,
                text=True,
                timeout=timeout,
                check=False,
            )
            return CommandResult(
                success=(proc.returncode == 0),
                stdout=proc.stdout,
                stderr=proc.stderr,
                returncode=proc.returncode,
                cancelled=scope == "system" and is_pkexec_cancelled(proc.returncode),
            )
        except (OSError, subprocess.TimeoutExpired) as exc:
            return CommandResult(
                success=False,
                stdout="",
                stderr=str(exc),
                returncode=-1,
            )

    def get_service_status_text(
        self,
        unit_name: str,
        scope: ScopeType = "system",
    ) -> CommandResult:
        """Return detailed human-readable status output for a unit."""
        cmd = [
            *self._base_systemctl_cmd(scope),
            "status",
            "--no-pager",
            "-l",
            "--",
            unit_name,
        ]
        res = self._run_readonly(cmd)
        if res.stdout.strip():
            res.success = True
        return res

    def get_service_metrics(
        self,
        unit_name: str,
        scope: ScopeType = "system",
    ) -> str:
        """Fetch MainPID, MemoryCurrent, and ActiveEnterTimestamp via systemctl show."""
        cmd = [
            *self._base_systemctl_cmd(scope),
            "show",
            "-p",
            "MainPID",
            "-p",
            "MemoryCurrent",
            "-p",
            "ActiveEnterTimestamp",
            "--",
            unit_name,
        ]
        res = self._run_readonly(cmd)
        if not res.success:
            return ""
        props: Dict[str, str] = {}
        for line in res.stdout.splitlines():
            if "=" in line:
                k, v = line.split("=", 1)
                props[k.strip()] = v.strip()

        pid = props.get("MainPID", "0")
        pid_str = pid if pid and pid != "0" else "None"
        mem_str = format_memory_bytes(props.get("MemoryCurrent", ""))
        active_since = props.get("ActiveEnterTimestamp", "") or "N/A"
        return f"PID: {pid_str} | Memory: {mem_str} | Active Since: {active_since}"

    def get_timer_summary(
        self,
        timer_name: str,
        scope: ScopeType = "system",
    ) -> str:
        """Return a concise status string (active/enabled/next/last) for a .timer unit."""
        base = self._base_systemctl_cmd(scope)
        active_res = self._run_readonly([*base, "is-active", "--", timer_name])
        enabled_res = self._run_readonly([*base, "is-enabled", "--", timer_name])

        active_state = active_res.stdout.strip() or "inactive"
        enabled_state = enabled_res.stdout.strip() or "disabled"

        list_res = self._run_readonly(
            [*base, "list-timers", "--all", "--no-pager", "--no-legend", "--", timer_name]
        )
        schedule_info = ""
        if list_res.success and list_res.stdout.strip():
            schedule_info = f" | Schedule: {list_res.stdout.strip().splitlines()[0]}"

        return f"Timer ({timer_name}): {active_state} / {enabled_state}{schedule_info}"

    def get_service_logs(
        self,
        unit_name: str,
        lines: int = 100,
        scope: ScopeType = "system",
        priority: str = "",
    ) -> CommandResult:
        """Fetch recent journalctl log lines for a service, optionally filtered by priority."""
        if not self.env.journalctl_path:
            return CommandResult(
                success=False,
                stdout="",
                stderr="journalctl binary not found on this system.",
                returncode=-1,
            )

        cmd = [
            self.env.journalctl_path,
            "-u",
            unit_name,
            "-n",
            str(max(1, lines)),
            "--no-pager",
        ]
        if scope == "user":
            cmd.append("--user")
        if priority and priority.lower() != "all":
            cmd.extend(["-p", priority.lower()])

        return self._run_readonly(cmd, timeout=20)

    def start_live_logs_process(
        self,
        unit_name: str,
        scope: ScopeType = "system",
        priority: str = "",
        lines: int = 50,
    ) -> subprocess.Popen:
        """Spawn journalctl -f for streaming live log lines."""
        if not self.env.journalctl_path:
            raise FileNotFoundError("journalctl binary not found on this system.")

        cmd = [
            self.env.journalctl_path,
            "-u",
            unit_name,
            "-n",
            str(max(1, lines)),
            "-f",
            "--no-pager",
        ]
        if scope == "user":
            cmd.append("--user")
        if priority and priority.lower() != "all":
            cmd.extend(["-p", priority.lower()])

        return subprocess.Popen(
            cmd,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            bufsize=1,
        )

    def get_security_analysis(
        self,
        unit_name: str,
        scope: ScopeType = "system",
    ) -> str:
        """Run systemd-analyze security on a unit and return its report."""
        if not self.env.systemd_analyze_path:
            return "systemd-analyze binary not found on this system."
        cmd = [self.env.systemd_analyze_path, "security"]
        if scope == "user":
            cmd.append("--user")
        cmd.extend(["--no-pager", "--", unit_name])
        res = self._run_readonly(cmd, timeout=20)
        return res.stdout.strip() or res.stderr.strip() or "No security data available."

    def get_dependencies(
        self,
        unit_name: str,
        scope: ScopeType = "system",
    ) -> str:
        """Run systemctl list-dependencies on a unit."""
        cmd = [
            *self._base_systemctl_cmd(scope),
            "list-dependencies",
            "--no-pager",
            "--",
            unit_name,
        ]
        res = self._run_readonly(cmd, timeout=15)
        return res.stdout.strip() or res.stderr.strip() or "No dependencies found."

    def preview_calendar(self, expr: str) -> str:
        """Preview next 3 trigger timestamps for an OnCalendar expression."""
        cleaned = expr.strip()
        if not cleaned:
            return ""
        if not self.env.systemd_analyze_path:
            return "systemd-analyze not available for calendar preview."
        cmd = [
            self.env.systemd_analyze_path,
            "calendar",
            "--iterations=3",
            "--",
            cleaned,
        ]
        res = self._run_readonly(cmd, timeout=8)
        if not res.success:
            err = res.stderr.strip() or "Invalid OnCalendar expression."
            return f"Invalid: {err.splitlines()[0]}"

        next_runs: List[str] = []
        for line in res.stdout.splitlines():
            stripped = line.strip()
            if stripped.startswith("Next elapse:") or stripped.startswith("Iter."):
                _, _, val = stripped.partition(":")
                if val.strip():
                    next_runs.append(val.strip())
        if next_runs:
            return "Next runs: " + " | ".join(next_runs[:3])
        return res.stdout.strip().splitlines()[0] if res.stdout.strip() else "Valid"

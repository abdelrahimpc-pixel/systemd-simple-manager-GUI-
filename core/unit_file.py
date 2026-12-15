"""Lossless creation, parsing, verification, drop-in, backup, and saving of units."""

from dataclasses import dataclass, field
import os
from pathlib import Path
import shlex
import subprocess
import tempfile
from typing import List, Optional, Tuple
import zipfile

from core.distro_compat import SystemEnvironment
from core.privilege import (
    PrivilegeError,
    is_pkexec_cancelled,
    run_privileged_batch,
)
from core.systemd_cli import CommandResult, ScopeType, SystemdClient
from utils.validators import normalize_service_name, sanitize_single_line, validate_service_name

COMMON_AFTER_TARGETS: Tuple[Tuple[str, str], ...] = (
    ("network.target", "Basic network interfaces are configured."),
    ("network-online.target", "Wait until an active network connection is up."),
    ("local-fs.target", "Local filesystems and mounts are ready."),
    ("remote-fs.target", "Remote/NFS network filesystems are mounted."),
    ("multi-user.target", "Multi-user system services are initialized."),
    ("graphical.target", "Graphical desktop environment is ready."),
    ("sound.target", "Audio / sound card subsystem is ready."),
    ("time-sync.target", "System clock has been synchronized."),
)

COMMON_WANTED_BY_TARGETS: Tuple[Tuple[str, str], ...] = (
    ("multi-user.target", "Start automatically during normal multi-user boot (system)."),
    ("graphical.target", "Start automatically when graphical desktop mode boots (system)."),
    ("default.target", "Start automatically when your user session logs in (user scope)."),
)

SERVICE_TYPES: Tuple[str, ...] = (
    "simple",
    "forking",
    "oneshot",
    "exec",
    "notify",
    "idle",
)


@dataclass
class ServiceUnitSpec:
    """Configuration fields used to generate or edit a systemd .service unit file."""

    name: str
    description: str = ""
    exec_start: str = ""
    working_directory: str = ""
    user: str = ""
    restart_policy: str = "on-failure"
    scope: ScopeType = "system"
    service_type: str = "simple"
    after_targets: List[str] = field(default_factory=lambda: ["network.target"])
    wanted_by: str = ""
    # Advanced service & security hardening options
    environment: List[str] = field(default_factory=list)
    exec_start_pre: str = ""
    exec_stop: str = ""
    restart_sec: str = "5"
    standard_output: str = ""
    standard_error: str = ""
    nice: str = ""
    memory_max: str = ""
    no_new_privileges: bool = False
    private_tmp: bool = False
    protect_system: str = ""
    # Preserved unknown/extra directives and sections from existing unit files
    extra_exec_starts: List[str] = field(default_factory=list)
    extra_unit_lines: List[str] = field(default_factory=list)
    extra_service_lines: List[str] = field(default_factory=list)
    extra_install_lines: List[str] = field(default_factory=list)
    extra_sections: List[Tuple[str, List[str]]] = field(default_factory=list)

    def resolved_name(self) -> str:
        return normalize_service_name(self.name)

    def resolved_timer_name(self) -> str:
        svc = self.resolved_name()
        return f"{svc[:-8]}.timer" if svc.endswith(".service") else f"{svc}.timer"

    def resolved_wanted_by(self) -> str:
        if self.wanted_by.strip():
            return self.wanted_by.strip()
        return "default.target" if self.scope == "user" else "multi-user.target"


@dataclass
class TimerUnitSpec:
    """Configuration fields used to generate or edit a systemd .timer unit file."""

    enabled: bool = False
    description: str = ""
    on_calendar: str = ""
    on_boot_sec: str = ""
    on_unit_active_sec: str = ""
    persistent: bool = True
    accuracy_sec: str = ""
    wanted_by: str = ""
    unit_target: str = ""
    extra_unit_lines: List[str] = field(default_factory=list)
    extra_timer_lines: List[str] = field(default_factory=list)
    extra_install_lines: List[str] = field(default_factory=list)
    extra_sections: List[Tuple[str, List[str]]] = field(default_factory=list)


def timer_name_for_service(service_name: str) -> str:
    cleaned = service_name.strip()
    if cleaned.endswith(".timer"):
        return cleaned
    normalized = normalize_service_name(cleaned)
    return f"{normalized[:-8]}.timer"


def _escape_env_value(raw: str) -> str:
    return raw.replace("\\", "\\\\").replace('"', '\\"')


def _parse_environment_value(raw_val: str) -> List[str]:
    try:
        tokens = shlex.split(raw_val)
        return [tok for tok in tokens if tok]
    except ValueError:
        stripped = raw_val.strip().strip('"').strip("'")
        return [stripped] if stripped else []


def _join_continuation_lines(content: str) -> List[str]:
    logical_lines: List[str] = []
    buffer: List[str] = []

    for raw_line in content.splitlines():
        stripped = raw_line.strip()
        if not buffer and (not stripped or stripped.startswith("#") or stripped.startswith(";")):
            continue
        if buffer and (stripped.startswith("#") or stripped.startswith(";")):
            continue

        if raw_line.rstrip().endswith("\\"):
            part = raw_line.rstrip()[:-1].strip()
            if part:
                buffer.append(part)
        else:
            if stripped:
                buffer.append(stripped)
            if buffer:
                logical_lines.append(" ".join(buffer))
                buffer.clear()

    if buffer:
        logical_lines.append(" ".join(buffer))
    return logical_lines


def _parse_ini_sections(content: str) -> List[Tuple[str, List[Tuple[str, str, str]]]]:
    sections: List[Tuple[str, List[Tuple[str, str, str]]]] = []
    current_name: Optional[str] = None
    current_items: List[Tuple[str, str, str]] = []

    for line in _join_continuation_lines(content):
        if line.startswith("[") and line.endswith("]"):
            if current_name is not None:
                sections.append((current_name, current_items))
            current_name = line[1:-1].strip()
            current_items = []
            continue
        if current_name is not None and "=" in line:
            key, val = line.split("=", 1)
            current_items.append((key.strip(), val.strip(), line))

    if current_name is not None:
        sections.append((current_name, current_items))
    return sections


def render_unit_file(spec: ServiceUnitSpec) -> str:
    """Render a systemd .service INI file while preserving extra directives/sections."""
    desc = sanitize_single_line(spec.description) or spec.resolved_name()
    lines = [
        "[Unit]",
        f"Description={desc}",
    ]

    cleaned_after = [sanitize_single_line(t) for t in spec.after_targets if sanitize_single_line(t)]
    if cleaned_after:
        lines.append(f"After={' '.join(cleaned_after)}")

    lines.extend(spec.extra_unit_lines)

    svc_type = sanitize_single_line(spec.service_type) or "simple"
    lines.extend(["", "[Service]", f"Type={svc_type}"])

    exec_pre = sanitize_single_line(spec.exec_start_pre)
    if exec_pre:
        lines.append(f"ExecStartPre={exec_pre}")

    lines.append(f"ExecStart={sanitize_single_line(spec.exec_start)}")
    for extra_exec in spec.extra_exec_starts:
        cleaned_extra = sanitize_single_line(extra_exec)
        if cleaned_extra:
            lines.append(f"ExecStart={cleaned_extra}")

    exec_stop = sanitize_single_line(spec.exec_stop)
    if exec_stop:
        lines.append(f"ExecStop={exec_stop}")

    workdir = sanitize_single_line(spec.working_directory)
    if workdir:
        lines.append(f"WorkingDirectory={workdir}")

    user_val = sanitize_single_line(spec.user)
    if spec.scope == "system" and user_val:
        lines.append(f"User={user_val}")

    for env_item in spec.environment:
        cleaned_env = sanitize_single_line(env_item)
        if cleaned_env:
            lines.append(f'Environment="{_escape_env_value(cleaned_env)}"')

    restart_pol = sanitize_single_line(spec.restart_policy)
    if restart_pol:
        lines.append(f"Restart={restart_pol}")
        if restart_pol != "no":
            restart_sec = sanitize_single_line(spec.restart_sec)
            if restart_sec:
                lines.append(f"RestartSec={restart_sec}")

    stdout_val = sanitize_single_line(spec.standard_output)
    if stdout_val:
        lines.append(f"StandardOutput={stdout_val}")
    stderr_val = sanitize_single_line(spec.standard_error)
    if stderr_val:
        lines.append(f"StandardError={stderr_val}")
    nice_val = sanitize_single_line(spec.nice)
    if nice_val:
        lines.append(f"Nice={nice_val}")
    mem_val = sanitize_single_line(spec.memory_max)
    if mem_val:
        lines.append(f"MemoryMax={mem_val}")
    if spec.no_new_privileges:
        lines.append("NoNewPrivileges=true")
    if spec.private_tmp:
        lines.append("PrivateTmp=true")
    prot_val = sanitize_single_line(spec.protect_system)
    if prot_val:
        lines.append(f"ProtectSystem={prot_val}")

    lines.extend(spec.extra_service_lines)

    wanted_val = sanitize_single_line(spec.wanted_by)
    if wanted_val or spec.extra_install_lines:
        lines.extend(["", "[Install]"])
        if wanted_val:
            lines.append(f"WantedBy={wanted_val}")
        lines.extend(spec.extra_install_lines)

    for sec_name, sec_lines in spec.extra_sections:
        lines.extend(["", f"[{sanitize_single_line(sec_name)}]", *sec_lines])

    lines.append("")
    return "\n".join(lines)


def render_timer_file(service_name: str, timer_spec: TimerUnitSpec) -> str:
    """Render a clean systemd .timer INI file while preserving extra directives/sections."""
    svc_name = normalize_service_name(service_name)
    desc = sanitize_single_line(timer_spec.description) or f"Timer for {svc_name}"
    lines = [
        "[Unit]",
        f"Description={desc}",
    ]
    lines.extend(timer_spec.extra_unit_lines)
    lines.extend(["", "[Timer]"])

    on_cal = sanitize_single_line(timer_spec.on_calendar)
    if on_cal:
        lines.append(f"OnCalendar={on_cal}")
    on_boot = sanitize_single_line(timer_spec.on_boot_sec)
    if on_boot:
        lines.append(f"OnBootSec={on_boot}")
    on_active = sanitize_single_line(timer_spec.on_unit_active_sec)
    if on_active:
        lines.append(f"OnUnitActiveSec={on_active}")
    acc = sanitize_single_line(timer_spec.accuracy_sec)
    if acc:
        lines.append(f"AccuracySec={acc}")

    lines.append(f"Persistent={'true' if timer_spec.persistent else 'false'}")
    unit_target = sanitize_single_line(timer_spec.unit_target) or svc_name
    lines.append(f"Unit={unit_target}")
    lines.extend(timer_spec.extra_timer_lines)

    wanted_by = sanitize_single_line(timer_spec.wanted_by)
    if wanted_by or timer_spec.extra_install_lines:
        lines.extend(["", "[Install]"])
        if wanted_by:
            lines.append(f"WantedBy={wanted_by}")
        lines.extend(timer_spec.extra_install_lines)
    else:
        lines.extend(["", "[Install]", "WantedBy=timers.target"])

    for sec_name, sec_lines in timer_spec.extra_sections:
        lines.extend(["", f"[{sanitize_single_line(sec_name)}]", *sec_lines])

    lines.append("")
    return "\n".join(lines)


def parse_service_text(
    content: str,
    name: str,
    scope: ScopeType,
) -> ServiceUnitSpec:
    """Parse raw .service INI content losslessly into a ServiceUnitSpec."""
    if not content.strip():
        return ServiceUnitSpec(name=name, scope=scope)

    spec = ServiceUnitSpec(
        name=name,
        scope=scope,
        restart_policy="",
        restart_sec="",
        after_targets=[],
    )
    sections = _parse_ini_sections(content)

    managed_unit_keys = {"Description", "After"}
    managed_service_keys = {
        "Type",
        "ExecStart",
        "ExecStartPre",
        "ExecStop",
        "WorkingDirectory",
        "User",
        "Environment",
        "Restart",
        "RestartSec",
        "StandardOutput",
        "StandardError",
        "Nice",
        "MemoryMax",
        "NoNewPrivileges",
        "PrivateTmp",
        "ProtectSystem",
    }
    managed_install_keys = {"WantedBy"}

    exec_starts: List[str] = []
    exec_start_pre_list: List[str] = []
    exec_stop_list: List[str] = []
    wanted_by_list: List[str] = []

    for sec_name, items in sections:
        if sec_name == "Unit":
            for key, val, raw in items:
                if key == "Description":
                    spec.description = val
                elif key == "After":
                    for tok in val.replace(",", " ").split():
                        if tok.strip() and tok.strip() not in spec.after_targets:
                            spec.after_targets.append(tok.strip())
                elif key not in managed_unit_keys:
                    spec.extra_unit_lines.append(raw)

        elif sec_name == "Service":
            for key, val, raw in items:
                if key == "Type":
                    spec.service_type = val or "simple"
                elif key == "ExecStart":
                    if not val:
                        exec_starts.clear()
                    else:
                        exec_starts.append(val)
                elif key == "ExecStartPre":
                    if not val:
                        exec_start_pre_list.clear()
                    else:
                        exec_start_pre_list.append(val)
                elif key == "ExecStop":
                    if not val:
                        exec_stop_list.clear()
                    else:
                        exec_stop_list.append(val)
                elif key == "WorkingDirectory":
                    spec.working_directory = val
                elif key == "User":
                    spec.user = val
                elif key == "Environment":
                    spec.environment.extend(_parse_environment_value(val))
                elif key == "Restart":
                    spec.restart_policy = val
                elif key == "RestartSec":
                    spec.restart_sec = val
                elif key == "StandardOutput":
                    spec.standard_output = val
                elif key == "StandardError":
                    spec.standard_error = val
                elif key == "Nice":
                    spec.nice = val
                elif key == "MemoryMax":
                    spec.memory_max = val
                elif key == "NoNewPrivileges":
                    spec.no_new_privileges = val.lower() in ("true", "yes", "1")
                elif key == "PrivateTmp":
                    spec.private_tmp = val.lower() in ("true", "yes", "1")
                elif key == "ProtectSystem":
                    spec.protect_system = val
                elif key not in managed_service_keys:
                    spec.extra_service_lines.append(raw)

        elif sec_name == "Install":
            for key, val, raw in items:
                if key == "WantedBy":
                    for tok in val.split():
                        if tok not in wanted_by_list:
                            wanted_by_list.append(tok)
                elif key not in managed_install_keys:
                    spec.extra_install_lines.append(raw)

        else:
            spec.extra_sections.append((sec_name, [raw for _, _, raw in items]))

    if exec_starts:
        spec.exec_start = exec_starts[0]
        spec.extra_exec_starts = exec_starts[1:]

    if exec_start_pre_list:
        spec.exec_start_pre = exec_start_pre_list[0]
        for extra_pre in exec_start_pre_list[1:]:
            spec.extra_service_lines.append(f"ExecStartPre={extra_pre}")

    if exec_stop_list:
        spec.exec_stop = exec_stop_list[0]
        for extra_stop in exec_stop_list[1:]:
            spec.extra_service_lines.append(f"ExecStop={extra_stop}")

    spec.wanted_by = " ".join(wanted_by_list)
    return spec


def parse_timer_text(content: str) -> TimerUnitSpec:
    if not content.strip():
        return TimerUnitSpec(enabled=False)

    spec = TimerUnitSpec(enabled=True, persistent=False)
    managed_timer_keys = {
        "OnCalendar",
        "OnBootSec",
        "OnUnitActiveSec",
        "AccuracySec",
        "Persistent",
        "Unit",
    }
    wanted_by_list: List[str] = []

    for sec_name, items in _parse_ini_sections(content):
        if sec_name == "Unit":
            for key, val, raw in items:
                if key == "Description":
                    spec.description = val
                else:
                    spec.extra_unit_lines.append(raw)
        elif sec_name == "Timer":
            for key, val, raw in items:
                if key == "OnCalendar":
                    spec.on_calendar = val
                elif key == "OnBootSec":
                    spec.on_boot_sec = val
                elif key == "OnUnitActiveSec":
                    spec.on_unit_active_sec = val
                elif key == "AccuracySec":
                    spec.accuracy_sec = val
                elif key == "Persistent":
                    spec.persistent = val.strip().lower() in ("true", "yes", "1")
                elif key == "Unit":
                    spec.unit_target = val
                elif key not in managed_timer_keys:
                    spec.extra_timer_lines.append(raw)
        elif sec_name == "Install":
            for key, val, raw in items:
                if key == "WantedBy":
                    for tok in val.split():
                        if tok not in wanted_by_list:
                            wanted_by_list.append(tok)
                else:
                    spec.extra_install_lines.append(raw)
        else:
            spec.extra_sections.append((sec_name, [raw for _, _, raw in items]))

    spec.wanted_by = " ".join(wanted_by_list)
    return spec


def get_target_unit_path(
    unit_name: str,
    scope: ScopeType,
    env: SystemEnvironment,
    is_timer: bool = False,
) -> Path:
    target_name = (
        timer_name_for_service(unit_name)
        if is_timer
        else normalize_service_name(unit_name)
    )
    if scope == "user":
        return env.user_units_dir / target_name
    return env.system_custom_dir / target_name


def get_dropin_path(
    service_name: str,
    scope: ScopeType,
    env: SystemEnvironment,
) -> Path:
    """Return path to <unit>.service.d/override.conf."""
    svc_name = normalize_service_name(service_name)
    base_dir = env.user_units_dir if scope == "user" else env.system_custom_dir
    return base_dir / f"{svc_name}.d" / "override.conf"


def read_dropin_file(
    service_name: str,
    scope: ScopeType,
    env: SystemEnvironment,
) -> Tuple[Path, str]:
    """Read existing override.conf or return a clean starter template."""
    dropin_path = get_dropin_path(service_name, scope, env)
    if dropin_path.is_file():
        try:
            return dropin_path, dropin_path.read_text(encoding="utf-8", errors="replace")
        except OSError:
            pass
    starter = "[Service]\n# Add override directives here, e.g.:\n# Environment=\"KEY=VALUE\"\n"
    return dropin_path, starter


def _atomic_write_text(target_path: Path, content: str) -> None:
    """Write text atomically to target_path with 0644 permissions."""
    target_path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path: Optional[str] = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w", encoding="utf-8", dir=str(target_path.parent), delete=False
        ) as tf:
            tmp_path = tf.name
            tf.write(content)
        os.chmod(tmp_path, 0o644)
        os.replace(tmp_path, target_path)
    except Exception:
        if tmp_path and os.path.exists(tmp_path):
            try:
                os.unlink(tmp_path)
            except OSError:
                pass
        raise


def save_dropin_file(
    service_name: str,
    content: str,
    scope: ScopeType,
    client: SystemdClient,
) -> CommandResult:
    """Write <unit>.service.d/override.conf and run daemon-reload."""
    env = client.env
    dropin_path = get_dropin_path(service_name, scope, env)

    if scope == "user":
        try:
            _atomic_write_text(dropin_path, content)
        except OSError as exc:
            return CommandResult(success=False, stdout="", stderr=str(exc), returncode=-1)
        return client.daemon_reload(scope=scope)

    systemctl = env.systemctl_path or "systemctl"
    try:
        proc = run_privileged_batch(
            writes=[{"path": str(dropin_path), "content": content}],
            post_commands=[[systemctl, "daemon-reload"]],
            pkexec_path=env.pkexec_path,
        )
    except (PrivilegeError, OSError, subprocess.TimeoutExpired) as exc:
        return CommandResult(success=False, stdout="", stderr=str(exc), returncode=-1)

    return CommandResult(
        success=(proc.returncode == 0),
        stdout=proc.stdout or f"Saved {dropin_path}",
        stderr=proc.stderr,
        returncode=proc.returncode,
        cancelled=is_pkexec_cancelled(proc.returncode),
    )


def find_unit_file_path(
    unit_name: str,
    scope: ScopeType,
    env: SystemEnvironment,
) -> Optional[Path]:
    if scope == "user":
        candidates = [env.user_units_dir / unit_name]
    else:
        candidates = [
            env.system_custom_dir / unit_name,
            *(d / unit_name for d in env.system_package_dirs),
        ]

    for path in candidates:
        if path.is_file():
            return path
    return None


def is_custom_unit_path(
    path: Optional[Path],
    scope: ScopeType,
    env: SystemEnvironment,
) -> bool:
    if path is None:
        return False
    try:
        if path.is_symlink() and os.readlink(path) == "/dev/null":
            return False
        if not path.is_file():
            return False
        expected_dir = (
            env.user_units_dir.resolve()
            if scope == "user"
            else env.system_custom_dir.resolve()
        )
        return path.parent.resolve() == expected_dir
    except OSError:
        return False


def verify_unit_texts(
    service_name: str,
    service_content: str,
    timer_content: Optional[str],
    scope: ScopeType,
    env: SystemEnvironment,
) -> Tuple[bool, str]:
    if not env.systemd_analyze_path:
        return True, ""

    svc_name = normalize_service_name(service_name)
    with tempfile.TemporaryDirectory() as tmpdir:
        tmp = Path(tmpdir)
        svc_file = tmp / svc_name
        svc_file.write_text(service_content, encoding="utf-8")
        targets = [str(svc_file)]

        if timer_content and timer_content.strip():
            tmr_file = tmp / timer_name_for_service(svc_name)
            tmr_file.write_text(timer_content, encoding="utf-8")
            targets.append(str(tmr_file))

        cmd = [env.systemd_analyze_path, "verify"]
        if scope == "user":
            cmd.append("--user")
        cmd.append("--")
        cmd.extend(targets)

        try:
            proc = subprocess.run(
                cmd,
                capture_output=True,
                text=True,
                timeout=15,
                check=False,
            )
            combined = "\n".join(
                part for part in (proc.stdout.strip(), proc.stderr.strip()) if part
            )
            return (proc.returncode == 0), combined
        except (OSError, subprocess.TimeoutExpired) as exc:
            return True, str(exc)


def read_unit_and_timer_files(
    service_name: str,
    scope: ScopeType,
    env: SystemEnvironment,
    raise_on_error: bool = False,
) -> Tuple[Optional[Path], str, Optional[Path], str]:
    svc_name = normalize_service_name(service_name)
    tmr_name = timer_name_for_service(svc_name)

    svc_path = find_unit_file_path(svc_name, scope, env)
    tmr_path = find_unit_file_path(tmr_name, scope, env)

    svc_text = ""
    if svc_path is not None:
        try:
            svc_text = svc_path.read_text(encoding="utf-8", errors="replace")
        except OSError as exc:
            if raise_on_error:
                raise
            svc_text = f"# Unable to read {svc_path}: {exc}"

    tmr_text = ""
    if tmr_path is not None:
        try:
            tmr_text = tmr_path.read_text(encoding="utf-8", errors="replace")
        except OSError as exc:
            if raise_on_error:
                raise
            tmr_text = f"# Unable to read {tmr_path}: {exc}"

    return svc_path, svc_text, tmr_path, tmr_text


def save_raw_unit_text(
    service_name: str,
    service_content: str,
    timer_content: Optional[str],
    scope: ScopeType,
    client: SystemdClient,
    remove_disabled_timer: bool = False,
    enable_and_start_target: Optional[str] = None,
) -> CommandResult:
    valid_name, name_err = validate_service_name(service_name)
    if not valid_name:
        return CommandResult(success=False, stdout="", stderr=name_err, returncode=-1)

    env = client.env
    svc_target = get_target_unit_path(service_name, scope, env, is_timer=False)

    writes = [{"path": str(svc_target), "content": service_content}]
    if timer_content is not None and timer_content.strip():
        tmr_target = get_target_unit_path(service_name, scope, env, is_timer=True)
        writes.append({"path": str(tmr_target), "content": timer_content})

    removes: List[str] = []
    pre_commands: List[List[str]] = []

    if remove_disabled_timer and (timer_content is None or not timer_content.strip()):
        tmr_name = timer_name_for_service(service_name)
        tmr_target = get_target_unit_path(service_name, scope, env, is_timer=True)
        if tmr_target.is_file():
            systemctl = env.systemctl_path or "systemctl"
            base = [systemctl, "--user"] if scope == "user" else [systemctl]
            pre_commands.append([*base, "stop", "--", tmr_name])
            pre_commands.append([*base, "disable", "--", tmr_name])
            removes.append(str(tmr_target))

    systemctl = env.systemctl_path or "systemctl"
    base = [systemctl, "--user"] if scope == "user" else [systemctl]
    post_commands: List[List[str]] = [[*base, "daemon-reload"]]
    if enable_and_start_target:
        post_commands.append([*base, "enable", "--", enable_and_start_target])
        post_commands.append([*base, "start", "--", enable_and_start_target])

    if scope == "user":
        try:
            for item in writes:
                _atomic_write_text(Path(item["path"]), item["content"])
            for cmd in pre_commands:
                subprocess.run(
                    cmd, capture_output=True, text=True, timeout=30, check=False
                )
            for rm_path in removes:
                p = Path(rm_path)
                if p.exists() or p.is_symlink():
                    p.unlink()
        except (OSError, subprocess.TimeoutExpired) as exc:
            return CommandResult(
                success=False, stdout="", stderr=str(exc), returncode=-1
            )
        reload_res = client.daemon_reload(scope=scope)
        if not reload_res.success:
            return reload_res
        if enable_and_start_target:
            en_res = client.control_service(enable_and_start_target, "enable", scope=scope)
            if not en_res.success:
                return en_res
            st_res = client.control_service(enable_and_start_target, "start", scope=scope)
            if not st_res.success:
                return st_res
        return CommandResult(
            success=True, stdout=f"Saved {svc_target}", stderr="", returncode=0
        )

    try:
        proc = run_privileged_batch(
            writes=writes,
            removes=removes,
            pre_commands=pre_commands,
            post_commands=post_commands,
            pkexec_path=env.pkexec_path,
        )
    except (PrivilegeError, OSError, subprocess.TimeoutExpired) as exc:
        return CommandResult(
            success=False, stdout="", stderr=str(exc), returncode=-1
        )

    return CommandResult(
        success=(proc.returncode == 0),
        stdout=proc.stdout or f"Saved {svc_target}",
        stderr=proc.stderr,
        returncode=proc.returncode,
        cancelled=is_pkexec_cancelled(proc.returncode),
    )


def install_unit_file_from_disk(
    source_path: Path,
    scope: ScopeType,
    client: SystemdClient,
) -> Tuple[CommandResult, str]:
    unit_name = normalize_service_name(source_path.name)
    valid_name, name_err = validate_service_name(unit_name)
    if not valid_name:
        return (
            CommandResult(success=False, stdout="", stderr=name_err, returncode=-1),
            unit_name,
        )

    try:
        svc_content = source_path.read_text(encoding="utf-8", errors="replace")
    except OSError as exc:
        return (
            CommandResult(success=False, stdout="", stderr=str(exc), returncode=-1),
            unit_name,
        )

    tmr_candidate = source_path.with_name(timer_name_for_service(unit_name))
    tmr_content: Optional[str] = None
    if tmr_candidate.is_file():
        try:
            tmr_content = tmr_candidate.read_text(encoding="utf-8", errors="replace")
        except OSError:
            tmr_content = None

    res = save_raw_unit_text(
        service_name=unit_name,
        service_content=svc_content,
        timer_content=tmr_content,
        scope=scope,
        client=client,
    )
    return res, unit_name


def delete_custom_units(
    service_name: str,
    scope: ScopeType,
    client: SystemdClient,
) -> CommandResult:
    env = client.env
    svc_name = normalize_service_name(service_name)
    tmr_name = timer_name_for_service(svc_name)

    svc_path = find_unit_file_path(svc_name, scope, env)
    tmr_path = find_unit_file_path(tmr_name, scope, env)

    if not is_custom_unit_path(svc_path, scope, env):
        return CommandResult(
            success=False,
            stdout="",
            stderr="Only custom services in /etc/systemd/system or ~/.config/systemd/user can be deleted.",
            returncode=1,
        )

    systemctl = env.systemctl_path or "systemctl"
    base = [systemctl, "--user"] if scope == "user" else [systemctl]
    tmr_is_custom = is_custom_unit_path(tmr_path, scope, env)
    pre_commands: List[List[str]] = []
    if tmr_is_custom:
        pre_commands.append([*base, "stop", "--", tmr_name])
        pre_commands.append([*base, "disable", "--", tmr_name])
    pre_commands.append([*base, "stop", "--", svc_name])
    pre_commands.append([*base, "disable", "--", svc_name])

    removes = [str(svc_path)]
    if tmr_is_custom and tmr_path is not None:
        removes.append(str(tmr_path))

    if scope == "user":
        try:
            for cmd in pre_commands:
                subprocess.run(
                    cmd, capture_output=True, text=True, timeout=30, check=False
                )
            for rm_path in removes:
                p = Path(rm_path)
                if p.exists() or p.is_symlink():
                    p.unlink()
        except (OSError, subprocess.TimeoutExpired) as exc:
            return CommandResult(
                success=False, stdout="", stderr=str(exc), returncode=-1
            )
        return client.daemon_reload(scope=scope)

    try:
        proc = run_privileged_batch(
            removes=removes,
            pre_commands=pre_commands,
            post_commands=[[systemctl, "daemon-reload"]],
            pkexec_path=env.pkexec_path,
        )
    except (PrivilegeError, OSError, subprocess.TimeoutExpired) as exc:
        return CommandResult(
            success=False, stdout="", stderr=str(exc), returncode=-1
        )

    return CommandResult(
        success=(proc.returncode == 0),
        stdout=proc.stdout,
        stderr=proc.stderr,
        returncode=proc.returncode,
        cancelled=is_pkexec_cancelled(proc.returncode),
    )


def export_custom_backup_zip(
    zip_path: Path,
    env: SystemEnvironment,
    registry_path: Path,
    skipped_out: Optional[List[str]] = None,
) -> int:
    """Export all custom .service/.timer files and managed_services.json into a .zip."""
    count = 0
    with zipfile.ZipFile(zip_path, "w", zipfile.ZIP_DEFLATED) as zf:
        if registry_path.is_file():
            zf.write(registry_path, arcname="managed_services.json")

        for scope_name, folder in (
            ("system", env.system_custom_dir),
            ("user", env.user_units_dir),
        ):
            if not folder.is_dir():
                continue
            for item in folder.iterdir():
                if not item.is_symlink() and item.is_file() and item.suffix in (".service", ".timer"):
                    try:
                        zf.write(item, arcname=f"{scope_name}/{item.name}")
                        count += 1
                    except OSError:
                        if skipped_out is not None:
                            skipped_out.append(str(item))
                elif not item.is_symlink() and item.is_dir() and item.name.endswith(".service.d"):
                    for conf in item.iterdir():
                        if not conf.is_symlink() and conf.is_file() and conf.suffix == ".conf":
                            try:
                                zf.write(
                                    conf,
                                    arcname=f"{scope_name}/{item.name}/{conf.name}",
                                )
                                count += 1
                            except OSError:
                                if skipped_out is not None:
                                    skipped_out.append(str(conf))
    return count


def import_custom_backup_zip(
    zip_path: Path,
    scope: ScopeType,
    client: SystemdClient,
) -> Tuple[CommandResult, List[str]]:
    """Restore .service/.timer files from a backup .zip for the target scope."""
    env = client.env
    writes: List[dict] = []
    imported_services: List[str] = []

    base_dir = env.user_units_dir if scope == "user" else env.system_custom_dir
    try:
        with zipfile.ZipFile(zip_path, "r") as zf:
            for member in zf.namelist():
                if member.endswith("/"):
                    continue
                member_path = Path(member)
                parts = member_path.parts
                if not parts or member_path.is_absolute() or ".." in parts or parts[0] in ("/", "\\"):
                    continue

                # Support scoped drop-in overrides: "<scope>/<unit>.service.d/<file>.conf"
                if (
                    len(parts) == 3
                    and parts[0] in ("system", "user")
                    and parts[1].endswith(".service.d")
                    and len(parts[1]) > len(".service.d")
                    and parts[2].endswith(".conf")
                    and not parts[2].startswith("-")
                ):
                    if parts[0] != scope:
                        continue
                    svc_name = normalize_service_name(parts[1][:-2])
                    if not validate_service_name(svc_name)[0]:
                        continue
                    content = zf.read(member).decode("utf-8", errors="replace")
                    target = base_dir / parts[1] / parts[2]
                    writes.append({"path": str(target), "content": content})
                    if svc_name not in imported_services:
                        imported_services.append(svc_name)
                    continue

                if not member.endswith((".service", ".timer")):
                    continue
                # Support scoped ("system/foo.service") or flat ("foo.service") archives
                if parts[0] in ("system", "user"):
                    if parts[0] != scope or len(parts) != 2:
                        continue
                    filename = parts[1]
                elif len(parts) == 1:
                    filename = parts[0]
                else:
                    continue

                if not filename or filename.startswith("-"):
                    continue
                base_unit = filename[:-6] + ".service" if filename.endswith(".timer") else filename
                if not validate_service_name(base_unit)[0]:
                    continue

                content = zf.read(member).decode("utf-8", errors="replace")
                is_tmr = filename.endswith(".timer")
                target = get_target_unit_path(filename, scope, env, is_timer=is_tmr)
                writes.append({"path": str(target), "content": content})
                if not is_tmr:
                    svc_name = normalize_service_name(filename)
                    if svc_name not in imported_services:
                        imported_services.append(svc_name)
    except (zipfile.BadZipFile, OSError) as exc:
        return (
            CommandResult(
                success=False,
                stdout="",
                stderr=f"Invalid or unreadable backup archive: {exc}",
                returncode=1,
            ),
            [],
        )

    if not writes:
        return (
            CommandResult(
                success=False,
                stdout="",
                stderr=f"No {scope} .service/.timer files found in backup.",
                returncode=1,
            ),
            [],
        )

    if scope == "user":
        try:
            for item in writes:
                _atomic_write_text(Path(item["path"]), item["content"])
        except OSError as exc:
            return (
                CommandResult(success=False, stdout="", stderr=str(exc), returncode=-1),
                [],
            )
        reload_res = client.daemon_reload(scope=scope)
        return reload_res, imported_services

    systemctl = env.systemctl_path or "systemctl"
    try:
        proc = run_privileged_batch(
            writes=writes,
            post_commands=[[systemctl, "daemon-reload"]],
            pkexec_path=env.pkexec_path,
        )
    except (PrivilegeError, OSError, subprocess.TimeoutExpired) as exc:
        return (
            CommandResult(success=False, stdout="", stderr=str(exc), returncode=-1),
            [],
        )

    res = CommandResult(
        success=(proc.returncode == 0),
        stdout=proc.stdout,
        stderr=proc.stderr,
        returncode=proc.returncode,
        cancelled=is_pkexec_cancelled(proc.returncode),
    )
    return res, imported_services

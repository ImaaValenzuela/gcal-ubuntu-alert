from __future__ import annotations

import subprocess
import sys
from pathlib import Path

SERVICE_NAME = "gcal-ubuntu-notifier.service"


def get_systemd_user_unit_path() -> Path:
    unit_dir = Path.home() / ".config" / "systemd" / "user"
    unit_dir.mkdir(parents=True, exist_ok=True)
    return unit_dir / SERVICE_NAME


def resolve_executable_command() -> str:
    cli_candidate = Path(sys.executable).parent / "gcal-notify"
    if cli_candidate.exists():
        return f'"{cli_candidate}" run'
    return f'"{sys.executable}" -m gcal_notifier.cli run'


def render_unit_file() -> str:
    exec_start = resolve_executable_command()
    return (
        "[Unit]\n"
        "Description=Google Calendar Desktop Notifier for Ubuntu\n"
        "PartOf=graphical-session.target\n"
        "After=graphical-session.target network-online.target\n"
        "Wants=network-online.target\n\n"
        "[Service]\n"
        "Type=simple\n"
        f"ExecStart={exec_start}\n"
        "Restart=always\n"
        "RestartSec=10\n"
        "Environment=PYTHONUNBUFFERED=1\n\n"
        "[Install]\n"
        "WantedBy=graphical-session.target\n"
    )


def install_systemd_service() -> Path:
    unit_path = get_systemd_user_unit_path()
    unit_path.write_text(render_unit_file(), encoding="utf-8")

    subprocess.run(["systemctl", "--user", "daemon-reload"], check=True)
    # Remove any legacy symlink (e.g. default.target.wants) before enabling under graphical-session.target
    subprocess.run(["systemctl", "--user", "disable", SERVICE_NAME], check=False)
    subprocess.run(
        ["systemctl", "--user", "enable", "--now", SERVICE_NAME], check=True
    )
    subprocess.run(
        ["systemctl", "--user", "restart", SERVICE_NAME], check=True
    )
    return unit_path


def uninstall_systemd_service() -> None:
    subprocess.run(
        ["systemctl", "--user", "disable", "--now", SERVICE_NAME],
        check=False,
    )
    unit_path = get_systemd_user_unit_path()
    if unit_path.exists():
        unit_path.unlink()
    subprocess.run(["systemctl", "--user", "daemon-reload"], check=False)


def get_systemd_status() -> tuple[bool, str]:
    proc = subprocess.run(
        ["systemctl", "--user", "status", "--no-pager", SERVICE_NAME],
        capture_output=True,
        text=True,
        check=False,
    )
    active = proc.returncode == 0
    output = (proc.stdout or proc.stderr).strip()
    return active, output

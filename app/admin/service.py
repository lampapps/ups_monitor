"""Reading and controlling the systemd units of UPS Monitor: the monitor daemon and the web dashboard."""

import os
import shutil
import subprocess
import sys
from pathlib import Path

from .. import perms

PROPERTIES = ("ActiveState", "SubState", "UnitFileState", "ActiveEnterTimestamp", "Result")
ACTIONS = ("start", "stop", "restart")
CODE_DIR = Path(__file__).resolve().parents[2]
UNITS = [("Monitor", "ups-monitor.service"), ("Web dashboard", "ups-web.service")]


def _run(args: list) -> subprocess.CompletedProcess:
    return subprocess.run(args, capture_output=True, text=True, timeout=15, check=False)


def available() -> bool:
    """True on a host running systemd."""
    return bool(shutil.which("systemctl")) and os.path.isdir("/run/systemd/system")


def _show(unit: str, *properties: str) -> dict:
    args = ["systemctl", "show", unit, "--no-pager"]
    for prop in properties:
        args += ["-p", prop]
    try:
        result = _run(args)
    except (OSError, subprocess.SubprocessError):
        return {}
    pairs = (line.partition("=") for line in result.stdout.splitlines())
    return {key: value for key, _, value in pairs if key}


def unit_names() -> list:
    """[(label, unit)] for the two services."""
    return list(UNITS)


def units_installed() -> bool:
    """True when both unit files are installed for this directory."""
    return bool(perms.installed_user())


def active_units() -> list:
    """The units that are running or starting, so a restore or reset can refuse while the database is in use."""
    if not available():
        return []
    return [unit for _, unit in UNITS if _show(unit, "ActiveState").get("ActiveState") in ("active", "activating", "reloading")]


def unit_status(unit: str) -> dict:
    """{'active', 'enabled', 'since'} as text for one unit; '-' when unknown."""
    props = _show(unit, *PROPERTIES)
    if not props:
        return {"active": "unknown", "enabled": "-", "since": "-"}
    active = props.get("ActiveState", "unknown")
    if props.get("SubState") and props["SubState"] != active:
        active = f"{active} ({props['SubState']})"
    if props.get("Result") not in (None, "", "success"):
        active += f", last result {props['Result']}"
    return {"active": active, "enabled": props.get("UnitFileState") or "-",
            "since": props.get("ActiveEnterTimestamp") or "-"}


NEEDS_ROOT = "This needs root: run the console with sudo (`sudo ups-monitor`)."


class NotRoot(ValueError):
    """A service-control action was attempted by a user who is not root."""


def is_root() -> bool:
    return os.geteuid() == 0


def require_root() -> None:
    if not is_root():
        raise NotRoot(NEEDS_ROOT)


def control_command(action: str, units: list) -> list:
    """The command that changes the state of `units`; the console runs as root, so it is a plain systemctl call."""
    if action not in ACTIONS:
        raise ValueError(f"unknown action '{action}'")
    require_root()
    return ["systemctl", action, *units]


def install_command(user: str = "") -> list:
    """The command that (re)installs the units from this install's deploy/install.sh."""
    require_root()
    command = [str(CODE_DIR / "deploy" / "install.sh")]
    return command + ["--user", user] if user else command


def app_command(*args: str, as_service: bool = True) -> list:
    """`python -m app ARGS`, run as the service account when the console is root, so the command sees exactly what the
    services see (the readable config, the SSH key, the writable database)."""
    command = [sys.executable, "-m", "app", *args]
    if as_service and is_root():
        return ["runuser", "-u", perms.service_user(), "--", *command]
    return command


def stop_command() -> list:
    """Stops both services, so nothing runs from the tree while it is replaced."""
    require_root()
    return ["systemctl", "stop", *(unit for _, unit in UNITS)]


def start_command() -> list:
    require_root()
    return ["systemctl", "start", *(unit for _, unit in UNITS)]

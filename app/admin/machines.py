"""Logic of the Machines tab (no Textual imports, so it is easy to test)."""

import shlex
import socket
import sqlite3
import time
from typing import Optional

from .. import config, settings
from ..web import queries
from .util import ago, run_db

STEP_LABELS = {True: "ok", False: "FAILED", None: "-"}


def monitor_ip() -> str:
    """The address of this host on the LAN, as the shutdown targets see it (no packet is sent)."""
    probe = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        probe.connect(("192.0.2.1", 9))
        return probe.getsockname()[0]
    except OSError:
        return ""
    finally:
        probe.close()


def public_key() -> Optional[str]:
    """The line of keys/ups_shutdown.pub, or None when the key has not been generated."""
    try:
        text = (settings.SSH_KEY_PATH.with_name(settings.SSH_KEY_PATH.name + ".pub")).read_text(encoding="utf-8")
    except OSError:
        return None
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    return lines[0] if lines else None


def setup_target_command(user: str = "") -> Optional[str]:
    """The command to run as root on a target machine (from a checkout of this repository), or None without a key."""
    key = public_key()
    if key is None:
        return None
    ip = monitor_ip() or "<ip of this host>"
    command = f"sudo ./deploy/setup-target.sh --pubkey {shlex.quote(key)} --from {ip}"
    return command + (f" --user {shlex.quote(user)}" if user else "")


def _row_cells(target: dict, now: float) -> tuple:
    steps = target["steps"]
    cells = [STEP_LABELS[steps[name]["ok"]] if steps[name] else "-" for name in ("ping", "ssh", "sudo", "dry")]
    checked = ago(target["checked_ts"], now) if target["checked_ts"] else "never"
    return (str(target["position"]), target["name"], target["overall"].upper(), *cells,
            checked + (" (stale)" if target["stale"] else ""))


def readiness_rows(cfg: config.Config, now: Optional[float] = None) -> list:
    """[(key, cells)] for every machine in shutdown order, from the stored results; nothing is checked."""
    now = time.time() if now is None else now
    if not settings.DB_PATH.exists():
        names = [m.name for m in cfg.shutdown.machines] + (["this host"] if cfg.shutdown.shutdown_self else [])
        return [(name, (str(i), name, "UNVERIFIED", "-", "-", "-", "-", "never")) for i, name in enumerate(names, start=1)]
    view = run_db(queries.readiness_view, cfg.shutdown, int(now), True)
    return [(t["name"], _row_cells(t, now)) for t in view["targets"]]


def failure_details(cfg: config.Config) -> dict:
    """{machine: [failed step details]} from the stored results, for the detail line under the table."""
    if not settings.DB_PATH.exists():
        return {}
    view = run_db(queries.readiness_view, cfg.shutdown, int(time.time()), True)
    return {t["name"]: [f"{name}: {step['detail']}" for name, step in t["steps"].items()
                        if step and step["ok"] is False] for t in view["targets"]}


def shutdown_in_progress() -> bool:
    """True while a shutdown run is recorded as running; a readiness check must not compete with it."""
    if not settings.DB_PATH.exists():
        return False

    def running(conn: sqlite3.Connection) -> bool:
        return conn.execute("SELECT 1 FROM shutdown_runs WHERE state = 'running' LIMIT 1").fetchone() is not None

    return run_db(running)

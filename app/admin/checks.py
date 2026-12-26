"""State and validation of the files an administrator edits: config.yaml and .env."""

import os
import pwd
import stat
from pathlib import Path
from typing import Optional

from .. import config, perms, settings

EXAMPLE_NAME = "config.example.yaml"


def managed_files() -> list:
    """The editable files in display order; paths are read at call time."""
    return [
        {"key": "config", "label": "config.yaml", "path": settings.CONFIG_PATH,
         "note": "UPS, shutdown machines, mail, Kuma, retention; restart the services after changing"},
        {"key": "env", "label": ".env", "path": settings.ENV_PATH,
         "note": "secrets (SMTP password, Kuma push URL); restart the services after changing"},
    ]


def _current_env() -> dict:
    """The environment the services would see: what is set, plus the current content of .env (it may just have been edited)."""
    from dotenv import dotenv_values  # pylint: disable=import-outside-toplevel

    return {**dotenv_values(settings.ENV_PATH), **os.environ}


def mode_text(path: Path) -> str:
    try:
        return format(stat.S_IMODE(path.stat().st_mode), "04o")
    except OSError:
        return "-"


def check_file(entry: dict) -> dict:
    """{'state': 'ok'|'warn'|'error'|'missing', 'message': str} for one managed file."""
    path = entry["path"]
    if not path.exists():
        return {"state": "missing", "message": f"{path} does not exist"}
    try:
        if entry["key"] == "config":
            cfg = config.load_config(path, env=_current_env())
            message = f"valid ({len(cfg.shutdown.machines)} shutdown machines, dry_run={cfg.shutdown.dry_run})"
        else:
            message = "present"
    except config.ConfigError as exc:
        return {"state": "error", "message": str(exc)}
    except OSError as exc:
        return {"state": "error", "message": f"cannot read {path}: {exc}"}
    if entry["key"] == "env":
        info = path.stat()
        if info.st_mode & 0o007:
            return {"state": "warn", "message": f"{message}; readable by all users (chmod 640 or 600)"}
        if info.st_mode & 0o020:
            return {"state": "warn", "message": f"{message}; writable by the group (chmod 640)"}
        # root:<service group> 0640 is the layout the installer sets, so only other groups are a concern
        if info.st_mode & 0o040 and info.st_gid != _service_gid():
            return {"state": "warn", "message": f"{message}; readable by the group (chmod 600 is safer)"}
    return {"state": "ok", "message": message}


def _service_gid() -> Optional[int]:
    try:
        return pwd.getpwnam(perms.service_user()).pw_gid
    except KeyError:
        return None


def starter_text(entry: dict) -> Optional[str]:
    """Text a missing file should start with (config.yaml starts as a copy of the example)."""
    if entry["key"] != "config":
        return None
    example = settings.CONFIG_PATH.parent / EXAMPLE_NAME
    return example.read_text(encoding="utf-8") if example.exists() else None


def snapshot(path: Path) -> Optional[bytes]:
    """The file's bytes before an edit, or None if it did not exist."""
    try:
        return path.read_bytes()
    except FileNotFoundError:
        return None


def revert(path: Path, before: Optional[bytes]) -> None:
    """Put the file back as it was (in place, so its owner and mode stay)."""
    if before is None:
        path.unlink(missing_ok=True)
    else:
        path.write_bytes(before)

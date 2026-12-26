"""File ownership for the privilege split: the code and the config are root's, the services run as a dedicated
account that can read the config and write only data/ and keys/ (the SSH key and known_hosts). The admin console, the
CLI and the install scripts run as root and can leave root-owned files behind (SQLite WAL files, backups, a new
config), so every one of them calls fix_permissions() when it is done."""

import logging
import os
import pwd
from pathlib import Path

from . import settings

logger = logging.getLogger(__name__)

UNIT_DIR = Path(os.environ.get("UPS_UNIT_DIR") or "/etc/systemd/system")
UNIT_NAMES = ("ups-monitor", "ups-web")
CONFIG_FILE_MODE = 0o640
DATA_DIR_MODE = 0o750
DATA_FILE_MODE = 0o640
KEYS_DIR_MODE = 0o700
KEY_FILE_MODE = 0o600
PUBLIC_KEY_MODE = 0o644


def installed_user() -> str:
    """The User= of an installed unit whose WorkingDirectory is this install, or an empty string."""
    for name in UNIT_NAMES:
        try:
            lines = (UNIT_DIR / f"{name}.service").read_text(encoding="utf-8").splitlines()
        except OSError:
            continue
        fields = {line.partition("=")[0]: line.partition("=")[2].strip() for line in lines if "=" in line}
        if fields.get("WorkingDirectory") == str(settings.BASE_DIR) and fields.get("User"):
            return fields["User"]
    return ""


def service_user() -> str:
    """The account the services run as: the installed unit's User=, else the default."""
    return installed_user() or settings.SERVICE_USER


def _chown(path: Path, uid: int, gid: int, mode: int) -> None:
    if path.is_symlink():
        return
    os.chown(path, uid, gid)
    os.chmod(path, mode)


def fix_permissions(user: str | None = None) -> list[str]:
    """Give the config files to root (readable by the service account), and data/ and keys/ to the service account.

    Returns the problems found (empty when all is well). Does nothing unless running as root, so tests and
    development runs as a normal user are unaffected.
    """
    if os.geteuid() != 0:
        return []
    name = user or service_user()
    try:
        account = pwd.getpwnam(name)
    except KeyError:
        logger.warning("service account %s does not exist; file ownership left as it is", name)
        return [f"account {name} does not exist"]
    uid, gid = account.pw_uid, account.pw_gid
    problems: list[str] = []

    def apply(path: Path, owner: int, group: int, mode: int) -> None:
        try:
            _chown(path, owner, group, mode)
        except OSError as exc:
            problems.append(f"{path}: {exc}")

    for path in (settings.CONFIG_PATH, settings.ENV_PATH):
        if path.is_file():
            apply(path, 0, gid, CONFIG_FILE_MODE)

    if settings.DATA_DIR.is_dir():
        apply(settings.DATA_DIR, uid, gid, DATA_DIR_MODE)
        for root, dirs, files in os.walk(settings.DATA_DIR):
            for entry in dirs:
                apply(Path(root) / entry, uid, gid, DATA_DIR_MODE)
            for entry in files:
                path = Path(root) / entry
                in_backups = settings.DATA_DIR / "backups" in path.parents  # bundles hold the .env and the SSH key
                apply(path, uid, gid, 0o600 if in_backups else DATA_FILE_MODE)

    if settings.KEYS_DIR.is_dir():
        apply(settings.KEYS_DIR, uid, gid, KEYS_DIR_MODE)
        for entry in settings.KEYS_DIR.iterdir():
            mode = PUBLIC_KEY_MODE if entry.suffix == ".pub" else KEY_FILE_MODE
            apply(entry, uid, gid, mode)

    for problem in problems:
        logger.warning("fix_permissions: %s", problem)
    return problems

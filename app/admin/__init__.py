"""Interactive administration console (`python -m app admin`). Textual is imported only when it runs."""

import os
import sys
from typing import Optional

from .. import perms, settings

# Every command-line subcommand must be doable in the console: "subcommand" -> the action id a tab registers in its
# ACTIONS. tests/test_admin_parity.py fails when a subcommand is added without an entry here.
COVERAGE = {
    "initdb": "initdb",
    "config": "files.validate",
    "poll": "poll",
    "check": "check",
    "drill": "drill",
    "testmail": "testmail",
    "testkuma": "testkuma",
    "retention": "retention",
    "backup": "backup",
    "restore": "restore",
    "check-db": "check-db",
    "vacuum": "vacuum",
    "reset": "reset",
    "update": "service.update",
    "releases": "diagnostics.releases",
}
# Subcommands that are not administration tasks: the console itself and the two long-running services (the Service
# tab starts and stops those).
NOT_COVERED = {"admin", "monitor", "web"}


def check_user() -> Optional[str]:
    """A message when this user cannot run the console on a production install, else None. The console runs as root
    (`sudo ups-monitor`); a development copy owned by the current user needs no privileges."""
    if os.geteuid() == 0:
        return None
    if settings.DB_PATH.exists() and not os.access(settings.DB_PATH, os.W_OK):
        return f"{settings.DB_PATH} is not writable by this user. Run the console with sudo: sudo ups-monitor"
    return None


def run() -> int:
    try:
        import textual  # noqa: F401  pylint: disable=import-outside-toplevel,unused-import
    except ImportError:
        print("The console needs the 'textual' package: .venv/bin/pip install -r requirements.txt", file=sys.stderr)
        return 1
    problem = check_user()
    if problem:
        print(problem, file=sys.stderr)
        return 1
    from . import logs  # pylint: disable=import-outside-toplevel
    from .app import AdminApp  # pylint: disable=import-outside-toplevel

    capture = logs.install()
    try:
        AdminApp(capture).run()
    finally:
        perms.fix_permissions()
    return 0

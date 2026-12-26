"""Command line: python -m app <command>. Run without a command (or as `ups-monitor`) for the admin console."""

import argparse
import logging
import os
import socket
import sqlite3
import sys
import subprocess
import time
from pathlib import Path

from . import config, db, kuma, maintenance, nut, perms, readiness, settings, shutdown, update
from .events import Event
from .notify import build_message, send_message


# Commands that need no valid config.yaml: they may be what fixes it.
COMMANDS = ["initdb", "config", "poll", "check", "drill", "testmail", "testkuma", "retention", "monitor", "web",
            "admin", "backup", "restore", "check-db", "vacuum", "reset", "update", "releases"]


def _services_running() -> list[str]:
    from .admin import service  # pylint: disable=import-outside-toplevel  # plain module, no Textual

    return service.active_units()


def _cmd_backup(args: argparse.Namespace) -> int:
    path = maintenance.create_backup(Path(args.file) if args.file else None, database_only=args.db_only)
    print(f"backup written: {path} ({maintenance.format_bytes(path.stat().st_size)})")
    return 0


def _cmd_restore(args: argparse.Namespace) -> int:
    if not args.file:
        print("usage: python -m app restore FILE [--no-files] [--yes]", file=sys.stderr)
        return 2
    running = _services_running()
    if running:
        print(f"stop the services first (they are running: {', '.join(running)}); a restore replaces the database "
              "under them", file=sys.stderr)
        return 1
    source = Path(args.file)
    if not args.yes:
        print(f"restore replaces the database{'' if args.no_files else ', config.yaml, .env and the SSH keys'} "
              f"with the contents of {source}; a safety backup of the current state is taken first. "
              "Re-run with --yes to confirm", file=sys.stderr)
        return 2
    result = maintenance.restore(source, restore_files=not args.no_files)
    print(f"restored {', '.join(result['restored'])} (schema {result['version']})")
    if result["safety"]:
        print(f"previous state saved as {result['safety']}")
    return 0


def _cmd_check_db(_args: argparse.Namespace) -> int:
    if not settings.DB_PATH.exists():
        print(f"{settings.DB_PATH} does not exist yet; run initdb", file=sys.stderr)
        return 1
    conn = db.connect_readonly()
    try:
        version = conn.execute("PRAGMA user_version").fetchone()[0]
        problems = maintenance.integrity_problems(conn)
        counts = maintenance.table_counts(conn)
    finally:
        conn.close()
    print(f"{settings.DB_PATH}: schema {version} (this code expects {len(db.MIGRATIONS)})")
    print(", ".join(f"{name} {count}" for name, count in counts))
    for problem in problems:
        print(f"PROBLEM: {problem}", file=sys.stderr)
    if version != len(db.MIGRATIONS):
        print("the schema is not current; run initdb to migrate it", file=sys.stderr)
    return 1 if problems or version != len(db.MIGRATIONS) else 0


def _cmd_vacuum(_args: argparse.Namespace) -> int:
    conn = db.connect()
    try:
        sizes = maintenance.vacuum(conn)
    finally:
        conn.close()
    before, after = (sizes[k]["db"] + sizes[k]["wal"] for k in ("before", "after"))
    print(f"{maintenance.format_bytes(before)} -> {maintenance.format_bytes(after)}")
    return 0


def _cmd_reset(args: argparse.Namespace) -> int:
    running = _services_running()
    if running:
        print(f"stop the services first (they are running: {', '.join(running)})", file=sys.stderr)
        return 1
    if not args.yes:
        print("reset deletes ALL stored history (samples, events, shutdown runs); re-run with --yes to confirm",
              file=sys.stderr)
        return 2
    print(f"database recreated empty (schema {maintenance.reset_database()})")
    return 0


def _cmd_update(args: argparse.Namespace) -> int:
    """Needs no valid config: an update may be what fixes it. With units installed the services are stopped while
    the tree is replaced and started again afterwards, whatever the outcome. Installing needs root."""
    from .admin import service  # pylint: disable=import-outside-toplevel

    try:
        info = update.check()
        print(f"Installed: {info['version']}" + (f" ({info['tag']})" if info["tag"] else f" (commit {info['commit'][:8]})"))
        print(f"Latest release: {info['latest']}")
        if args.check:
            print("A newer release is available; run `update` to install it." if info["available"] else "Up to date.")
            return 0
        target = args.to or info["latest"]
        if not args.to and not info["available"]:
            print("Up to date.")
            return 0
        if not args.yes:
            try:
                answer = input(f"Install {target}? [y/N] ")
            except (EOFError, KeyboardInterrupt):
                answer = ""
            if not answer.strip().lower().startswith("y"):
                print("Cancelled.")
                return 1
        if not service.is_root():
            print("An update changes the root-owned install; run it as root: sudo ups-monitor update", file=sys.stderr)
            return 1
        managed = not args.no_units and service.units_installed()
        if managed:
            print("Stopping the services while the code is replaced ...")
            subprocess.run(service.stop_command(), check=False)
        try:
            old = update.apply(args.to, args.force)
            code = 0
            if old is not None and update.deploy_changed(old):
                if managed:
                    command = service.install_command(perms.service_user())
                    print(f"deploy/ changed; reinstalling the units: {' '.join(command)}")
                    if subprocess.run(command, check=False).returncode != 0:
                        print("Reinstalling the units failed; run deploy/install.sh as root yourself.", file=sys.stderr)
                        code = 1
                else:
                    print("deploy/ changed: run deploy/install.sh as root to apply it to the systemd units and the command.")
        finally:
            if managed:
                print("Starting the services ...")
                subprocess.run(service.start_command(), check=False)
        return code
    except update.UpdateError as exc:
        print(exc, file=sys.stderr)
        return 1


def _cmd_releases(_args: argparse.Namespace) -> int:
    try:
        tags = update.release_tags()
    except update.UpdateError as exc:
        print(exc, file=sys.stderr)
        return 1
    installed = f"v{settings.VERSION}"
    for tag in reversed(tags[-10:]):
        print(f"{tag}{'  <- installed' if tag == installed else ''}")
    if not tags:
        print("no release tags yet")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m app")
    parser.add_argument(
        "command",
        choices=COMMANDS,
        help="admin: the interactive console. "
        "poll: one read of the UPS, nothing stored. check: verify ping/ssh/sudo on every shutdown target, "
        "powers nothing off. testmail/testkuma: send one test message to verify the setup. "
        "retention: run the rollup/purge once now. "
        "drill: rehearse the shutdown sequence in forced dry-run mode (sends the real emails). "
        "backup/restore: a bundle of the database, config, .env and SSH keys. "
        "check-db/vacuum/reset: database maintenance. "
        "update/releases: install the newest release (a vMAJOR.MINOR.PATCH git tag) or list releases",
    )
    parser.add_argument("file", nargs="?", help="restore: the backup to restore; backup: where to write it")
    parser.add_argument("--db-only", action="store_true", help="backup only: the database alone, not the whole bundle")
    parser.add_argument("--no-files", action="store_true", help="restore only: leave config.yaml, .env and keys alone")
    parser.add_argument("--yes", action="store_true", help="restore/reset/update: do not ask for confirmation")
    parser.add_argument("--check", action="store_true", help="update only: just say whether a newer release exists")
    parser.add_argument("--to", metavar="TAG", help="update only: install this release instead of the newest")
    parser.add_argument("--force", action="store_true", help="update only: also update a clone that is on a branch")
    parser.add_argument("--no-units", action="store_true", help="update only: do not stop and start the services")
    parser.add_argument(
        "--trust-new-hosts",
        action="store_true",
        help="check only: pin host keys of machines not yet in keys/known_hosts (use once, on a trusted LAN)",
    )
    parser.add_argument("--dev", action="store_true", help="web only: Flask dev server instead of gunicorn")
    args = parser.parse_args(argv)

    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    settings.load_env()
    try:
        return _run(args)
    except (maintenance.MaintenanceError, update.UpdateError) as exc:
        print(exc, file=sys.stderr)
        return 1
    finally:
        if args.command not in ("monitor", "web", "admin"):
            perms.fix_permissions()  # run as root, a command may leave root-owned files in data/ or keys/


def _run(args: argparse.Namespace) -> int:
    if args.command == "admin":
        from .admin import run  # pylint: disable=import-outside-toplevel

        return run()
    simple = {"backup": _cmd_backup, "restore": _cmd_restore, "check-db": _cmd_check_db, "vacuum": _cmd_vacuum,
              "reset": _cmd_reset, "update": _cmd_update, "releases": _cmd_releases}
    if args.command in simple:
        return simple[args.command](args)
    if args.command == "initdb":
        version = db.init_db()
        print(f"{settings.DB_PATH}: schema version {version}")
        return 0
    if args.command == "web":
        from .web.server import serve

        serve(dev=args.dev)
        return 0

    try:
        cfg = config.load_config()
    except config.ConfigError as exc:
        print(exc, file=sys.stderr)
        return 1

    if args.command == "config":
        print(f"{settings.CONFIG_PATH}: OK ({len(cfg.shutdown.machines)} shutdown machines, dry_run={cfg.shutdown.dry_run})")
    elif args.command == "poll":
        try:
            values = nut.fetch_vars(
                cfg.ups.host, cfg.ups.port, cfg.ups.name, tls=cfg.ups.tls, timeout=cfg.ups.connect_timeout_s
            )
        except nut.NutError as exc:
            print(f"{exc.kind}: {exc}", file=sys.stderr)
            return 1
        for key in sorted(values):
            print(f"{key} = {values[key]}")
    elif args.command == "check":
        results = shutdown.preflight(cfg.shutdown, shutdown.SubprocessRunner(), accept_new=args.trust_new_hosts)
        for r in results:
            print(f"{'OK  ' if r.ok else 'FAIL'} {r.name}: {r.detail}")
        try:  # so the dashboard shows what was just verified
            db.init_db()
            conn = db.connect()
            try:
                readiness.save(conn, results, int(time.time()), "cli")
            finally:
                conn.close()
        except sqlite3.Error as exc:
            print(f"note: results not stored for the dashboard ({exc})", file=sys.stderr)
        return 0 if all(r.ok for r in results) else 1
    elif args.command == "drill":
        from .drill import run_drill

        for machine, state, detail in run_drill(cfg, os.environ):
            print(f"{state:8} {machine}: {detail}")
    elif args.command == "testmail":
        if not cfg.smtp.enabled:
            print("smtp.enabled is false in config.yaml", file=sys.stderr)
            return 1
        event = Event(int(time.time()), "test", "info", "Test message from ups_monitor")
        try:
            send_message(cfg.smtp, os.environ, build_message(cfg.smtp, event, socket.gethostname()))
        except Exception as exc:
            print(f"FAIL: {type(exc).__name__}: {exc}", file=sys.stderr)
            return 1
        print(f"OK: sent to {', '.join(cfg.smtp.recipients)}")
    elif args.command == "retention":
        from .retention import RetentionRunner

        stats = RetentionRunner(cfg.retention, db.connect).run_once()
        print(
            f"rolled up {stats.minutes_rolled} minutes, deleted {stats.raw_deleted} raw and "
            f"{stats.rollups_deleted} rollup rows, {stats.events_deleted} events and "
            f"{stats.shutdown_runs_deleted} shutdown runs, freed {stats.pages_freed} pages"
        )
    elif args.command == "testkuma":
        if not cfg.kuma.enabled:
            print("kuma.enabled is false in config.yaml", file=sys.stderr)
            return 1
        pusher = kuma.KumaPusher(os.environ[cfg.kuma.push_url_env], cfg.kuma.interval_s, cfg.ups.poll_interval_s)
        try:
            pusher._open(pusher.build_url("up", "test from ups_monitor"), settings.KUMA_TIMEOUT_S)
        except Exception as exc:
            print(f"FAIL: {type(exc).__name__}", file=sys.stderr)
            return 1
        print("OK: push sent")
    else:
        from . import monitor

        monitor.run()
    return 0


if __name__ == "__main__":
    sys.exit(main())

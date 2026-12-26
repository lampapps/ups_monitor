"""Database maintenance and backups for the admin tools: integrity, vacuum, reset, and backup bundles.

A bundle is a `.tar.gz` holding a consistent copy of the database (`ups.db`), `config.yaml`, `.env`, the SSH key the
shutdown targets trust (`keys/`) and a `manifest.json` with the version and a SHA-256 of every file. Bundles hold
secrets, so they are written 0600. A plain `.db` file (database only) is also accepted by `restore`.
"""

import hashlib
import io
import json
import os
import shutil
import sqlite3
import tarfile
import tempfile
import time
from datetime import datetime
from pathlib import Path
from typing import BinaryIO

from . import db, perms, settings

BUNDLE_SUFFIX = ".tar.gz"
MANIFEST = "manifest.json"
DB_MEMBER = "ups.db"
FORMAT = 1
BACKUP_PREFIX = "ups-backup-"
SAFETY_PREFIX = "pre-restore-"
SAFETY_KEEP = 3
MAX_MEMBER_BYTES = 4 * 1024**3
MAX_MANIFEST_BYTES = 1_000_000

class MaintenanceError(Exception):
    """A maintenance task failed or was refused; the message says why."""


def backup_dir() -> Path:
    return settings.DATA_DIR / "backups"


def _members() -> dict:
    """Bundle member name -> where that file lives in this install (looked up late: tests move the paths)."""
    keys = settings.KEYS_DIR
    return {
        DB_MEMBER: settings.DB_PATH,
        "config.yaml": settings.CONFIG_PATH,
        ".env": settings.ENV_PATH,
        "keys/ups_shutdown": keys / "ups_shutdown",
        "keys/ups_shutdown.pub": keys / "ups_shutdown.pub",
        "keys/known_hosts": keys / "known_hosts",
    }


def is_bundle(path: Path | str) -> bool:
    return str(path).endswith((BUNDLE_SUFFIX, ".tgz"))


def format_bytes(size: int) -> str:
    """'1.5 MiB' style text."""
    value = float(size)
    for unit in ("B", "KiB", "MiB", "GiB"):
        if value < 1024 or unit == "GiB":
            return f"{value:.0f} {unit}" if unit == "B" else f"{value:.1f} {unit}"
        value /= 1024
    return f"{size} B"


def integrity_problems(conn: sqlite3.Connection) -> list[str]:
    """Messages from SQLite's integrity and foreign key checks; empty when the database is sound."""
    problems = [row[0] for row in conn.execute("PRAGMA integrity_check") if row[0] != "ok"]
    problems += [f"foreign key violation in {row[0]} (row {row[1]})" for row in conn.execute("PRAGMA foreign_key_check")]
    return problems


def file_sizes(path: Path | None = None) -> dict:
    """Bytes used by the database file and its WAL (0 when absent)."""
    path = Path(path or settings.DB_PATH)

    def size(candidate: Path) -> int:
        return candidate.stat().st_size if candidate.exists() else 0

    return {"db": size(path), "wal": size(Path(f"{path}-wal"))}


def vacuum(conn: sqlite3.Connection) -> dict:
    """Reclaim free pages and fold the WAL in; returns the file sizes before and after."""
    before = file_sizes()
    try:
        conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
        conn.execute("PRAGMA incremental_vacuum")
        conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
    except sqlite3.Error as exc:
        raise MaintenanceError(f"vacuum failed: {exc}") from exc
    return {"before": before, "after": file_sizes()}


def table_counts(conn: sqlite3.Connection) -> list[tuple[str, int]]:
    """[(table, rows)] for every application table, largest first."""
    names = [row[0] for row in conn.execute(
        "SELECT name FROM sqlite_master WHERE type = 'table' AND name NOT LIKE 'sqlite_%' ORDER BY name")]
    counts = [(name, conn.execute(f'SELECT COUNT(*) FROM "{name}"').fetchone()[0]) for name in names]
    return sorted(counts, key=lambda item: (-item[1], item[0]))


def reset_database() -> int:
    """Delete the database (and its WAL files) and recreate it empty; returns the new schema version."""
    for suffix in ("", "-wal", "-shm"):
        Path(f"{settings.DB_PATH}{suffix}").unlink(missing_ok=True)
    return db.init_db()


def check_database_file(source: Path) -> int:
    """Validate that `source` is an intact database this version can use; returns its schema version."""
    if not source.is_file():
        raise MaintenanceError(f"{source} not found")
    try:
        conn = sqlite3.connect(f"file:{source}?mode=ro", uri=True)
    except sqlite3.Error as exc:
        raise MaintenanceError(f"cannot open {source}: {exc}") from exc
    try:
        try:
            version = conn.execute("PRAGMA user_version").fetchone()[0]
            result = [row[0] for row in conn.execute("PRAGMA integrity_check")]
        except sqlite3.Error as exc:
            raise MaintenanceError(f"{source} is not a usable database: {exc}") from exc
    finally:
        conn.close()
    if result != ["ok"]:
        raise MaintenanceError(f"{source} failed the integrity check: {result[0]}")
    if version < 1:
        raise MaintenanceError(f"{source} is not a UPS Monitor database (no schema version)")
    if version > len(db.MIGRATIONS):
        raise MaintenanceError(f"{source} has schema version {version}, newer than this code supports ({len(db.MIGRATIONS)})")
    return version


# ---------------------------------------------------------------- backups


def _snapshot_database(target: Path) -> None:
    """A consistent copy of the live database, taken with SQLite's online backup."""
    source = sqlite3.connect(f"file:{settings.DB_PATH}?mode=ro", uri=True)
    try:
        dest = sqlite3.connect(target)
        try:
            source.backup(dest)
        finally:
            dest.close()
    finally:
        source.close()


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def create_backup(dest: Path | None = None, database_only: bool = False, prefix: str = BACKUP_PREFIX) -> Path:
    """Write a bundle (or, with `database_only`, a plain database copy) and return its path."""
    if not settings.DB_PATH.exists():
        raise MaintenanceError(f"{settings.DB_PATH} does not exist yet")
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    folder = backup_dir()
    folder.mkdir(parents=True, exist_ok=True)
    dest = Path(dest) if dest else folder / (f"{prefix}{stamp}.db" if database_only else f"{prefix}{stamp}{BUNDLE_SUFFIX}")
    if dest.exists():
        raise MaintenanceError(f"{dest} already exists")
    with tempfile.TemporaryDirectory(dir=folder) as scratch:
        snapshot = Path(scratch) / DB_MEMBER
        try:
            _snapshot_database(snapshot)
        except sqlite3.Error as exc:
            raise MaintenanceError(f"cannot read the database: {exc}") from exc
        if database_only:
            shutil.copyfile(snapshot, dest)
            os.chmod(dest, 0o600)
            return dest
        files = {DB_MEMBER: snapshot}
        files.update({name: path for name, path in _members().items() if name != DB_MEMBER and path.is_file()})
        manifest = {"format": FORMAT, "version": settings.VERSION, "created": int(time.time()),
                    "files": {name: _sha256(path) for name, path in files.items()}}
        fd = os.open(dest, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "wb") as handle, tarfile.open(fileobj=handle, mode="w:gz") as tar:
            raw = json.dumps(manifest, indent=1).encode()
            info = tarfile.TarInfo(MANIFEST)
            info.size = len(raw)
            tar.addfile(info, io.BytesIO(raw))
            for name, path in files.items():
                info = tarfile.TarInfo(name)
                info.size = path.stat().st_size
                info.mode = 0o600
                with path.open("rb") as source:
                    tar.addfile(info, source)
    return dest


def list_backups() -> list[Path]:
    """Backups in the backup folder, newest first."""
    folder = backup_dir()
    if not folder.is_dir():
        return []
    found = [p for p in folder.iterdir() if p.is_file() and (is_bundle(p) or p.suffix == ".db")]
    return sorted(found, key=lambda p: p.stat().st_mtime, reverse=True)


def _read_bundle(source: Path, scratch: Path) -> dict:
    """Extract the allowed members of a bundle into `scratch`, checking their hashes; returns the manifest."""
    allowed = set(_members())
    try:
        with tarfile.open(source, "r:gz") as tar:
            infos = {m.name: m for m in tar.getmembers()}
            if MANIFEST not in infos or not infos[MANIFEST].isreg() or infos[MANIFEST].size > MAX_MANIFEST_BYTES:
                raise MaintenanceError(f"{source} has no manifest; it is not a UPS Monitor backup")
            handle = tar.extractfile(infos[MANIFEST])
            manifest = json.loads(handle.read() if handle else b"")
            expected = manifest.get("files") or {}
            for name, info in infos.items():
                if name == MANIFEST:
                    continue
                if name not in allowed or not info.isreg() or info.size > MAX_MEMBER_BYTES:
                    raise MaintenanceError(f"{source} holds an unexpected entry: {name}")
            for name in expected:
                if name not in allowed or name not in infos:
                    raise MaintenanceError(f"{source} does not match its manifest ({name})")
            for name in expected:
                target = scratch / name
                target.parent.mkdir(parents=True, exist_ok=True)
                member = tar.extractfile(infos[name])
                if member is None:
                    raise MaintenanceError(f"{source}: cannot read {name}")
                with target.open("wb") as out:
                    shutil.copyfileobj(_Limited(member), out)
                if _sha256(target) != expected[name]:
                    raise MaintenanceError(f"{source}: {name} does not match its checksum; the backup is damaged")
    except (tarfile.TarError, OSError, ValueError, EOFError) as exc:
        raise MaintenanceError(f"{source} cannot be read as a backup: {exc}") from exc
    return manifest


class _Limited:
    """Reader that refuses more than MAX_MEMBER_BYTES, so a bundle cannot fill the disk."""

    def __init__(self, handle: BinaryIO) -> None:
        self._handle, self._left = handle, MAX_MEMBER_BYTES

    def read(self, size: int = -1) -> bytes:
        chunk = self._handle.read(size)
        self._left -= len(chunk)
        if self._left < 0:
            raise MaintenanceError("a backup member is too large")
        return chunk


def _place(source: Path, target: Path, mode: int) -> None:
    """Replace `target` with `source` atomically, creating the folder if needed."""
    target.parent.mkdir(parents=True, exist_ok=True)
    fd, temporary = tempfile.mkstemp(dir=target.parent, prefix=f".{target.name}.")
    try:
        with os.fdopen(fd, "wb") as out, source.open("rb") as handle:
            shutil.copyfileobj(handle, out)
        os.chmod(temporary, mode)
        os.replace(temporary, target)
    except BaseException:
        Path(temporary).unlink(missing_ok=True)
        raise


def restore(source: Path, restore_files: bool = True) -> dict:
    """Put a backup in place: the database, and for a bundle (unless `restore_files` is false) the config, `.env` and
    keys. The services must be stopped first. A safety bundle of the current state is taken beforehand. Returns
    {'version': schema version, 'restored': [member names], 'safety': path or None}."""
    if not source.is_file():
        raise MaintenanceError(f"{source} not found")
    with tempfile.TemporaryDirectory(dir=settings.DATA_DIR if settings.DATA_DIR.is_dir() else None) as scratch_name:
        scratch = Path(scratch_name)
        if is_bundle(source):
            _read_bundle(source, scratch)
            candidate = scratch / DB_MEMBER
            if not candidate.exists():
                raise MaintenanceError(f"{source} holds no database")
        else:
            candidate = source
        version = check_database_file(candidate)
        safety = None
        if settings.DB_PATH.exists():
            safety = create_backup(prefix=SAFETY_PREFIX)
            for old in sorted(backup_dir().glob(f"{SAFETY_PREFIX}*"), key=lambda p: p.stat().st_mtime)[:-SAFETY_KEEP]:
                old.unlink(missing_ok=True)
        for suffix in ("-wal", "-shm"):
            Path(f"{settings.DB_PATH}{suffix}").unlink(missing_ok=True)
        _place(candidate, settings.DB_PATH, 0o640)
        restored = [DB_MEMBER]
        if is_bundle(source) and restore_files:
            for name, path in _members().items():
                if name != DB_MEMBER and (scratch / name).exists():
                    _place(scratch / name, path, 0o600 if name.startswith("keys/") and not name.endswith(".pub") else 0o640)
                    restored.append(name)
    perms.fix_permissions()
    return {"version": version, "restored": restored, "safety": safety}

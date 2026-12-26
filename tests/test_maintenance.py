import io
import json
import sqlite3
import tarfile

import pytest

from app import db, maintenance, settings


@pytest.fixture
def install(tmp_path, monkeypatch):
    """A small install under tmp_path with a database, config, .env and keys."""
    paths = {
        "BASE_DIR": tmp_path, "CONFIG_PATH": tmp_path / "config.yaml", "ENV_PATH": tmp_path / ".env",
        "DATA_DIR": tmp_path / "data", "DB_PATH": tmp_path / "data" / "ups.db", "KEYS_DIR": tmp_path / "keys",
    }
    for name, value in paths.items():
        monkeypatch.setattr(settings, name, value)
    (tmp_path / "keys").mkdir()
    (tmp_path / "config.yaml").write_text("ups: {host: x}\n")
    (tmp_path / ".env").write_text("SMTP_PASSWORD=secret\n")
    (tmp_path / "keys" / "ups_shutdown").write_text("PRIVATE")
    (tmp_path / "keys" / "ups_shutdown.pub").write_text("ssh-ed25519 AAAA test")
    (tmp_path / "keys" / "known_hosts").write_text("host key")
    db.init_db()
    conn = db.connect()
    db.add_event(conn, 1, "monitor_started", "info", "hello")
    conn.close()
    return tmp_path


def event_count():
    conn = db.connect()
    try:
        return conn.execute("SELECT COUNT(*) FROM events").fetchone()[0]
    finally:
        conn.close()


def test_backup_and_restore_round_trip(install):
    bundle = maintenance.create_backup()
    assert bundle.name.startswith(maintenance.BACKUP_PREFIX) and bundle.stat().st_mode & 0o777 == 0o600
    with tarfile.open(bundle) as tar:
        names = set(tar.getnames())
    assert names == {"manifest.json", "ups.db", "config.yaml", ".env", "keys/ups_shutdown", "keys/ups_shutdown.pub", "keys/known_hosts"}

    maintenance.reset_database()
    (install / "config.yaml").write_text("changed: true\n")
    assert event_count() == 0

    result = maintenance.restore(bundle)
    assert event_count() == 1
    assert (install / "config.yaml").read_text() == "ups: {host: x}\n"
    assert (install / "keys" / "ups_shutdown").read_text() == "PRIVATE"
    assert (install / "keys" / "ups_shutdown").stat().st_mode & 0o777 == 0o600
    assert result["safety"].name.startswith(maintenance.SAFETY_PREFIX) and "keys/known_hosts" in result["restored"]


def test_restore_can_leave_the_files_alone(install):
    bundle = maintenance.create_backup()
    (install / "config.yaml").write_text("changed: true\n")
    result = maintenance.restore(bundle, restore_files=False)
    assert result["restored"] == ["ups.db"] and (install / "config.yaml").read_text() == "changed: true\n"


def test_a_plain_database_copy_is_a_backup_too(install):
    copy = maintenance.create_backup(database_only=True)
    maintenance.reset_database()
    assert maintenance.restore(copy)["restored"] == ["ups.db"] and event_count() == 1


def make_bundle(path, members, manifest_files=None):
    with tarfile.open(path, "w:gz") as tar:
        entries = {name: data for name, data in members.items()}
        manifest = json.dumps({"files": manifest_files if manifest_files is not None else {}}).encode()
        info = tarfile.TarInfo("manifest.json")
        info.size = len(manifest)
        tar.addfile(info, io.BytesIO(manifest))
        for name, data in entries.items():
            info = tarfile.TarInfo(name)
            info.size = len(data)
            tar.addfile(info, io.BytesIO(data))
    return path


def test_a_bundle_with_unexpected_members_is_refused(install, tmp_path):
    bad = make_bundle(tmp_path / "bad.tar.gz", {"../evil": b"x"})
    with pytest.raises(maintenance.MaintenanceError, match="unexpected entry"):
        maintenance.restore(bad)
    assert not (tmp_path.parent / "evil").exists()


def test_a_damaged_bundle_is_refused_before_anything_changes(install):
    good = maintenance.create_backup()
    with tarfile.open(good) as tar:
        data = tar.extractfile("ups.db").read()
    bad = make_bundle(install / "damaged.tar.gz", {"ups.db": data}, {"ups.db": "0" * 64})
    with pytest.raises(maintenance.MaintenanceError, match="checksum"):
        maintenance.restore(bad)
    assert event_count() == 1


def test_a_database_from_a_newer_version_is_refused(install, tmp_path):
    newer = tmp_path / "newer.db"
    conn = sqlite3.connect(newer)
    conn.execute(f"PRAGMA user_version = {len(db.MIGRATIONS) + 1}")
    conn.close()
    with pytest.raises(maintenance.MaintenanceError, match="newer than this code"):
        maintenance.restore(newer)


def test_reset_empties_the_history_and_keeps_the_schema(install):
    version = maintenance.reset_database()
    assert version == len(db.MIGRATIONS) and event_count() == 0


def test_integrity_counts_and_vacuum(install):
    conn = db.connect()
    try:
        assert maintenance.integrity_problems(conn) == []
        counts = dict(maintenance.table_counts(conn))
        assert counts["events"] == 1 and "samples" in counts
        sizes = maintenance.vacuum(conn)
        assert sizes["after"]["db"] > 0
    finally:
        conn.close()

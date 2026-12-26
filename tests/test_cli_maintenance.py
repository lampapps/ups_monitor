import pytest

from app import __main__ as cli
from app import db, settings
from app.admin import service


@pytest.fixture
def install(tmp_path, monkeypatch):
    for name, value in {
        "BASE_DIR": tmp_path, "CONFIG_PATH": tmp_path / "config.yaml", "ENV_PATH": tmp_path / ".env",
        "DATA_DIR": tmp_path / "data", "DB_PATH": tmp_path / "data" / "ups.db", "KEYS_DIR": tmp_path / "keys",
    }.items():
        monkeypatch.setattr(settings, name, value)
    (tmp_path / "keys").mkdir()
    (tmp_path / "config.yaml").write_text("ups: {host: x}\n")
    (tmp_path / ".env").write_text("A=1\n")
    monkeypatch.setattr(service, "active_units", lambda: [])
    db.init_db()
    conn = db.connect()
    db.add_event(conn, 1, "monitor_started", "info", "hello")
    conn.close()
    return tmp_path


def events():
    conn = db.connect()
    try:
        return conn.execute("SELECT COUNT(*) FROM events").fetchone()[0]
    finally:
        conn.close()


def test_backup_then_restore_round_trip(install, tmp_path, capsys):
    target = tmp_path / "out.tar.gz"
    assert cli.main(["backup", str(target)]) == 0 and target.exists()
    assert cli.main(["reset", "--yes"]) == 0 and events() == 0
    assert cli.main(["restore", str(target)]) == 2  # needs --yes
    assert cli.main(["restore", str(target), "--yes"]) == 0 and events() == 1


def test_restore_and_reset_refuse_while_the_services_run(install, tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(service, "active_units", lambda: ["ups-monitor.service"])
    assert cli.main(["reset", "--yes"]) == 1 and events() == 1
    assert cli.main(["restore", str(tmp_path / "x.tar.gz"), "--yes"]) == 1
    assert "stop the services first" in capsys.readouterr().err


def test_check_db_and_vacuum(install, capsys):
    assert cli.main(["check-db"]) == 0
    assert "schema" in capsys.readouterr().out
    assert cli.main(["vacuum"]) == 0
    assert "->" in capsys.readouterr().out


def test_a_bad_bundle_is_an_error_not_a_traceback(install, tmp_path, capsys):
    bad = tmp_path / "bad.tar.gz"
    bad.write_text("not a bundle")
    assert cli.main(["restore", str(bad), "--yes"]) == 1
    assert capsys.readouterr().err

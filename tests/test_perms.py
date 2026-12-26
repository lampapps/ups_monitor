import pwd

import pytest

from app import perms, settings


@pytest.fixture
def tree(tmp_path, monkeypatch):
    (tmp_path / "data" / "backups").mkdir(parents=True)
    (tmp_path / "keys").mkdir()
    for name in ("config.yaml", ".env", "data/ups.db", "keys/ups_shutdown", "keys/ups_shutdown.pub", "keys/known_hosts"):
        (tmp_path / name).write_text("x")
    monkeypatch.setattr(settings, "BASE_DIR", tmp_path)
    monkeypatch.setattr(settings, "CONFIG_PATH", tmp_path / "config.yaml")
    monkeypatch.setattr(settings, "ENV_PATH", tmp_path / ".env")
    monkeypatch.setattr(settings, "DATA_DIR", tmp_path / "data")
    monkeypatch.setattr(settings, "KEYS_DIR", tmp_path / "keys")
    monkeypatch.setattr(perms, "UNIT_DIR", tmp_path / "units")
    (tmp_path / "units").mkdir()
    return tmp_path


def write_unit(tree, name, user, directory):
    (tree / "units" / f"{name}.service").write_text(f"[Service]\nUser={user}\nWorkingDirectory={directory}\n")


def test_installed_user_comes_from_the_unit_of_this_install(tree):
    write_unit(tree, "ups-web", "other", "/elsewhere")
    assert perms.installed_user() == ""
    write_unit(tree, "ups-monitor", "svc", tree)
    assert perms.installed_user() == "svc"
    assert perms.service_user() == "svc"


def test_service_user_defaults_when_nothing_is_installed(tree):
    assert perms.service_user() == settings.SERVICE_USER


def test_does_nothing_unless_root(tree):
    assert perms.fix_permissions("whoever") == []


def test_root_hands_out_files(tree, monkeypatch):
    owners = {}
    monkeypatch.setattr(perms.os, "geteuid", lambda: 0)
    monkeypatch.setattr(perms.pwd, "getpwnam", lambda name: pwd.struct_passwd(("svc", "x", 998, 997, "", "/", "")))
    monkeypatch.setattr(perms.os, "chown", lambda path, uid, gid: owners.__setitem__(str(path), (uid, gid)))
    modes = {}
    monkeypatch.setattr(perms.os, "chmod", lambda path, mode: modes.__setitem__(str(path), mode))

    assert perms.fix_permissions("svc") == []

    def at(rel):
        return owners[str(tree / rel)], modes[str(tree / rel)]

    assert at("config.yaml") == ((0, 997), 0o640)
    assert at(".env") == ((0, 997), 0o640)
    assert at("data") == ((998, 997), 0o750)
    assert at("data/ups.db") == ((998, 997), 0o640)
    assert at("keys") == ((998, 997), 0o700)
    assert at("keys/ups_shutdown") == ((998, 997), 0o600)
    assert at("keys/known_hosts") == ((998, 997), 0o600)
    assert at("keys/ups_shutdown.pub") == ((998, 997), 0o644)


def test_missing_account_is_reported_not_raised(tree, monkeypatch):
    monkeypatch.setattr(perms.os, "geteuid", lambda: 0)
    assert perms.fix_permissions("no-such-account-xyz") == ["account no-such-account-xyz does not exist"]

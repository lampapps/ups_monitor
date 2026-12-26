import subprocess
from types import SimpleNamespace

import pytest

from app import __main__ as cli
from app import db, settings, update
from app.admin import service

SETUP_OK = "#!/bin/sh\necho ran >> ran.log\n"
SETUP_FAILS = "#!/bin/sh\nexit 1\n"


def git(cwd, *args):
    result = subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@example.com", "-C", str(cwd), *args],
                            check=True, capture_output=True, text=True)
    return result.stdout.strip()


def release(origin, version, files=None, tag=None):
    """Commit a new version on main and tag it."""
    files = {"VERSION": version + "\n", **(files or {})}
    for name, text in files.items():
        path = origin / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)
        if name.endswith(".sh"):
            path.chmod(0o755)
    git(origin, "add", "-A")
    git(origin, "commit", "-q", "-m", f"{version} - release")
    git(origin, "tag", tag or f"v{version}")


@pytest.fixture
def origin(tmp_path):
    repo = tmp_path / "origin"
    repo.mkdir()
    git(repo, "init", "-q", "-b", "main")
    release(repo, "0.1.0", {"setup.sh": SETUP_OK, "deploy/unit.txt": "one\n"})
    return repo


@pytest.fixture
def clone(origin, tmp_path, monkeypatch):
    """An install at v0.1.0 (a detached HEAD, like bootstrap makes it) with its own data directory."""
    target = tmp_path / "install"
    git(tmp_path, "-c", "advice.detachedHead=false", "clone", "-q", "--branch", "v0.1.0", str(origin), str(target))
    monkeypatch.setattr(update, "CODE_DIR", target)
    monkeypatch.setattr(settings, "VERSION", "0.1.0")
    monkeypatch.setattr(settings, "BASE_DIR", target)
    monkeypatch.setattr(settings, "DATA_DIR", tmp_path / "data")
    monkeypatch.setattr(settings, "DB_PATH", tmp_path / "data" / "ups.db")
    db.init_db()
    return target


def at(clone):
    return git(clone, "describe", "--tags", "--exact-match")


class TestVersionsAndCheck:
    def test_parse_version(self):
        assert update.parse_version("v0.10.2") == (0, 10, 2) and update.parse_version("1.2.3") == (1, 2, 3)
        assert update.parse_version("v1.2") is None and update.parse_version("v1.2.3-rc1") is None

    def test_release_tags_are_sorted_by_number_and_ignore_other_tags(self, origin, clone):
        release(origin, "0.2.0")
        release(origin, "0.10.0")
        git(origin, "tag", "v0.11")
        git(origin, "tag", "nightly")
        assert update.release_tags() == ["v0.1.0", "v0.2.0", "v0.10.0"]
        assert update.latest_tag() == "v0.10.0"

    def test_no_release_tags_is_an_error(self, origin, clone):
        git(origin, "tag", "-d", "v0.1.0")
        with pytest.raises(update.UpdateError, match="no release tags"):
            update.latest_tag()

    def test_not_a_clone_is_an_error(self, tmp_path, monkeypatch):
        monkeypatch.setattr(update, "CODE_DIR", tmp_path)
        with pytest.raises(update.UpdateError, match="not a git clone"):
            update.describe()

    def test_check_reports_up_to_date_and_newer(self, origin, clone):
        info = update.check()
        assert info["available"] is False and info["latest"] == "v0.1.0" and info["tag"] == "v0.1.0"
        release(origin, "0.2.0")
        assert update.check()["available"] is True


class TestApply:
    def test_moves_to_the_newest_release_and_refreshes(self, origin, clone):
        release(origin, "0.2.0", {"setup.sh": SETUP_OK, "app.txt": "new\n"})
        lines = []
        old = update.apply(say=lines.append)
        assert old == git(clone, "rev-parse", "v0.1.0^{commit}")
        assert at(clone) == "v0.2.0" and (clone / "app.txt").exists() and (clone / "ran.log").exists()
        assert lines[-1] == "Now at v0.2.0."

    def test_already_there_changes_nothing(self, clone):
        lines = []
        assert update.apply(say=lines.append) is None
        assert lines[-1] == "Already at v0.1.0."

    def test_unknown_and_malformed_releases_are_refused(self, clone):
        with pytest.raises(update.UpdateError, match="does not exist"):
            update.apply("v9.9.9")
        with pytest.raises(update.UpdateError, match="not a release tag"):
            update.apply("main")

    def test_local_changes_block_it(self, origin, clone):
        release(origin, "0.2.0")
        (clone / "deploy" / "unit.txt").write_text("edited\n")
        with pytest.raises(update.UpdateError, match="local changes"):
            update.apply()
        assert at(clone) == "v0.1.0"

    def test_untracked_files_do_not_block_it(self, origin, clone):
        release(origin, "0.2.0")
        (clone / ".env").write_text("SECRET=1\n")
        assert update.apply(say=lambda _: None)
        assert (clone / ".env").read_text() == "SECRET=1\n"

    def test_a_branch_needs_force(self, origin, clone):
        release(origin, "0.2.0")
        git(clone, "checkout", "-q", "-b", "work")
        with pytest.raises(update.UpdateError, match="development copy"):
            update.apply()
        assert update.apply(force=True, say=lambda _: None)
        assert at(clone) == "v0.2.0"

    def test_a_failing_refresh_goes_back(self, origin, clone):
        release(origin, "0.2.0", {"setup.sh": SETUP_FAILS})
        lines = []
        with pytest.raises(update.UpdateError, match="undone"):
            update.apply(say=lines.append)
        assert at(clone) == "v0.1.0" and (clone / "VERSION").read_text().strip() == "0.1.0"
        assert any("going back" in line for line in lines)

    def test_a_tag_that_was_moved_is_refused(self, origin, clone):
        release(origin, "0.2.0")
        update.apply(say=lambda _: None)
        git(origin, "commit", "-q", "--allow-empty", "-m", "other")
        git(origin, "tag", "-f", "v0.2.0")
        git(clone, "checkout", "-q", "v0.1.0")
        git(clone, "tag", "-d", "v0.2.0")
        with pytest.raises(update.UpdateError, match="must not move"):
            update.apply("v0.2.0", say=lambda _: None)
        assert at(clone) == "v0.1.0"

    def test_deploy_changed(self, origin, clone):
        release(origin, "0.2.0", {"README.md": "x\n"})
        release(origin, "0.3.0", {"deploy/unit.txt": "two\n"})
        assert update.deploy_changed(update.apply("v0.2.0", say=lambda _: None)) is False
        assert update.deploy_changed(update.apply("v0.3.0", say=lambda _: None)) is True


class TestCommand:
    @pytest.fixture
    def systemctl(self, monkeypatch):
        """Record every command the CLI runs instead of running it; the units count as installed."""
        ran = []
        monkeypatch.setattr(service, "is_root", lambda: True)
        monkeypatch.setattr(service, "units_installed", lambda: True)
        monkeypatch.setattr(service, "stop_command", lambda: ["stop"])
        monkeypatch.setattr(service, "start_command", lambda: ["start"])
        monkeypatch.setattr(service, "install_command", lambda user="": ["install", user])
        monkeypatch.setattr(cli.perms, "service_user", lambda: "svc")
        monkeypatch.setattr(cli, "subprocess", SimpleNamespace(
            run=lambda command, check=False: ran.append(list(command)) or subprocess.CompletedProcess(command, 0)))
        return ran

    def test_check_reports_without_changing_anything(self, origin, clone, capsys, systemctl):
        assert cli.main(["update", "--check"]) == 0
        out = capsys.readouterr().out
        assert "Installed: 0.1.0 (v0.1.0)" in out and "Up to date." in out
        release(origin, "0.2.0")
        assert cli.main(["update", "--check"]) == 0
        assert "A newer release is available" in capsys.readouterr().out
        assert at(clone) == "v0.1.0" and systemctl == []

    def test_declining_the_question_cancels(self, origin, clone, capsys, monkeypatch, systemctl):
        release(origin, "0.2.0")
        monkeypatch.setattr("builtins.input", lambda prompt="": "n")
        assert cli.main(["update"]) == 1 and "Cancelled." in capsys.readouterr().out
        assert systemctl == []

    def test_the_services_are_stopped_while_the_code_is_replaced_and_started_after(self, origin, clone, systemctl):
        release(origin, "0.2.0", {"README.md": "x\n"})
        assert cli.main(["update", "--yes"]) == 0
        assert systemctl == [["stop"], ["start"]] and at(clone) == "v0.2.0"

    def test_the_units_are_reinstalled_between_stop_and_start_when_deploy_changed(self, origin, clone, systemctl):
        release(origin, "0.2.0", {"deploy/unit.txt": "two\n"})
        assert cli.main(["update", "--yes"]) == 0
        assert systemctl == [["stop"], ["install", "svc"], ["start"]]

    def test_a_failed_update_still_starts_the_services_again(self, origin, clone, systemctl, capsys):
        release(origin, "0.2.0", {"setup.sh": SETUP_FAILS})
        assert cli.main(["update", "--yes"]) == 1
        assert systemctl == [["stop"], ["start"]] and "undone" in capsys.readouterr().err and at(clone) == "v0.1.0"

    def test_no_units_leaves_systemd_alone(self, origin, clone, systemctl, capsys):
        release(origin, "0.2.0", {"deploy/unit.txt": "two\n"})
        assert cli.main(["update", "--yes", "--no-units"]) == 0
        assert systemctl == [] and "run deploy/install.sh" in capsys.readouterr().out

    def test_without_installed_units_nothing_is_stopped(self, origin, clone, systemctl, monkeypatch):
        monkeypatch.setattr(service, "units_installed", lambda: False)
        release(origin, "0.2.0")
        assert cli.main(["update", "--yes"]) == 0 and systemctl == []

    def test_an_update_needs_root(self, origin, clone, capsys, monkeypatch, systemctl):
        release(origin, "0.2.0")
        monkeypatch.setattr(service, "is_root", lambda: False)
        assert cli.main(["update", "--yes"]) == 1
        assert "as root" in capsys.readouterr().err

    def test_releases_lists_the_tags_newest_first(self, origin, clone, capsys):
        release(origin, "0.2.0")
        assert cli.main(["releases"]) == 0
        assert capsys.readouterr().out.splitlines() == ["v0.2.0", "v0.1.0  <- installed"]

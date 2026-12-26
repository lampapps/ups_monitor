"""Console tests drive the real Textual app headlessly; processes are replaced by fakes."""

import asyncio
import shutil
from pathlib import Path

import pytest
from textual.widgets import Button, DataTable, RichLog, TabbedContent

from app import __main__ as cli
from app import admin, db, settings
from app.admin import machines, service, status
from app.admin.app import AdminApp
from app.admin.panes import PANES

ROOT = Path(__file__).resolve().parent.parent


@pytest.fixture
def install(tmp_path, monkeypatch):
    """An install under tmp_path with the example config, a key pair and a database."""
    paths = {
        "BASE_DIR": tmp_path, "CONFIG_PATH": tmp_path / "config.yaml", "ENV_PATH": tmp_path / ".env",
        "DATA_DIR": tmp_path / "data", "DB_PATH": tmp_path / "data" / "ups.db", "KEYS_DIR": tmp_path / "keys",
        "SSH_KEY_PATH": tmp_path / "keys" / "ups_shutdown", "KNOWN_HOSTS_PATH": tmp_path / "keys" / "known_hosts",
        "VERSION_PATH": tmp_path / "VERSION",
    }
    for name, value in paths.items():
        monkeypatch.setattr(settings, name, value)
    (tmp_path / "keys").mkdir()
    (tmp_path / "keys" / "ups_shutdown.pub").write_text("ssh-ed25519 AAAAtest ups-monitor\n")
    shutil.copy(ROOT / "config.example.yaml", tmp_path / "config.yaml")
    (tmp_path / ".env").write_text("SMTP_PASSWORD=secret\n")
    (tmp_path / "VERSION").write_text("0.0.1\n")
    db.init_db()
    monkeypatch.setattr(service, "available", lambda: False)
    return tmp_path


def drive(scenario, size=(130, 45)):
    async def main():
        app = AdminApp()
        async with app.run_test(size=size) as pilot:
            await pilot.pause()
            return await scenario(app, pilot)

    return asyncio.run(main())


async def wait_for(pilot, predicate, what="condition", timeout=5.0):
    waited = 0.0
    while waited < timeout:
        await pilot.pause(0.05)
        if predicate():
            return
        waited += 0.05
    raise AssertionError(f"timed out waiting for {what}")


def dialog_title(app):
    labels = list(app.screen.query(".dialog-title"))
    return str(labels[0].render()) if labels else None


def test_every_cli_command_is_in_the_console():
    commands = set(cli.COMMANDS)
    assert commands == set(admin.COVERAGE) | admin.NOT_COVERED
    actions = {action for pane in PANES for action in pane.ACTIONS}
    assert set(admin.COVERAGE.values()) <= actions


def test_tabs_are_numbered_in_key_order():
    assert [pane.TAB_TITLE[0] for pane in PANES] == list("1234567")


def test_status_rows_describe_the_install(install):
    items = dict(status.rows(None, "bad config", 1_000_000))
    assert settings.VERSION in items["Version"]
    assert any("bad config" in value for value in items.values())


def test_machines_rows_start_unverified_then_follow_stored_results(install):
    from app import config

    cfg = config.load_config(check_env=False)
    rows = machines.readiness_rows(cfg)
    assert [cells[1] for _, cells in rows] == ["P3Tiny", "pi4-1", "this host"]
    assert all(cells[2] == "UNVERIFIED" for _, cells in rows)
    assert machines.shutdown_in_progress() is False


def test_setup_target_command_carries_the_public_key(install, monkeypatch):
    monkeypatch.setattr(machines, "monitor_ip", lambda: "10.0.0.5")
    command = machines.setup_target_command()
    assert "setup-target.sh" in command and "--from 10.0.0.5" in command and "ssh-ed25519 AAAAtest" in command
    (install / "keys" / "ups_shutdown.pub").unlink()
    assert machines.setup_target_command() is None


def test_every_tab_loads_and_keys_switch_tabs(install):
    async def scenario(app, pilot):
        tabs = app.query_one(TabbedContent)
        for number, pane in enumerate(PANES, start=1):
            await pilot.press(str(number))
            await pilot.pause(0.3)
            assert tabs.active == pane.TAB_ID
        await pilot.press("1")
        await pilot.pause(0.3)
        return [(str(a), str(b)) for a, b in (app.screen.query_one("#status-table", DataTable).get_row_at(i)
                                              for i in range(app.screen.query_one("#status-table", DataTable).row_count))]

    rows = drive(scenario)
    assert rows and rows[0][0] == "Version"


def test_machines_tab_lists_the_configured_machines(install):
    async def scenario(app, pilot):
        await pilot.press("2")
        await wait_for(pilot, lambda: app.screen.query_one("#machines-table", DataTable).row_count == 3, "machines")

    drive(scenario)


def test_check_now_runs_the_check_command(install, monkeypatch):
    calls = []

    async def fake_cli(self, *args, as_service=True, timeout=600):
        calls.append(args)
        return 0, "all good"

    monkeypatch.setattr(AdminApp, "run_cli", fake_cli)

    async def scenario(app, pilot):
        await pilot.press("2")
        await pilot.pause(0.3)
        app.screen.query_one("#check", Button).press()
        await wait_for(pilot, lambda: dialog_title(app) == "Readiness check", "result dialog")

    drive(scenario)
    assert calls == [("check",)]


def test_check_now_is_refused_while_a_shutdown_runs(install, monkeypatch):
    calls = []

    async def fake_cli(self, *args, **kwargs):
        calls.append(args)
        return 0, ""

    monkeypatch.setattr(AdminApp, "run_cli", fake_cli)
    monkeypatch.setattr(machines, "shutdown_in_progress", lambda: True)

    async def scenario(app, pilot):
        await pilot.press("2")
        await pilot.pause(0.3)
        app.screen.query_one("#check", Button).press()
        await pilot.pause(0.5)
        assert dialog_title(app) is not None

    drive(scenario)
    assert calls == []


def test_diagnostics_poll_shows_the_command_output(install, monkeypatch):
    async def fake_cli(self, *args, **kwargs):
        return 0, "UPS status: OL"

    monkeypatch.setattr(AdminApp, "run_cli", fake_cli)

    async def scenario(app, pilot):
        await pilot.press("5")
        await pilot.pause(0.3)
        app.screen.query_one("#poll", Button).press()
        log = app.screen.query_one(RichLog)
        await wait_for(pilot, lambda: any("UPS status: OL" in line.text for line in log.lines), "poll output")

    drive(scenario)


def test_drill_needs_confirmation(install, monkeypatch):
    calls = []

    async def fake_cli(self, *args, **kwargs):
        calls.append(args)
        return 0, ""

    monkeypatch.setattr(AdminApp, "run_cli", fake_cli)

    async def scenario(app, pilot):
        await pilot.press("5")
        await pilot.pause(0.3)
        app.screen.query_one("#drill", Button).press()
        await wait_for(pilot, lambda: dialog_title(app) == "Rehearse the shutdown", "confirmation")
        assert calls == []
        await pilot.press("escape")
        await pilot.pause(0.3)

    drive(scenario)
    assert calls == []

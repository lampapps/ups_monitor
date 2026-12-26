"""The admin console application: tabs, shared dialogs and helpers, and the base class of every tab."""

import asyncio
import getpass
import socket
import sqlite3
import subprocess
import sys
from pathlib import Path
from typing import Any, Awaitable, Callable, Optional

from textual.app import App, ComposeResult
from textual.binding import Binding
from textual.containers import Vertical
from textual.widgets import Button, DataTable, Footer, Header, TabbedContent, TabPane

from .. import config, maintenance, perms, settings, update
from . import dialogs, editor, service
from .logs import Capture


class Pane(Vertical):
    """One tab. `ACTIONS` maps console action ids to the methods that perform them (see admin.COVERAGE)."""

    TAB_ID = ""
    TAB_TITLE = ""
    ACTIONS: dict = {}

    async def reload(self) -> None:
        """Refresh what the tab shows; called when it is opened and on 'r'."""

    def focus_primary(self) -> None:
        """Put the keyboard on the tab's main widget so its key bindings show in the footer."""
        for widget in (*self.query(DataTable), *self.query(Button)):
            widget.focus()
            return

    @property
    def admin(self) -> "AdminApp":
        return self.app  # type: ignore[return-value]


def _run_visible(command: list, cwd: Optional[Path] = None) -> int:
    print(f"$ {' '.join(command)}")
    code = subprocess.run(command, check=False, cwd=cwd).returncode
    try:
        input("\nPress Enter to return to the console... ")
    except EOFError:
        pass
    return code


class AdminApp(App):
    TITLE = "UPS Monitor admin"
    CSS_PATH = "admin.tcss"
    BINDINGS = [
        Binding("q", "quit", "Quit"),
        Binding("r", "refresh_pane", "Refresh"),
        Binding("1", "tab('status')", "Status", show=False),
        Binding("2", "tab('machines')", "Machines", show=False),
        Binding("3", "tab('files')", "Config", show=False),
        Binding("4", "tab('database')", "Database", show=False),
        Binding("5", "tab('diagnostics')", "Diagnostics", show=False),
        Binding("6", "tab('service')", "Service", show=False),
        Binding("7", "tab('docs')", "Docs", show=False),
    ]

    def __init__(self, capture: Optional[Capture] = None):
        super().__init__()
        self.capture = capture or Capture()
        self._who = ""
        self._restart_for: Optional[str] = None

    # ---------------------------------------------------------------- layout

    def panes(self) -> list:
        from .panes import PANES  # late: panes import this module

        return PANES

    def compose(self) -> ComposeResult:
        yield Header()
        with TabbedContent(initial="status"):
            for pane in self.panes():
                with TabPane(f"{pane.TAB_TITLE}", id=pane.TAB_ID):
                    yield pane()
        yield Footer()

    def on_mount(self) -> None:
        try:
            user = getpass.getuser()
        except (KeyError, OSError):
            user = "?"
        self._who = f"{user} · {settings.BASE_DIR}"
        self.title = f"UPS Monitor admin {settings.VERSION} on {socket.gethostname()}"
        self.sub_title = self._who
        self.set_interval(10, self._check_restart)

    def _check_restart(self) -> None:
        """An update run elsewhere (the command line, git) replaces the code on disk but not the code this console
        loaded; say so instead of letting it validate with old rules."""
        on_disk = settings.read_version(settings.VERSION_PATH)
        if on_disk in ("unknown", settings.VERSION) or on_disk == self._restart_for:
            return
        self._restart_for = on_disk
        self.sub_title = f"RESTART NEEDED (running {settings.VERSION}, installed {on_disk}) · {self._who}"
        self.notify(f"The code was updated to {on_disk} while this console was open (it is running "
                    f"{settings.VERSION}). Quit (q) and reopen it.", title="Restart the console", severity="warning",
                    timeout=30)

    def active_pane(self) -> Optional[Pane]:
        pane = self.query_one(TabbedContent).active_pane
        return pane.query(Pane).first() if pane is not None else None

    def on_tabbed_content_tab_activated(self, event: TabbedContent.TabActivated) -> None:
        pane = event.pane.query(Pane).first() if event.pane is not None else None
        if pane is not None:
            pane.focus_primary()
            self.spawn(pane.reload)

    def action_tab(self, tab_id: str) -> None:
        self.query_one(TabbedContent).active = tab_id

    def action_refresh_pane(self) -> None:
        pane = self.active_pane()
        if pane is not None:
            self.spawn(pane.reload)

    # ---------------------------------------------------------------- running work

    def spawn(self, func: Callable[..., Awaitable], *args: Any) -> None:
        """Run an async action in a worker (where dialogs can be awaited); problems show in an error dialog."""
        async def runner() -> None:
            try:
                await func(*args)
            except (config.ConfigError, maintenance.MaintenanceError, update.UpdateError, editor.EditorError,
                    service.NotRoot, ValueError) as exc:
                await self.error(str(exc))
            except (OSError, sqlite3.Error) as exc:
                await self.error(f"{type(exc).__name__}: {exc}")
            finally:
                perms.fix_permissions()  # the console is root; whatever the action wrote must stay the service's

        self.run_worker(runner(), group="actions", exit_on_error=True)

    def run_external(self, func: Callable[[], Any]) -> Any:
        """Hand the terminal to a program (an editor, a service command) and come back afterwards."""
        with self.suspend():
            return func()

    async def run_editor(self, path: Path) -> int:
        return self.run_external(lambda: editor.run_editor(path))

    async def run_systemctl(self, action: str, units: list) -> int:
        command = service.control_command(action, units)
        return self.run_external(lambda: _run_visible(command))

    async def run_install(self, user: str) -> int:
        command = service.install_command(user)
        return self.run_external(lambda: _run_visible(command))

    async def run_update(self) -> int:
        """Run `update --yes` in the terminal, where its git and setup output is shown as it happens."""
        service.require_root()
        command = [sys.executable, "-m", "app", "update", "--yes"]
        return self.run_external(lambda: _run_visible(command, cwd=settings.BASE_DIR))

    async def run_cli(self, *args: str, as_service: bool = True, timeout: float = 600) -> tuple:
        """Run `python -m app ARGS` (as the service account by default, so it proves what the service can do) and
        return (exit code, combined output)."""
        command = service.app_command(*args, as_service=as_service)
        try:
            process = await asyncio.create_subprocess_exec(
                *command, cwd=settings.BASE_DIR, stdin=asyncio.subprocess.DEVNULL, stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.STDOUT)
        except OSError as exc:
            return 127, f"cannot run {command[0]}: {exc}"
        try:
            out, _ = await asyncio.wait_for(process.communicate(), timeout)
        except asyncio.TimeoutError:
            process.kill()
            await process.wait()
            return 124, f"timed out after {timeout:.0f} s"
        return process.returncode or 0, out.decode("utf-8", "replace").strip()

    # ---------------------------------------------------------------- dialogs (await inside spawn)

    async def confirm(self, title: str, message: str, **options: Any) -> tuple:
        return await self.push_screen_wait(dialogs.ConfirmDialog(title, message, **options))

    async def show(self, title: str, body: str, copy_text: Optional[str] = None, error: bool = False) -> None:
        await self.push_screen_wait(dialogs.MessageDialog(title, body, copy_text, error))

    async def error(self, message: str) -> None:
        await self.show("Error", message, error=True)

    async def choose(self, title: str, message: str, choices: list) -> Any:
        return await self.push_screen_wait(dialogs.ChoiceDialog(title, message, choices))

    async def pick(self, title: str, options: list, custom_label: Optional[str] = None) -> Any:
        return await self.push_screen_wait(dialogs.PickDialog(title, options, custom_label))

    async def form(self, title: str, fields: list, submit: Callable[[dict], Any], save_label: str = "Save") -> Any:
        return await self.push_screen_wait(dialogs.FormDialog(title, fields, submit, save_label))

    async def multipick(self, title: str, columns: list, rows: list, action: str, **options: Any) -> Any:
        return await self.push_screen_wait(dialogs.MultiPickDialog(title, columns, rows, action, **options))

    # ---------------------------------------------------------------- service helpers

    async def restart_services(self) -> None:
        if not await asyncio.to_thread(service.units_installed):
            await self.show("Restart the services", "The systemd units are not installed for this directory. Install "
                            "them from the Service tab, or restart whatever runs the monitor yourself.")
            return
        code = await self.run_systemctl("restart", [unit for _, unit in service.unit_names()])
        await self.show("Restart the services", "systemctl restart "
                        + ("succeeded." if code == 0 else f"exited with status {code}."), error=code != 0)

    async def reinstall_units(self) -> None:
        """Run deploy/install.sh: the first install, or again keeping the installed user."""
        if not await asyncio.to_thread(service.available):
            await self.show("Install the services", "systemd is not available on this host. Run `python -m app "
                            "monitor` and `python -m app web` from another supervisor.")
            return
        user = perms.installed_user()
        verb = "Reinstall" if user else "Install"
        ok, _ = await self.confirm(
            f"{verb} the services",
            f"Run deploy/install.sh for {settings.BASE_DIR}? The services run as '{perms.service_user()}'; the "
            "file ownership, the sudoers rule and the units are put right. It runs in the terminal.", confirm=verb)
        if not ok:
            return
        code = await self.run_install(perms.service_user())
        await self.show(f"{verb} the services", "deploy/install.sh " + ("finished." if code == 0 else f"exited with status {code}."),
                        error=code != 0)

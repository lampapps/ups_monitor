"""Machines tab: the shutdown readiness of every machine, checking it now, pinning host keys, and setting up a target."""

import asyncio
import datetime

from textual import on
from textual.app import ComposeResult
from textual.binding import Binding
from textual.containers import Horizontal
from textual.widgets import Button, DataTable, Static

from ... import config
from .. import machines
from ..app import Pane
from ..logs import audit


class MachinesPane(Pane):
    TAB_ID = "machines"
    TAB_TITLE = "2 Machines"
    ACTIONS = {"check": "do_check", "machines.trust": "do_trust", "machines.setup": "do_setup"}
    BINDINGS = [
        Binding("c", "check", "Check now"), Binding("t", "trust", "Check + pin new hosts"),
        Binding("s", "setup", "Set up a target"),
    ]

    def __init__(self) -> None:
        super().__init__()
        self._details: dict = {}

    def compose(self) -> ComposeResult:
        yield Static("Shutdown readiness: can this host reach every machine it would power off? Results are those "
                     "the dashboard shows; a check changes nothing on the machines.", markup=False, classes="note")
        yield DataTable(id="machines-table", cursor_type="row", zebra_stripes=True)
        yield Static("", id="machines-detail", markup=False, classes="detail")
        with Horizontal(classes="buttons"):
            yield Button("Check now", id="check", variant="primary")
            yield Button("Check + pin new hosts", id="trust")
            yield Button("Set up a target", id="setup")

    def on_mount(self) -> None:
        self.query_one(DataTable).add_columns("#", "Machine", "Result", "Ping", "SSH", "Sudo", "Dry run", "Checked")
        self.set_interval(10, self._auto_refresh)

    def _auto_refresh(self) -> None:
        if self.admin.active_pane() is self:
            self.admin.spawn(self.reload)

    def _selected(self) -> str:
        table = self.query_one(DataTable)
        if table.row_count == 0:
            return ""
        return table.coordinate_to_cell_key(table.cursor_coordinate).row_key.value or ""

    async def reload(self) -> None:
        table = self.query_one(DataTable)
        try:
            cfg = await asyncio.to_thread(config.load_config)
        except config.ConfigError:
            table.clear()
            self.query_one("#machines-detail", Static).update("config.yaml is not valid; fix it in the Config tab.")
            return
        rows = await asyncio.to_thread(machines.readiness_rows, cfg)
        self._details = await asyncio.to_thread(machines.failure_details, cfg)
        keep = table.cursor_row
        table.clear()
        for key, cells in rows:
            table.add_row(*cells, key=key)
        if table.row_count:
            table.move_cursor(row=min(keep, table.row_count - 1))
        self._show_detail()

    def _show_detail(self) -> None:
        name = self._selected()
        lines = self._details.get(name) or []
        self.query_one("#machines-detail", Static).update(
            "\n".join(lines) if lines else (f"{name}: no failed step." if name else "No machines configured."))

    @on(DataTable.RowHighlighted)
    def _highlighted(self) -> None:
        self._show_detail()

    # ---------------------------------------------------------------- actions

    async def _run_check(self, *extra: str) -> None:
        if await asyncio.to_thread(machines.shutdown_in_progress):
            await self.admin.error("A shutdown run is in progress; a check would compete with it. Wait for it to end.")
            return
        self.notify("Checking every machine; this can take a minute ...")
        code, output = await self.admin.run_cli("check", *extra, timeout=900)
        audit("readiness check", exit=code, pinned_new_hosts=bool(extra))
        await self.reload()
        await self.admin.show("Readiness check", output or "(no output)", error=code != 0)

    async def do_check(self) -> None:
        await self._run_check()

    async def do_trust(self) -> None:
        ok, _ = await self.admin.confirm(
            "Pin new host keys",
            "Machines this host has not met before are trusted on first use: their SSH host key is stored in "
            "keys/known_hosts and checked from then on. Do this once, on a LAN you trust, for machines you just set up.",
            confirm="Check and pin")
        if ok:
            await self._run_check("--trust-new-hosts")

    async def do_setup(self) -> None:
        command = await asyncio.to_thread(machines.setup_target_command)
        if command is None:
            await self.admin.error("There is no SSH key yet (keys/ups_shutdown.pub). Run setup.sh or install.sh first.")
            return
        await self.admin.show(
            "Set up a target machine",
            "On the machine to be shut down, from a checkout of this repository, as root:\n\n" + command
            + "\n\nIt creates a locked-down account (default 'upsshutdown'; --user NAME changes it) that may run "
            "only the poweroff command, and trusts this host's key only from this host's address. Then add the "
            "machine to config.yaml (Config tab), and use Check + pin new hosts here.",
            copy_text=command)

    # ---------------------------------------------------------------- bindings and buttons

    def action_check(self) -> None:
        self.admin.spawn(self.do_check)

    def action_trust(self) -> None:
        self.admin.spawn(self.do_trust)

    def action_setup(self) -> None:
        self.admin.spawn(self.do_setup)

    @on(Button.Pressed)
    def _button(self, event: Button.Pressed) -> None:
        getattr(self, f"action_{event.button.id}")()

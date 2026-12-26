"""Service tab: state of the systemd units, start/stop/restart, installing them, updating, and the live journal."""

import asyncio
from typing import Optional

from textual import on
from textual.app import ComposeResult
from textual.binding import Binding
from textual.containers import Horizontal
from textual.widgets import Button, Checkbox, DataTable, Input, Select, Static
from textual.widgets.data_table import RowDoesNotExist

from ... import perms, settings, update
from .. import journal, service
from ..app import Pane
from ..journalview import JournalView
from ..logs import audit

REFRESH_S = 5


class ServicePane(Pane):
    TAB_ID = "service"
    TAB_TITLE = "6 Service"
    ACTIONS = {"service.start": "do_start", "service.stop": "do_stop", "service.restart": "do_restart",
               "service.live": "do_live", "service.older": "do_older", "service.install": "do_install", "service.update": "do_update"}
    BINDINGS = [
        Binding("u", "start", "Start"), Binding("p", "stop", "Stop"), Binding("e", "restart", "Restart"),
        Binding("i", "install", "Install/reinstall"), Binding("v", "update", "Update"),
        Binding("f", "live", "Live/pause"), Binding("o", "older", "Older"), Binding("slash", "filter", "Filter"),
    ]

    def __init__(self) -> None:
        super().__init__()
        self._journal: Optional[asyncio.subprocess.Process] = None
        self._journal_task: Optional[asyncio.Task] = None
        self._view: Optional[tuple] = None  # (unit, range) now loaded, so an unchanged choice reloads nothing
        self._switch_timer = None
        self._filter_timer = None
        self._loading = False
        self._filter_error = ""

    def compose(self) -> ComposeResult:
        yield Static("", id="service-note", markup=False, classes="note")
        yield DataTable(id="units", cursor_type="row", zebra_stripes=True)
        with Horizontal(classes="buttons"):
            yield Button("Start", id="start")
            yield Button("Stop", id="stop", variant="warning")
            yield Button("Restart", id="restart", variant="primary")
            yield Button("Install / reinstall services", id="install")
            yield Button("Update", id="update", variant="primary")
        with Horizontal(id="journal-filters"):
            yield Select(journal.RANGES, value=journal.DEFAULT_RANGE, allow_blank=False, compact=True, id="range")
            yield Select(journal.PRIORITIES, value="", allow_blank=False, compact=True, id="priority")
            yield Input(placeholder="Filter (press /)", compact=True, id="filter")
            yield Checkbox("Regex", compact=True, id="regex")
            yield Button("Live", id="live", compact=True)
        yield JournalView(id="journal")

    def on_mount(self) -> None:
        self.query_one(DataTable).add_columns("Unit", "Name", "State", "Enabled", "Since")
        self.set_interval(REFRESH_S, self._auto_refresh)

    def _auto_refresh(self) -> None:
        if self.admin.active_pane() is self:
            self.admin.spawn(self.reload)

    async def on_unmount(self) -> None:
        await self._stop_journal()

    def _selected_unit(self) -> Optional[str]:
        table = self.query_one(DataTable)
        if table.row_count == 0:
            return None
        return table.coordinate_to_cell_key(table.cursor_coordinate).row_key.value

    async def reload(self) -> None:
        note = self.query_one("#service-note", Static)
        table = self.query_one(DataTable)
        if not await asyncio.to_thread(service.available):
            table.clear()
            note.update("systemd is not available on this host.")
            return
        if not await asyncio.to_thread(service.units_installed):
            table.clear()
            note.update("The services are not installed for this directory. Press i to install them.")
            return
        note.update(f"Services of {settings.BASE_DIR}, running as {perms.service_user()}.")
        keep = self._selected_unit()
        rows = []
        for label, unit in service.unit_names():
            rows.append((label, unit, await asyncio.to_thread(service.unit_status, unit)))
        table.clear()
        for label, unit, status in rows:
            table.add_row(unit, label, status["active"], status["enabled"], status["since"], key=unit)
        if keep:
            try:
                table.move_cursor(row=table.get_row_index(keep))
            except RowDoesNotExist:
                pass

    # ---------------------------------------------------------------- actions

    async def _control(self, action: str) -> None:
        unit = self._selected_unit()
        if unit is None:
            await self.admin.show("No unit", "Select a unit first.")
            return
        if action != "start":
            ok, _ = await self.admin.confirm(f"{action.capitalize()} {unit}", f"Run systemctl {action} {unit}?",
                                             confirm=action.capitalize(), danger=action == "stop")
            if not ok:
                return
        code = await self.admin.run_systemctl(action, [unit])
        audit(f"service {action}", unit=unit, exit=code)
        await self.reload()
        if code != 0:
            await self.admin.error(f"systemctl {action} {unit} exited with status {code}.")

    async def do_start(self) -> None:
        await self._control("start")

    async def do_stop(self) -> None:
        await self._control("stop")

    async def do_restart(self) -> None:
        await self._control("restart")

    async def do_install(self) -> None:
        await self.admin.reinstall_units()
        await self.reload()

    async def do_update(self) -> None:
        try:
            info = await asyncio.to_thread(update.check)
        except update.UpdateError as exc:
            await self.admin.error(str(exc))
            return
        if not info["available"]:
            await self.admin.show("Update", f"Up to date: {info['version']} is the newest release ({info['latest']}).")
            return
        ok, _ = await self.admin.confirm(
            "Update", f"Install {info['latest']} (installed: {info['version']})? Both services are "
                      "stopped while the code is replaced, then started again; the code goes back to the previous "
                      "release if setup or the configuration check fails. It runs in the terminal.", confirm="Update")
        if not ok:
            return
        code = await self.admin.run_update()
        audit("update", to=info["latest"], exit=code)
        await self.reload()
        if code != 0:
            await self.admin.error(f"The update exited with status {code}; see the output above.")
            return
        await self.admin.show("Update", f"Updated to {info['latest']}. Quit and reopen the console to run the new "
                                        f"version (installed before: {settings.VERSION}).")

    async def _stop_journal(self) -> None:
        if self._journal_task is not None:
            self._journal_task.cancel()
            self._journal_task = None
        if self._journal is not None and self._journal.returncode is None:
            self._journal.terminate()
            await self._journal.wait()
        self._journal = None

    def _settings(self) -> dict:
        return {"since": self.query_one("#range", Select).value, "priority": self.query_one("#priority", Select).value,
                "pattern": self.query_one("#filter", Input).value.strip(),
                "regex": self.query_one("#regex", Checkbox).value}

    def _schedule_switch(self) -> None:
        """Load the journal of the selected unit shortly after the cursor settles; the wait also absorbs the cursor
        moves a table refresh makes."""
        if self._switch_timer is not None:
            self._switch_timer.stop()
        self._switch_timer = self.set_timer(0.15, lambda: self.admin.spawn(self._switch))

    def _schedule_filter(self) -> None:
        if self._filter_timer is not None:
            self._filter_timer.stop()
        self._filter_timer = self.set_timer(0.15, self._apply_filters)

    def _apply_filters(self) -> None:
        """Filter the lines already loaded; nothing is read from the journal again."""
        log = self.query_one("#journal", JournalView)
        opts = self._settings()
        self._filter_error = journal.regex_error(opts["pattern"]) if opts["regex"] else ""
        if not self._filter_error:
            log.set_filter(journal.pattern_regex(opts["pattern"], opts["regex"]),
                           int(opts["priority"]) if opts["priority"] else 7)
        self._show_counts()

    def _show_counts(self) -> None:
        log = self.query_one("#journal", JournalView)
        log.border_subtitle = (f"invalid regular expression: {self._filter_error}" if self._filter_error
                               else f"{log.shown} of {log.total} lines")

    def _title_journal(self) -> None:
        log = self.query_one("#journal", JournalView)
        unit = self._view[0] if self._view else ""
        if self._loading:
            state = f"loading... {log.total} lines"
        else:
            state = "LIVE" if log.live else "PAUSED (f or End: follow)"
        log.border_title = f"{unit} - {state}"

    async def _switch(self) -> None:
        unit = self._selected_unit()
        log = self.query_one("#journal", JournalView)
        if unit is None:
            await self._stop_journal()
            self._view = None
            log.reset()
            return
        view = (unit, self._settings()["since"])
        if view == self._view:
            return
        self._view = view
        await self._stop_journal()
        log.reset()
        log.live = True
        self._apply_filters()
        self._journal_task = asyncio.create_task(self._stream(journal.journal_command(unit, view[1])))

    async def _stream(self, command: list) -> None:
        log = self.query_one("#journal", JournalView)
        try:
            self._journal = await asyncio.create_subprocess_exec(
                *command, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.STDOUT, limit=1 << 22)
        except OSError as exc:
            log.add([journal.parse_entry(f"cannot run journalctl: {exc}")])
            return
        stream = self._journal.stdout
        if stream is None:
            return
        self._loading = True
        self._title_journal()
        pending = b""
        while True:
            try:  # the history arrives in a burst; a quiet moment means it is all here
                chunk = await asyncio.wait_for(stream.read(1 << 20), 0.5 if self._loading else None)
            except asyncio.TimeoutError:
                self._loading = False
                self._title_journal()
                continue
            if not chunk:
                break
            *lines, pending = (pending + chunk).split(b"\n")
            log.add([journal.parse_entry(line.decode("utf-8", "replace")) for line in lines if line.strip()])
            self._show_counts()
            if self._loading:
                self._title_journal()
            await asyncio.sleep(0)
        self._loading = False
        self._title_journal()

    def _set_live(self, live: bool) -> None:
        log = self.query_one("#journal", JournalView)
        log.live = live
        if live:
            log.scroll_end(animate=False)
        self._title_journal()

    async def do_live(self) -> None:
        self._set_live(not self.query_one("#journal", JournalView).live)

    async def do_older(self) -> None:
        """Look further back: the next longer range."""
        select = self.query_one("#range", Select)
        values = [value for _, value in journal.RANGES]
        index = values.index(select.value)
        if index + 1 < len(values):
            select.value = values[index + 1]
        else:
            self.notify(f"Already showing the longest range ({journal.RANGES[-1][0].lower()})")

    @on(DataTable.RowHighlighted, "#units")
    def _unit_highlighted(self) -> None:
        self._schedule_switch()

    @on(Select.Changed)
    def _select_changed(self, event: Select.Changed) -> None:
        if event.select.id == "range":
            self._schedule_switch()
        else:
            self._apply_filters()

    @on(Input.Changed, "#filter")
    def _filter_changed(self) -> None:
        self._schedule_filter()

    @on(Checkbox.Changed, "#regex")
    def _regex_changed(self) -> None:
        self._apply_filters()

    @on(Input.Submitted, "#filter")
    def _filter_submitted(self) -> None:
        self.query_one("#units", DataTable).focus()

    @on(JournalView.Moved)
    def _journal_moved(self, event: JournalView.Moved) -> None:
        self._set_live(event.live)

    # ---------------------------------------------------------------- bindings and buttons

    def action_start(self) -> None:
        self.admin.spawn(self.do_start)

    def action_stop(self) -> None:
        self.admin.spawn(self.do_stop)

    def action_restart(self) -> None:
        self.admin.spawn(self.do_restart)

    def action_install(self) -> None:
        self.admin.spawn(self.do_install)

    def action_update(self) -> None:
        self.admin.spawn(self.do_update)

    def action_live(self) -> None:
        self.admin.spawn(self.do_live)

    def action_older(self) -> None:
        self.admin.spawn(self.do_older)

    def action_filter(self) -> None:
        self.query_one("#filter", Input).focus()

    @on(Button.Pressed)
    def _button(self, event: Button.Pressed) -> None:
        getattr(self, f"action_{event.button.id}")()

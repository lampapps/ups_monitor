"""Status tab: the state of this install at a glance."""

import asyncio
from typing import Optional

from textual.app import ComposeResult
from textual.widgets import DataTable, Static

from ... import config
from .. import status
from ..app import Pane


class StatusPane(Pane):
    TAB_ID = "status"
    TAB_TITLE = "1 Status"

    def compose(self) -> ComposeResult:
        yield Static("The state of this install. It refreshes every few seconds.", markup=False, classes="note")
        yield DataTable(id="status-table", cursor_type="row", zebra_stripes=True)

    def on_mount(self) -> None:
        self.query_one(DataTable).add_columns("Item", "Value")
        self.set_interval(5, self._auto_refresh)

    def _auto_refresh(self) -> None:
        if self.admin.active_pane() is self:
            self.admin.spawn(self.reload)

    async def reload(self) -> None:
        cfg: Optional[config.Config] = None
        error = None
        try:
            cfg = await asyncio.to_thread(config.load_config, check_env=False)
        except config.ConfigError as exc:
            error = " ".join(str(exc).split())
        items = await asyncio.to_thread(status.rows, cfg, error)
        table = self.query_one(DataTable)
        keep = table.cursor_row
        table.clear()
        for item, value in items:
            table.add_row(item, value)
        if table.row_count:
            table.move_cursor(row=min(keep, table.row_count - 1))

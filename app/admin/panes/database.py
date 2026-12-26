"""Database tab: backups, restore, integrity, vacuum, migration, retention and reset."""

import asyncio
from datetime import datetime
from pathlib import Path

from textual import on
from textual.app import ComposeResult
from textual.binding import Binding
from textual.containers import Horizontal
from textual.widgets import Button, DataTable, Static

from ... import db, maintenance, settings
from .. import service
from ..app import Pane
from ..logs import audit
from ..util import db_state, format_bytes, run_db


class DatabasePane(Pane):
    TAB_ID = "database"
    TAB_TITLE = "4 Database"
    ACTIONS = {
        "initdb": "do_migrate", "backup": "do_backup", "restore": "do_restore", "vacuum": "do_vacuum",
        "check-db": "do_check", "reset": "do_reset", "retention": "do_retention",
    }
    BINDINGS = [
        Binding("b", "backup", "Backup"), Binding("o", "restore", "Restore"), Binding("c", "check", "Check"),
        Binding("v", "vacuum", "Vacuum"), Binding("m", "migrate", "Migrate"), Binding("n", "retention", "Retention now"),
        Binding("z", "reset", "Reset"),
    ]

    def __init__(self) -> None:
        super().__init__()
        self._integrity = "not checked"

    def compose(self) -> ComposeResult:
        yield Static("", id="db-info", markup=False, classes="detail")
        yield DataTable(id="db-tables", cursor_type="row", zebra_stripes=True)
        with Horizontal(classes="buttons"):
            yield Button("Backup", id="backup", variant="primary")
            yield Button("Restore", id="restore")
            yield Button("Check", id="check")
            yield Button("Vacuum", id="vacuum")
            yield Button("Migrate", id="migrate")
            yield Button("Retention now", id="retention")
            yield Button("Reset", id="reset", variant="error")

    def on_mount(self) -> None:
        self.query_one(DataTable).add_columns("Table", "Rows")

    async def reload(self) -> None:
        info = self.query_one("#db-info", Static)
        table = self.query_one(DataTable)
        table.clear()
        state = await asyncio.to_thread(db_state)
        lines = [f"Database: {settings.DB_PATH}"]
        if not state["exists"]:
            info.update("\n".join(lines + ["No database yet. Press m to create it."]))
            return
        if state["error"]:
            info.update("\n".join(lines + [f"Cannot read it: {state['error']}"]))
            return
        sizes = maintenance.file_sizes()
        backups = await asyncio.to_thread(maintenance.list_backups)
        lines.append(f"Schema version: {state['version']} (this code supports {state['supported']})")
        lines.append(f"Size: {format_bytes(sizes['db'])} + {format_bytes(sizes['wal'])} WAL")
        lines.append(f"Backups: {len(backups)} in {maintenance.backup_dir()}")
        lines.append(f"Integrity: {self._integrity}")
        if state["version"] != state["supported"]:
            lines.append("The schema does not match this code."
                         + (" Press m to migrate." if state["version"] < state["supported"]
                            else " It is newer than this code; update the application or restore a backup."))
        info.update("\n".join(lines))
        if state["version"] == state["supported"]:
            for name, rows in await asyncio.to_thread(run_db, maintenance.table_counts):
                table.add_row(name, f"{rows:,}")

    async def _require_current(self) -> bool:
        state = await asyncio.to_thread(db_state)
        if not state["exists"] or state["error"] or state["version"] != state["supported"]:
            await self.admin.error("The database is missing or its schema does not match this code. "
                                   "Use Migrate (m) or Restore first.")
            return False
        return True

    async def _require_stopped(self, what: str) -> bool:
        running = await asyncio.to_thread(service.active_units)
        if running:
            await self.admin.error(f"Stop the services first (Service tab): {what} replaces the database under "
                                   f"them. Running: {', '.join(running)}.")
            return False
        return True

    # ---------------------------------------------------------------- actions

    async def do_migrate(self) -> None:
        state = await asyncio.to_thread(db_state)
        if state["version"] is not None and state["version"] > state["supported"]:
            await self.admin.error(f"The database is at schema version {state['version']}, newer than this code "
                                   f"({state['supported']}). Update the application or restore a backup.")
            return
        version = await asyncio.to_thread(db.init_db)
        audit("database initialised", version=version)
        await self.reload()
        await self.admin.show("Database", f"Schema is at version {version}.")

    async def do_backup(self) -> None:
        if not await self._require_current():
            return
        stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
        default = maintenance.backup_dir() / f"{maintenance.BACKUP_PREFIX}{stamp}{maintenance.BUNDLE_SUFFIX}"
        fields = [{"key": "file", "label": "Write the backup to", "kind": "text", "value": str(default),
                   "help": "A .tar.gz bundle: database, config.yaml, .env and the SSH keys (so it holds secrets; "
                           "keep it private). A name ending in .db writes the database only."}]

        def submit(values: dict) -> Path:
            if not values["file"]:
                raise ValueError("enter a file name")
            path = Path(values["file"])
            return maintenance.create_backup(path, database_only=not maintenance.is_bundle(path))

        path = await self.admin.form("Back up", fields, submit, "Back up")
        if path:
            audit("backup taken", file=path)
            await self.reload()
            await self.admin.show("Backup written", f"{path}\n{format_bytes(path.stat().st_size)}")

    async def do_restore(self) -> None:
        if not await self._require_stopped("a restore"):
            return
        backups = await asyncio.to_thread(maintenance.list_backups)
        options = [(f"{p.name}   {format_bytes(p.stat().st_size)}   {datetime.fromtimestamp(p.stat().st_mtime):%Y-%m-%d %H:%M}",
                    str(p)) for p in backups]
        chosen = await self.admin.pick("Restore from which backup?", options, "Or enter the path of a backup file:")
        if not chosen:
            return
        files = False
        if maintenance.is_bundle(chosen):
            what = await self.admin.choose(
                "Restore from a bundle", f"{chosen}\nRestore everything (database, config.yaml, .env, SSH keys), or "
                "only the database?",
                [("Everything in the bundle", True), ("Database only", False), ("Cancel", None)])
            if what is None:
                return
            files = what
        ok, _ = await self.admin.confirm(
            "Restore",
            f"Replace the live {'database, config and keys' if files else 'database'} with {chosen}.\n\nThe current "
            "state is saved first as pre-restore-<time> in the backup directory (the newest 3 are kept).",
            confirm="Restore", danger=True, type_word="RESTORE")
        if not ok:
            return
        result = await asyncio.to_thread(maintenance.restore, Path(chosen), files)
        audit("backup restored", file=chosen, restored=",".join(result["restored"]))
        self._integrity = "not checked"
        await self.reload()
        saved = f"\nPrevious state saved as {result['safety']}" if result["safety"] else ""
        await self.admin.show("Restored", f"Restored {', '.join(result['restored'])} "
                                          f"(schema version {result['version']}).{saved}\n\nStart the services again "
                                          "from the Service tab.")

    async def do_check(self) -> None:
        if not await self._require_current():
            return
        problems = await asyncio.to_thread(run_db, maintenance.integrity_problems)
        self._integrity = "ok" if not problems else f"{len(problems)} problem(s)"
        await self.reload()
        if problems:
            await self.admin.show("Integrity check", "\n".join(problems[:50]), error=True)
        else:
            self.notify("Integrity check passed")

    async def do_vacuum(self) -> None:
        if not await self._require_current():
            return
        ok, _ = await self.admin.confirm("Vacuum", "Gives free pages back to the file and folds the write-ahead log "
                                         "in. Writers wait briefly while it runs.", confirm="Vacuum")
        if not ok:
            return
        sizes = await asyncio.to_thread(run_db, maintenance.vacuum)
        before = sizes["before"]["db"] + sizes["before"]["wal"]
        after = sizes["after"]["db"] + sizes["after"]["wal"]
        audit("database vacuumed", before=before, after=after)
        await self.reload()
        await self.admin.show("Vacuum", f"{format_bytes(before)} -> {format_bytes(after)}")

    async def do_retention(self) -> None:
        if not await self._require_current():
            return
        ok, _ = await self.admin.confirm(
            "Retention", "Roll raw samples up to one-minute rows and delete what is older than the retention "
            "settings in config.yaml (raw, rollups, events, shutdown runs).", confirm="Run now")
        if not ok:
            return
        code, output = await self.admin.run_cli("retention")
        audit("retention run", exit=code)
        await self.reload()
        await self.admin.show("Retention", output or "(no output)", error=code != 0)

    async def do_reset(self) -> None:
        if not await self._require_stopped("a reset"):
            return
        ok, _ = await self.admin.confirm(
            "Reset the database",
            "Deletes the database and ALL history (samples, events, shutdown runs, readiness results) and recreates "
            "it empty. config.yaml, .env and the keys are not touched. Take a backup first if you may want this back.",
            confirm="Reset everything", danger=True, type_word="RESET")
        if not ok:
            return
        version = await asyncio.to_thread(maintenance.reset_database)
        audit("database reset")
        self._integrity = "not checked"
        await self.reload()
        await self.admin.show("Reset", f"The database was recreated at schema version {version}.")

    # ---------------------------------------------------------------- bindings and buttons

    def action_backup(self) -> None:
        self.admin.spawn(self.do_backup)

    def action_restore(self) -> None:
        self.admin.spawn(self.do_restore)

    def action_check(self) -> None:
        self.admin.spawn(self.do_check)

    def action_vacuum(self) -> None:
        self.admin.spawn(self.do_vacuum)

    def action_migrate(self) -> None:
        self.admin.spawn(self.do_migrate)

    def action_retention(self) -> None:
        self.admin.spawn(self.do_retention)

    def action_reset(self) -> None:
        self.admin.spawn(self.do_reset)

    @on(Button.Pressed)
    def _button(self, event: Button.Pressed) -> None:
        getattr(self, f"action_{event.button.id}")()

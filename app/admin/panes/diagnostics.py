"""Diagnostics tab: read the UPS, send test messages, rehearse a shutdown and look up releases."""

import asyncio
from datetime import datetime

from textual import on
from textual.app import ComposeResult
from textual.binding import Binding
from textual.containers import Horizontal
from textual.widgets import Button, RichLog

from ..app import Pane
from ..logs import audit


class DiagnosticsPane(Pane):
    TAB_ID = "diagnostics"
    TAB_TITLE = "5 Diagnostics"
    ACTIONS = {
        "poll": "do_poll", "testmail": "do_testmail", "testkuma": "do_testkuma", "drill": "do_drill",
        "diagnostics.releases": "do_releases",
    }
    BINDINGS = [
        Binding("p", "poll", "Poll UPS"), Binding("m", "testmail", "Test mail"), Binding("k", "testkuma", "Test Kuma"),
        Binding("d", "drill", "Drill"), Binding("u", "releases", "Releases"), Binding("c", "clear", "Clear"),
    ]

    def compose(self) -> ComposeResult:
        with Horizontal(classes="buttons"):
            yield Button("Poll UPS", id="poll", variant="primary")
            yield Button("Test mail", id="testmail")
            yield Button("Test Kuma", id="testkuma")
            yield Button("Drill", id="drill", variant="warning")
            yield Button("Releases", id="releases")
            yield Button("Clear", id="clear")
        yield RichLog(id="output", wrap=True, markup=False, highlight=False)

    async def reload(self) -> None:
        return None

    def say(self, text: str = "") -> None:
        self.query_one(RichLog).write(text)

    async def _run(self, title: str, *args: str, as_service: bool = True, timeout: float = 300) -> int:
        self.say(f"\n=== {datetime.now():%H:%M:%S}  {title}")
        code, output = await self.admin.run_cli(*args, as_service=as_service, timeout=timeout)
        self.say(output or "(no output)")
        self.say("  ok" if code == 0 else f"  FAILED (exit {code})")
        audit(title, exit=code)
        return code

    # ---------------------------------------------------------------- actions

    async def do_poll(self) -> None:
        await self._run("poll", "poll")

    async def do_testmail(self) -> None:
        await self._run("test mail", "testmail")

    async def do_testkuma(self) -> None:
        await self._run("test Kuma push", "testkuma")

    async def do_drill(self) -> None:
        ok, _ = await self.admin.confirm(
            "Rehearse the shutdown",
            "Runs the whole shutdown sequence in forced dry-run mode: every step is simulated and nothing is powered "
            "off, but the notification emails are REALLY sent.", confirm="Run the drill")
        if ok:
            await self._run("drill", "drill", timeout=900)

    async def do_releases(self) -> None:
        await self._run("releases", "releases", as_service=False, timeout=60)

    def action_clear(self) -> None:
        self.query_one(RichLog).clear()

    # ---------------------------------------------------------------- bindings and buttons

    def action_poll(self) -> None:
        self.admin.spawn(self.do_poll)

    def action_testmail(self) -> None:
        self.admin.spawn(self.do_testmail)

    def action_testkuma(self) -> None:
        self.admin.spawn(self.do_testkuma)

    def action_drill(self) -> None:
        self.admin.spawn(self.do_drill)

    def action_releases(self) -> None:
        self.admin.spawn(self.do_releases)

    @on(Button.Pressed)
    def _button(self, event: Button.Pressed) -> None:
        getattr(self, f"action_{event.button.id}")()

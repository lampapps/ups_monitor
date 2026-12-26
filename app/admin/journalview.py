"""The journal view of the Service tab: a virtual list that draws only the lines on screen.

Lines are kept in memory, so changing the filter is a pass over them and loading a long history costs no more per line
than a list append. Lines are not wrapped; scroll sideways for long ones. Text can be selected with the mouse and copied with Ctrl+C.
"""

import re
from typing import Iterable, Optional

from textual import events
from textual.geometry import Size
from textual.message import Message
from textual.scroll_view import ScrollView
from textual.selection import Selection
from textual.strip import Strip

from . import journal

TRIM_BY = 5000
STAMP_WIDTH = 21


class JournalView(ScrollView, can_focus=True):
    """Journal lines with a text/severity filter. `live` means new lines scroll into view."""

    class Moved(Message):
        """The user scrolled or paged up (stop following) or pressed End (follow)."""

        def __init__(self, live: bool) -> None:
            super().__init__()
            self.live = live

    def __init__(self, **kwargs) -> None:
        super().__init__(**kwargs)
        self._all: list = []
        self._shown: list = []
        self._highlight: Optional["re.Pattern"] = None
        self._worst = 7
        self._width = 0
        self.live = True

    @property
    def total(self) -> int:
        return len(self._all)

    @property
    def shown(self) -> int:
        return len(self._shown)

    def reset(self) -> None:
        self._all, self._shown, self._width = [], [], 0
        self._sync()

    def add(self, entries: Iterable[dict]) -> None:
        """Append entries (oldest first); those that pass the filter are shown."""
        for entry in entries:
            self._all.append(entry)
            if journal.passes(entry, self._highlight, self._worst):
                self._shown.append(entry)
                self._width = max(self._width, len(entry["text"]) + STAMP_WIDTH)
        if len(self._all) > journal.MAX_LINES + TRIM_BY:
            del self._all[:TRIM_BY]
            self._rebuild()
        self._sync()

    def set_filter(self, highlight: Optional["re.Pattern"], worst: int) -> None:
        if highlight is self._highlight and worst == self._worst:
            return
        self._highlight, self._worst = highlight, worst
        self._rebuild()
        self._sync()

    def _rebuild(self) -> None:
        self._shown = [e for e in self._all if journal.passes(e, self._highlight, self._worst)]
        self._width = max((len(e["text"]) for e in self._shown), default=0) + STAMP_WIDTH

    def _sync(self) -> None:
        self.virtual_size = Size(self._width, len(self._shown))
        self.refresh()
        if self.live:
            self.call_after_refresh(self.scroll_end, animate=False)

    def get_selection(self, selection: Selection) -> Optional[tuple]:
        """The text under a mouse selection (select with the mouse, copy with Ctrl+C), one entry per line."""
        text = "\n".join(journal.render(entry).plain for entry in self._shown)
        return selection.extract(text), "\n"

    def selection_updated(self, selection: Optional[Selection]) -> None:
        self.refresh()

    def render_line(self, y: int) -> Strip:
        index = y + self.scroll_offset.y
        width = self.size.width
        if index >= len(self._shown):
            return Strip.blank(width, self.rich_style)
        line = journal.render(self._shown[index], self._highlight)
        selection = self.text_selection
        if selection is not None:
            span = selection.get_span(index)
            if span is not None:
                start, end = span
                line.stylize(self.screen.get_component_rich_style("screen--selection"), start, None if end == -1 else end)
        segments = list(line.render(self.app.console))
        strip = Strip(segments).apply_offsets(0, index).crop(self.scroll_offset.x, self.scroll_offset.x + width)
        return strip.extend_cell_length(width).apply_style(self.rich_style)

    def on_mouse_scroll_up(self) -> None:
        self.post_message(self.Moved(False))

    def on_key(self, event: events.Key) -> None:
        if event.key in ("up", "pageup", "home", "ctrl+home"):
            self.post_message(self.Moved(False))
        elif event.key in ("end", "ctrl+end"):
            self.post_message(self.Moved(True))

"""The console's tabs, in display order."""

from .database import DatabasePane
from .diagnostics import DiagnosticsPane
from .docs import DocsPane
from .files import FilesPane
from .machines import MachinesPane
from .service import ServicePane
from .status import StatusPane

PANES = [StatusPane, MachinesPane, FilesPane, DatabasePane, DiagnosticsPane, ServicePane, DocsPane]

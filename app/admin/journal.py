"""Reading a unit's journal for the Service tab: the command, parsing, filtering and colouring of lines.

No Textual imports, so it is easy to test. Journal text comes from agents and is untrusted: control characters and
every escape sequence except colours are removed, lines are capped, and the text is styled as `rich.Text` objects,
never parsed as markup.
"""

import datetime
import json
import re
from typing import Optional

from rich.text import Text

RANGES = (("Last hour", "-1h"), ("Last 24 hours", "-24h"), ("Last 7 days", "-7d"), ("Last 30 days", "-30d"))
DEFAULT_RANGE = "-24h"
PRIORITIES = (("All priorities", ""), ("Warnings and above", "4"), ("Errors only", "3"))
MAX_LINES = 50000
MAX_LINE_CHARS = 2000
FIELDS = "PRIORITY,MESSAGE"

_CONTROL = re.compile(r"[\x00-\x08\x0b-\x1a\x1c-\x1f\x7f]")
_STRAY_ESCAPE = re.compile(r"\x1b(?!\[[0-9;]*m)")  # keeps colour sequences only
_COLOUR = re.compile(r"\x1b\[[0-9;]*m")
_ERROR = re.compile(r"\b(CRITICAL|FATAL|ERROR|Traceback)\b|\bFailed\b|failed with result|status=[1-9]")
_WARNING = re.compile(r"\bWARN(ING)?\b")
_DEBUG = re.compile(r"\bDEBUG\b")
_OK = re.compile(r"Deactivated successfully|^Finished |\bsucceeded\b|\bcompleted?\b", re.IGNORECASE)
_SYSTEMD = re.compile(r"^(Starting|Started|Stopping|Stopped) ")

# Applied in order on top of the line colour; a later pattern wins where two overlap.
_TOKENS = (
    (re.compile(r"(?<![\w.])-?\d+(\.\d+)?(?![\w.])"), "bright_blue"),
    (re.compile(r"(?<![\w:])/[\w./@+-]{2,}"), "blue"),
    (re.compile(r"\b[A-Za-z_][\w.-]*(?==)"), "magenta"),
    (re.compile(r'"[^"\n]*"|\'[^\'\n]*\''), "green"),
    (re.compile(r"\b(INFO|NOTICE)\b"), "bold cyan"),
    (re.compile(r"\bDEBUG\b"), "dim"),
    (re.compile(r"\bWARN(ING)?\b"), "bold yellow"),
    (re.compile(r"\b(ERROR|CRITICAL|FATAL)\b"), "bold red"),
    (re.compile(r"\d{4}-\d\d-\d\d[ T]\d\d:\d\d:\d\d([,.]\d+)?"), "dim"),
)
_STATUS = re.compile(r'(?<=" )([1-5]\d\d)\b')


def journal_command(unit: str, since: str = DEFAULT_RANGE, follow: bool = True) -> list:
    """The journalctl command for one unit. Filtering happens in the console, on the lines already loaded."""
    command = ["journalctl", "-u", unit, "-o", "json", f"--output-fields={FIELDS}", "--no-pager",
               "--since", since, "-n", str(MAX_LINES)]
    if follow:
        command.append("-f")
    return command


def pattern_regex(pattern: str, regex: bool) -> Optional["re.Pattern"]:
    """The compiled, case-insensitive filter, or None when empty or not a valid expression."""
    if not pattern:
        return None
    try:
        return re.compile(pattern if regex else re.escape(pattern), re.IGNORECASE)
    except re.error:
        return None


def regex_error(pattern: str) -> str:
    """Why `pattern` is not a valid regular expression, or ''."""
    try:
        re.compile(pattern)
    except re.error as exc:
        return str(exc)
    return ""


def clean(text: str) -> str:
    """Untrusted text made safe for the terminal: capped, no control characters, only colour escapes kept."""
    if len(text) > MAX_LINE_CHARS:
        text = text[:MAX_LINE_CHARS - 1] + "\u2026"
    return _STRAY_ESCAPE.sub("", _CONTROL.sub("", text.replace("\t", "    ")))


def severity(message: str, priority: Optional[int]) -> int:
    """0 (emergency) to 7 (debug): the journal's priority, raised to error or warning when the program printed the
    level in its text (programs that log to stderr are all priority 6)."""
    if priority is not None and priority <= 4:
        return priority
    if _ERROR.search(message):
        return 3
    if _WARNING.search(message):
        return 4
    return 6 if priority is None else priority


def parse_entry(line: str) -> dict:
    """{'time', 'priority', 'severity', 'text' (no colour codes), 'raw' (with them), 'ansi'} from one line of
    journalctl output. A line that is not JSON (journalctl's own notices) becomes a plain entry with time 0."""
    try:
        raw = json.loads(line)
    except ValueError:
        raw = None
    if not isinstance(raw, dict):
        text = _COLOUR.sub("", clean(line))
        return {"time": 0.0, "priority": None, "severity": 6, "text": text, "raw": text, "ansi": False}
    message = raw.get("MESSAGE")
    if isinstance(message, list):  # binary payloads arrive as a byte array
        message = bytes(b for b in message if isinstance(b, int) and 0 <= b < 256).decode("utf-8", "replace")
    try:
        stamp = int(raw.get("__REALTIME_TIMESTAMP", 0)) / 1_000_000
    except (TypeError, ValueError):
        stamp = 0.0
    try:
        priority = int(raw["PRIORITY"])
    except (KeyError, TypeError, ValueError):
        priority = None
    message = clean(str(message or ""))
    text = _COLOUR.sub("", message)
    return {"time": stamp, "priority": priority, "severity": severity(text, priority), "text": text, "raw": message,
            "ansi": text != message}


def level_style(message: str, priority: Optional[int]) -> str:
    """The Rich style for a whole line: the journal's priority first, then the level word the program printed, then
    systemd's own start/finish wording."""
    level = severity(message, priority)
    if level <= 3:
        return "bold red" if priority is not None and priority <= 3 else "red"
    if level == 4:
        return "yellow"
    if _DEBUG.search(message):
        return "dim"
    if _OK.search(message):
        return "green"
    if _SYSTEMD.search(message):
        return "cyan"
    return ""


def render(entry: dict, highlight: Optional["re.Pattern"] = None) -> Text:
    """One entry as a coloured line: dim time, then the message. Colour codes the program printed are kept;
    otherwise the line gets its level colour and its numbers, paths, key=value pairs and quoted text are tinted.
    Filter matches are reversed."""
    if entry["ansi"]:
        body = Text.from_ansi(entry["raw"])
    else:
        text = entry["text"]
        body = Text(text, style=level_style(text, entry["priority"]))
        for pattern, style in _TOKENS:
            for match in pattern.finditer(text):
                body.stylize(style, match.start(), match.end())
        for match in _STATUS.finditer(text):
            code = int(match.group(1))
            body.stylize("green" if code < 400 else "yellow" if code < 500 else "bold red", match.start(), match.end())
    if highlight is not None:
        for match in highlight.finditer(entry["text"]):
            if match.end() > match.start():
                body.stylize("bold reverse", match.start(), match.end())
    if not entry["time"]:
        return body
    stamp = datetime.datetime.fromtimestamp(entry["time"]).strftime("%Y-%m-%d %H:%M:%S")
    line = Text(f"{stamp}  ", style="dim")
    line.append_text(body)
    return line


def passes(entry: dict, highlight: Optional["re.Pattern"], worst: int) -> bool:
    """Whether a loaded entry matches the filter text and is at least as severe as `worst` (a priority number)."""
    return entry["severity"] <= worst and (highlight is None or highlight.search(entry["text"]) is not None)

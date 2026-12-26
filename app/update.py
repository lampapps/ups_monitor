"""Updating this install from its git repository. Releases are tags named vMAJOR.MINOR.PATCH; an install always
sits at one of them (a detached HEAD), so an update never moves a branch. It runs as root, in the root-owned tree,
and a failure after the checkout puts the previous code back."""

import json
import logging
import os
import re
import subprocess
from pathlib import Path
from typing import Callable, Optional

from . import perms, settings

logger = logging.getLogger(__name__)

CODE_DIR = Path(__file__).resolve().parent.parent
VERSION_PATTERN = re.compile(r"^v?(\d+)\.(\d+)\.(\d+)$")
GIT_TIMEOUT_S = 120
SETUP_TIMEOUT_S = 1800
SEEN_TAGS_FILE = "seen_tags.json"


class UpdateError(Exception):
    """Something prevents or failed an update; the message says what to do."""


def parse_version(text: str) -> Optional[tuple]:
    """(major, minor, patch) of '0.8.0' or 'v0.8.0', else None."""
    match = VERSION_PATTERN.match(text or "")
    return tuple(int(part) for part in match.groups()) if match else None


def git_env() -> dict:
    return {**os.environ, "GIT_TERMINAL_PROMPT": "0"}  # a credential prompt would hang a service or the console


def _git(*args: str, timeout: int = GIT_TIMEOUT_S) -> str:
    try:
        result = subprocess.run(["git", "-C", str(CODE_DIR), *args], capture_output=True, text=True,
                                timeout=timeout, check=False, env=git_env())
    except FileNotFoundError as exc:
        raise UpdateError("git is not installed") from exc
    except subprocess.TimeoutExpired as exc:
        raise UpdateError(f"git {args[0]} timed out") from exc
    except OSError as exc:
        raise UpdateError(f"git {args[0]} could not run: {exc}") from exc
    if result.returncode != 0:
        raise UpdateError(f"git {args[0]} failed: {(result.stderr or result.stdout).strip()}")
    return result.stdout.strip()


def _git_or_empty(*args: str) -> str:
    try:
        return _git(*args)
    except UpdateError:
        return ""


def tags_from_listing(listing: str) -> list:
    """The release tags in `git ls-remote --tags --refs` output, oldest first (only exact vMAJOR.MINOR.PATCH)."""
    names = [line.rpartition("refs/tags/")[2] for line in listing.splitlines()]
    return sorted((name for name in names if name.startswith("v") and parse_version(name)), key=parse_version)


def release_tags(timeout: int = GIT_TIMEOUT_S) -> list:
    return tags_from_listing(_git("ls-remote", "--tags", "--refs", "origin", "v*", timeout=timeout))


def latest_tag(timeout: int = GIT_TIMEOUT_S) -> str:
    tags = release_tags(timeout)
    if not tags:
        raise UpdateError("the repository has no release tags (vMAJOR.MINOR.PATCH)")
    return tags[-1]


def describe() -> dict:
    """{version, commit, tag, branch, dirty} of this install."""
    if not (CODE_DIR / ".git").exists():
        raise UpdateError(f"{CODE_DIR} is not a git clone, so it cannot update itself")
    return {
        "version": settings.VERSION,
        "commit": _git("rev-parse", "HEAD"),
        "tag": _git_or_empty("describe", "--tags", "--exact-match"),
        "branch": _git_or_empty("symbolic-ref", "-q", "--short", "HEAD"),
        "dirty": bool(_git("status", "--porcelain", "--untracked-files=no")),
    }


def check(timeout: int = GIT_TIMEOUT_S) -> dict:
    """describe() plus {latest, available}; asks origin, so it needs the network."""
    here = describe()
    latest = latest_tag(timeout)
    current, newest = parse_version(here["version"]), parse_version(latest)
    here["latest"] = latest
    here["available"] = bool(newest and (current is None or newest > current))
    return here


def deploy_changed(old: str, new: str = "HEAD") -> bool:
    """True when files under deploy/ differ between two commits, so the systemd units and command need reinstalling."""
    return bool(_git("diff", "--name-only", old, new, "--", "deploy"))


def _refresh(say: Callable[[str], None]) -> None:
    """Dependencies, missing config files, the database schema and the config check, by the first install's script
    (which also puts file ownership right)."""
    say("Refreshing the virtual environment, preparing the database and checking the configuration ...")
    try:
        result = subprocess.run([str(CODE_DIR / "setup.sh"), "--quiet"], cwd=CODE_DIR, capture_output=True,
                                text=True, timeout=SETUP_TIMEOUT_S, check=False)
    except (OSError, subprocess.SubprocessError) as exc:
        raise UpdateError(f"setup.sh could not run: {exc}") from exc
    if result.returncode != 0:
        tail = "\n".join(((result.stderr or "") + (result.stdout or "")).strip().splitlines()[-15:])
        raise UpdateError(f"setup.sh failed:\n{tail}")


def _seen_tags_path() -> Path:
    return settings.DATA_DIR / SEEN_TAGS_FILE


def _load_seen_tags() -> dict:
    try:
        data = json.loads(_seen_tags_path().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def _remember_tag(tag: str, commit: str) -> None:
    seen = _load_seen_tags()
    seen[tag] = commit
    try:
        settings.DATA_DIR.mkdir(parents=True, exist_ok=True)
        _seen_tags_path().write_text(json.dumps(seen, indent=1, sort_keys=True), encoding="utf-8")
    except OSError as exc:
        logger.warning("could not record the commit of %s: %s", tag, exc)


def apply(target: Optional[str] = None, force: bool = False, say: Callable[[str], None] = print) -> Optional[str]:
    """Move to `target` (default: the newest release). Returns the previous commit, or None when already there.
    A failure after the checkout goes back to the previous commit before raising. A tag that now points at another
    commit than the one installed from it before is refused (a release tag must never move)."""
    here = describe()
    if here["dirty"]:
        raise UpdateError("tracked files have local changes (see `git status`); commit, revert or stash them first")
    if here["branch"] and not force:
        raise UpdateError(f"this clone is on branch '{here['branch']}', which looks like a development copy; "
                          "installs follow release tags. Use --force to switch it to a release anyway")
    if here["tag"] and here["tag"] not in _load_seen_tags():
        _remember_tag(here["tag"], here["commit"])
    say("Fetching releases ...")
    _git("fetch", "--tags", "--quiet", "origin")  # without --force: git refuses to move a tag it already has
    tag = target or latest_tag()
    if not tag.startswith("v") or not parse_version(tag):
        raise UpdateError(f"'{tag}' is not a release tag (vMAJOR.MINOR.PATCH)")
    try:
        new = _git("rev-parse", "--verify", "--quiet", f"refs/tags/{tag}^{{commit}}")
    except UpdateError as exc:
        raise UpdateError(f"release {tag} does not exist") from exc
    seen = _load_seen_tags().get(tag)
    if seen and seen != new:
        raise UpdateError(f"release {tag} now points at {new[:8]} but was {seen[:8]} when it was seen before; "
                          "a release tag must not move, so it is not installed")
    old = here["commit"]
    if new == old:
        say(f"Already at {tag}.")
        return None
    log = _git_or_empty("log", "--oneline", f"{old}..{new}")
    say(f"Updating {settings.VERSION} -> {tag}" + (":" if log else " (older than the installed version)"))
    if log:
        say(log)
    _git("checkout", "--detach", "--quiet", new)
    try:
        _refresh(say)
    except UpdateError as exc:
        say(f"Update failed, going back to {old[:8]}: {exc}")
        _git("checkout", "--detach", "--quiet", old)
        try:
            _refresh(say)
        except UpdateError as again:
            say(f"warning: could not refresh the previous version either: {again}")
        raise UpdateError("the update was undone; nothing changed") from exc
    _remember_tag(tag, new)
    perms.fix_permissions()
    say(f"Now at {tag}.")
    return old

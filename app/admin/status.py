"""What the Status tab shows (no Textual imports, so it is easy to test)."""

import sqlite3
import time
from datetime import datetime
from typing import Optional

from .. import config, maintenance, perms, settings
from ..web import queries
from . import checks, service
from .util import ago, db_state, format_bytes, run_db

# How many polls may be missed before the monitor is called silent.
SILENT_AFTER_POLLS = 3


def _database_facts(conn: sqlite3.Connection, cfg: config.Config) -> dict:
    sample = queries.latest_sample(conn)
    poll = queries.last_poll(conn)
    runs = queries.shutdown_runs(conn, 1)
    readiness = queries.readiness_view(conn, cfg.shutdown, int(time.time()), monitor_alive=True)
    return {"sample": sample, "poll": poll, "run": runs[0] if runs else None, "targets": readiness["targets"],
            "events": queries.events_total(conn)}


def _poll_text(poll: Optional[dict], cfg: config.Config, now: float) -> str:
    if poll is None:
        return "no poll recorded yet"
    silent = now - poll["ts"] > max(SILENT_AFTER_POLLS * cfg.ups.poll_interval_s, 30)
    state = "ok" if poll["ok"] else f"failed ({poll['error_kind'] or 'error'})"
    return f"{state}, {ago(poll['ts'], now)}" + ("; the monitor looks silent" if silent else "")


def _unit_text(unit: str) -> str:
    if not service.available():
        return "systemd is not available on this host"
    if not service.units_installed():
        return "not installed"
    status = service.unit_status(unit)
    return f"{status['active']}, {status['enabled']}"


def rows(cfg: Optional[config.Config], load_error: Optional[str] = None, now: Optional[float] = None) -> list:
    """[(item, value)] describing this install: version, config, UPS, machines, shutdowns, database, services."""
    now = time.time() if now is None else now
    state = db_state()
    facts: Optional[dict] = None
    if cfg is not None and state["exists"] and not state["error"] and state["version"] == state["supported"]:
        try:
            facts = run_db(_database_facts, cfg)
        except sqlite3.Error:
            facts = None
    items = [("Version", settings.VERSION), ("Install", str(settings.BASE_DIR)),
             ("Service account", perms.service_user())]
    if cfg is None:
        items.append(("Config", f"INVALID: {load_error}" if load_error else "not loaded"))
    else:
        mode = "DRY RUN (nothing is powered off)" if cfg.shutdown.dry_run else "LIVE (machines will be powered off)"
        items.append(("Config", f"valid; shutdown {'enabled' if cfg.shutdown.enabled else 'disabled'}, {mode}"))
        items.append(("UPS", f"{cfg.ups.name} at {cfg.ups.host}:{cfg.ups.port}"))
    if facts:
        sample, poll = facts["sample"], facts["poll"]
        if sample:
            when = datetime.fromtimestamp(sample["ts"]).strftime("%Y-%m-%d %H:%M:%S")
            charge, runtime = sample["battery_charge"], sample["battery_runtime"]
            detail = ", ".join(part for part in (
                f"charge {charge:.0f}%" if charge is not None else "",
                f"runtime {runtime // 60} min" if runtime is not None else "",
                f"load {sample['load_pct']:.0f}%" if sample["load_pct"] is not None else "") if part)
            items.append(("UPS state", f"{sample['status']}" + (f" ({detail})" if detail else "")))
            items.append(("Last sample", f"{when} ({ago(sample['ts'], now)})"))
        else:
            items.append(("UPS state", "no samples yet"))
        items.append(("Last poll", _poll_text(poll, cfg, now)))
        targets = facts["targets"]
        counts: dict = {}
        for target in targets:
            counts[target["overall"]] = counts.get(target["overall"], 0) + 1
        items.append(("Machines", ", ".join(f"{n} {name}" for name, n in sorted(counts.items())) or "none configured"))
        bad = [t["name"] for t in targets if t["overall"] == "attention"]
        if bad:
            items.append(("Needs attention", ", ".join(bad)))
        run = facts["run"]
        if run:
            kind = "dry run" if run["dry_run"] else "live"
            items.append(("Last shutdown run", f"{run['state']}, {kind}, {ago(run['started_ts'], now)}: {run['reason']}"))
        else:
            items.append(("Last shutdown run", "none"))
    if not state["exists"]:
        items.append(("Database", f"{settings.DB_PATH} does not exist yet (Database tab: create it)"))
    elif state["error"]:
        items.append(("Database", f"unreadable: {state['error']}"))
    else:
        sizes = maintenance.file_sizes()
        note = "" if state["version"] == state["supported"] else f" (this code expects {state['supported']}; migrate it)"
        items.append(("Database", f"schema {state['version']}{note}, {format_bytes(sizes['db'] + sizes['wal'])}"
                      + (f", {facts['events']} events" if facts else "")))
    for label, unit in service.unit_names():
        items.append((label, _unit_text(unit)))
    problems = [f"{entry['label']}: {result['message']}" for entry in checks.managed_files()
                for result in [checks.check_file(entry)] if result["state"] in ("warn", "error", "missing")]
    items.append(("Files", "; ".join(problems) if problems else "config.yaml and .env are fine"))
    return items

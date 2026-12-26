# Operations

Day-to-day work is in the [admin console](admin-console.md): `sudo ups-monitor`.

## The services

`ups-monitor.service` is the daemon (polling, alerts, shutdown, retention, Kuma heartbeat); `ups-web.service` is the
read-only dashboard. Stopping `ups-web` only removes the dashboard; stopping `ups-monitor` means the UPS is no longer
watched and no shutdown can happen.

The **Service** tab shows both units and does start (`u`), stop (`p`), restart (`e`), install or reinstall (`i`) and
update (`v`), with the journal below it (`f` live/pause, `o` older, `/` filter). The same with `systemctl`:

```bash
systemctl status ups-monitor ups-web             # state of both services
sudo systemctl restart ups-monitor ups-web       # e.g. after editing config.yaml or .env
sudo systemctl stop ups-monitor                  # (same for start, ups-web)
sudo systemctl enable ups-monitor ups-web        # start at boot (install.sh already does this); disable to undo
systemctl is-active ups-monitor ups-web          # active/inactive, for scripts
sudo systemctl reset-failed ups-monitor          # clear a failed state after fixing the cause
```

Logs: `journalctl -u ups-monitor -f` and `journalctl -u ups-web`. Console actions are logged as `ups-admin`.

## Commands

`ups-monitor` with no argument opens the console; `ups-monitor COMMAND` runs `python -m app COMMAND` as root (it re-runs
itself through sudo). In a development copy use `.venv/bin/python -m app COMMAND`.

| Command | Does | Console |
|---|---|---|
| `admin` (default) | the console | - |
| `config` | validate `config.yaml` and the `.env` variables it needs | Config `v` |
| `initdb` | create or upgrade the database schema | Database |
| `poll` | read the UPS once and print every variable; stores nothing | Diagnostics |
| `check [--trust-new-hosts]` | readiness check of every machine; powers nothing off | Machines |
| `drill` | rehearse the shutdown as a dry run (real emails) | Diagnostics |
| `testmail`, `testkuma` | send one test message | Diagnostics |
| `retention` | roll up and purge old data once now | Database |
| `backup`, `restore`, `check-db`, `vacuum`, `reset` | see [backup.md](backup.md) | Database |
| `update`, `releases` | see [updating.md](updating.md) | Service / Diagnostics |
| `monitor`, `web [--dev]` | run the daemon / the dashboard (what the units run) | Service |

## Data

`data/ups.db` is SQLite (WAL). Retention is set in `config.yaml` ([configuration.md](configuration.md)); the monitor
purges hourly and returns freed space to the filesystem. Back it up with `ups-monitor backup`.

## The dashboard

Read-only, no login, for the LAN: the UPS's live values, the shutdown policy, the readiness panel, history charts, the
shutdown history and the events. Light and dark theme are its only setting. It works without internet (all JS and CSS are local).

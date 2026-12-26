# Configuration

Two files in the install directory, both edited in the console's **Config** tab (`e`; the editor is `$VISUAL`,
`$EDITOR`, then `nano`/`vim`/`vi`). An edit is validated before it is kept; the tab then offers to restart the services,
which read the files only at start. `v` validates everything. Both files are root-owned and readable by the service account.

- `config.yaml`: every tunable. Unknown keys are rejected, so a typo is caught instead of ignored.
- `.env`: secrets only. `config.yaml` names the variables (`smtp.username_env`, `smtp.password_env`,
  `kuma.push_url_env`); the values live here. Never commit it.

`config.example.yaml` (copied on first install) is the annotated reference; the defaults below apply when a key is omitted.

## `ups`

| Key | Default | |
|---|---|---|
| `host` | required | NUT server address |
| `port`, `name` | 3493, `ups1` | NUT port and UPS name |
| `tls` | true | STARTTLS with the UPS's self-signed certificate |
| `connect_timeout_s`, `retries` | 5, 1 | extra immediate attempts after a timeout before the poll counts as a gap |
| `poll_interval_s` | 5 | seconds between polls |
| `poll_interval_on_battery_s` | 1 | faster polling while on battery |

The UPS's NUT server allows only a few clients, so the monitor holds one short connection per poll and never more.
A refused connection is treated like any failed poll: a gap, never a shutdown trigger.

## `shutdown`

| Key | Default | |
|---|---|---|
| `enabled` | true | master switch for the shutdown sequence |
| `dry_run` | true | log and email what would happen, run nothing; keep true until [shutdown.md](shutdown.md) says otherwise |
| `runtime_threshold_minutes` | 10 | shut down when on battery and the estimated runtime is at or below this |
| `consecutive_polls` | 3 | good polls in a row required before triggering |
| `shutdown_self` | true | this host is always shut down last |
| `preflight_interval_hours` | 24 | automatic readiness check of every machine; 0 disables |
| `machines` | none | the shutdown order is the list order |

Each machine: `name` (unique), `host`, `user` (the account made by `setup-target.sh`, normally `upsshutdown`), `port`
(22), `wait_for_down_s` (120: how long to wait for it to stop answering ping before moving on) and an optional
`command` that replaces `sudo -n /usr/bin/systemctl poweroff`.

## `smtp`

`enabled`, `host`, `port` (587), `security` (`starttls`, `ssl` or `none`), `sender`, `recipients`, `username_env`,
`password_env`, `timeout_s`. When enabled, `host`, `sender` and `recipients` are required.
`smtp.events` turns each message on or off (`true` = send):

`on_battery`, `power_restored`, `low_battery`, `replace_battery`, `overload`, `self_test_ok` (off), `self_test_failed`,
`ups_unreachable`, `ups_recovered`, `shutdown_started`, `shutdown_step_ok` (off), `shutdown_step_failed`,
`shutdown_completed`, `shutdown_aborted`, `shutdown_interrupted`, `preflight_failed`, `preflight_ok`,
`monitor_started` (off), `monitor_stopped` (off), `conn_refused` (off), `retention_failed`.

Test with the Diagnostics tab (*Test mail*, `ups-monitor testmail`).

## `kuma`

`enabled`, `push_url_env` (default `KUMA_PUSH_URL`), `interval_s` (60). In Uptime Kuma add a Push monitor with a
heartbeat interval above `interval_s`; put its full push URL in `.env`. Test: *Test Kuma* / `ups-monitor testkuma`.
Optionally add an HTTP monitor for `http://<pi>:8080/healthz` (200 while the monitor is polling).

## `web`

`host` (0.0.0.0) and `port` (8080). The dashboard is read-only, has no login and is meant for the LAN. Light and dark
theme are the only thing it lets you change.

## `retention`

| Key | Default | Kept for |
|---|---|---|
| `raw_days` | 30 | raw samples |
| `rollup_days` | 365 | 1-minute averages |
| `events_days` | 365 | events (outages, alerts) |
| `shutdown_days` | 365 | shutdown history |

The monitor rolls up and purges hourly; *Retention now* in the Database tab runs it once immediately.

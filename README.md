# ups_monitor

A Raspberry Pi service that watches a UniFi UPS Tower over NUT and shuts down the other machines on the LAN over SSH
(then itself) when the UPS is on battery and the estimated runtime falls to a configured number of minutes.

- Polls the UPS and keeps its history in SQLite; a **read-only** web dashboard shows live values, charts, events and
  the shutdown history.
- Emails alerts, and reports to Uptime Kuma.
- Verifies, daily and on demand, that every machine can really be shut down (ping, SSH, sudo, poweroff dry-run).
- Everything you do (edit the config, check machines, back up, update, manage the services) is in a terminal **admin
  console**: `sudo ups-monitor`. The dashboard has no buttons.

Two services run as an unprivileged account: `ups-monitor` (polling, alerts, shutdown) and `ups-web` (the dashboard on
port 8080). The code and configuration belong to root, so the services cannot change them.

## Quick start

On the Pi, as root:

```bash
curl -fsSL https://raw.githubusercontent.com/lampapps/ups_monitor/main/deploy/bootstrap.sh -o bootstrap.sh
sudo bash bootstrap.sh
sudo ups-monitor
```

In the console:

1. **Config** tab: set the UPS address, the machines to shut down (in order), email and `.env` secrets. Keep
   `shutdown.dry_run: true` for now.
2. **Diagnostics** tab: poll the UPS, test mail, test Kuma.
3. **Machines** tab: *Set up a target* shows the command to run on each machine; then *Check + pin new hosts* and
   *Check now* must show every machine OK.
4. **Service** tab: install the services (this also starts them). The dashboard is at `http://<pi>:8080/`.
5. Rehearse with the drill, then set `dry_run: false`. See [docs/shutdown.md](docs/shutdown.md).

## The `ups-monitor` command

`ups-monitor` is installed in `/usr/local/bin`. With no argument it opens the console; with an argument it runs that
command as root:

```bash
ups-monitor                 # the admin console
ups-monitor check           # readiness check of every machine (--trust-new-hosts pins new SSH host keys)
ups-monitor backup          # database, config, .env and keys in one bundle
ups-monitor update          # install the newest release
ups-monitor --help          # every command
```

## Documentation

| | |
|---|---|
| [Installing](docs/install.md) | bootstrap, ownership, development copy |
| [Admin console](docs/admin-console.md) | the tabs and their keys |
| [Configuration](docs/configuration.md) | `config.yaml` and `.env` reference |
| [Target machines](docs/targets.md) | preparing a machine to be shut down |
| [Shutdown](docs/shutdown.md) | how it works, readiness, the drill, going live |
| [Operations](docs/operations.md) | services, logs, every command, data |
| [Backup and restore](docs/backup.md) | |
| [Updating](docs/updating.md) | releases and how an update works |

The same files are readable in the console's Docs tab.

## Development

```bash
./setup.sh --dev                 # venv, dependencies, config and .env from the examples, SSH key, database
.venv/bin/python -m pytest -q
.venv/bin/python -m app admin    # the console, without sudo
```

Never run a real poweroff while developing: the tests block all process launches and the drill forces dry run.

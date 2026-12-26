# Installing

## One command

On the Pi, as root (needs `git` and Python 3.11+; the script lists any missing apt packages):

```bash
curl -fsSL https://raw.githubusercontent.com/lampapps/ups_monitor/main/deploy/bootstrap.sh -o bootstrap.sh
sudo bash bootstrap.sh            # --dry-run first to see what it will do
```

It creates the system account `ups-monitor` (no login, no password), clones the repository to `/opt/ups-monitor` at the
newest release tag, builds the virtual environment, creates `config.yaml`, `.env`, the SSH key and the database, and
installs the command `/usr/local/bin/ups-monitor`. It does **not** start the services. Options: `--user`, `--dir`,
`--name`, `--ref TAG`, `--yes`, `--no-deps`, `--install-units`, `--import-from DIR`, `--python CMD`, `--dry-run`.

Then:

1. `sudo ups-monitor` → **Config** tab: edit `config.yaml` (machines, thresholds, smtp) and `.env` (secrets). Keep
   `shutdown.dry_run: true`.
2. **Diagnostics**: test mail, test Kuma, poll the UPS.
3. Prepare each target (**Machines → Set up a target**, see the README), then **Check + pin new hosts**, then **Check now**.
4. **Service** tab → install the units (or `sudo /opt/ups-monitor/deploy/install.sh`), then start them.

## Ownership

| Path | Owner | Services may |
|---|---|---|
| code, `.venv`, `config.yaml`, `.env` | root | read |
| `data/` (database, backups), `keys/` | `ups-monitor` | write |

The service holds the key that powers off the other machines, and the dashboard is an unauthenticated LAN web app, so
the services cannot change their own code or configuration.

## Moving an existing install

For a clone that ran as your own user (for example `~/ups_monitor`):

```bash
sudo systemctl stop ups-monitor ups-web           # the old services
sudo bash bootstrap.sh --import-from /home/you/ups_monitor
sudo /opt/ups-monitor/deploy/install.sh --take-over   # replaces the old units and rewrites /etc/sudoers.d/ups-monitor
```

`--import-from` copies `config.yaml`, `.env`, `keys/` and `data/` (nothing is changed in the old directory). Because the
SSH key is kept, the target machines need no change. Run **Machines → Check now** afterwards, then delete the old clone.

## Development copy

`./setup.sh --dev` as your own user, as before; `python -m app admin` opens the console there.
`deploy/install.sh --render-only DIR` writes the unit files to `DIR` without installing anything.

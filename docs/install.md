# Installing

## One command

On the Pi, as root (needs `git` and Python 3.11+; the script lists any missing apt packages):

```bash
curl -fsSL https://raw.githubusercontent.com/lampapps/ups_monitor/main/deploy/bootstrap.sh -o bootstrap.sh
sudo bash bootstrap.sh            # --dry-run first to see what it will do
```

It creates the system account `ups-monitor` (no login, no password), clones the repository to `/opt/ups-monitor` at the
newest release tag, builds the virtual environment, creates `config.yaml`, `.env`, the SSH key and the database, and
installs the command `/usr/local/bin/ups-monitor`. It does **not** start the services.

| Option | Meaning |
|---|---|
| `--user NAME` | service account (default `ups-monitor`) |
| `--dir DIR` | install directory (default `/opt/ups-monitor`) |
| `--name NAME` | name of the command in `/usr/local/bin` |
| `--ref TAG` | install this release or branch instead of the newest release |
| `--install-units` | also install and start the systemd units |
| `--yes`, `--no-deps`, `--python CMD`, `--dry-run` | no questions; skip apt; choose the interpreter; show the steps only |

## First configuration

1. `sudo ups-monitor` → **Config** tab: edit `config.yaml` (UPS address, machines, thresholds, smtp) and `.env`
   (secrets); see [configuration.md](configuration.md). Keep `shutdown.dry_run: true`.
2. **Diagnostics** tab: poll the UPS, test mail, test Kuma.
3. **Machines** tab: prepare each target ([targets.md](targets.md)), then *Check + pin new hosts*, then *Check now*.
4. **Service** tab: install the units (`i`); this enables and starts them. Equivalent: `sudo /opt/ups-monitor/deploy/install.sh`
   (`--no-start` to only enable).
5. Open `http://<pi>:8080/` (`web.host` / `web.port`).
6. Rehearse and go live: [shutdown.md](shutdown.md).

## Ownership

| Path | Owner | The services may |
|---|---|---|
| code, `.venv`, `config.yaml`, `.env` | root | read |
| `data/` (database, backups), `keys/` | `ups-monitor` | write |

The service holds the key that powers off the other machines, and the dashboard is an unauthenticated LAN web app, so
the services cannot change their own code or configuration. The console runs as root and puts ownership right after
every action. Updates and backups of the whole install are covered in [updating.md](updating.md) and [backup.md](backup.md).

## What `install.sh` does

`deploy/install.sh` (run by the Service tab, and by `bootstrap.sh --install-units`) installs `ups-monitor.service` and
`ups-web.service`, the sudoers file `/etc/sudoers.d/ups-monitor` (lets the service account run only this host's own
poweroff, and its dry-run), and the wrapper command. It is safe to re-run; the account of the installed units is kept
unless `--user` says otherwise. It refuses to replace the units of another install on the same host (for example a
development clone) unless you pass `--take-over`. `--render-only DIR` writes the files to `DIR` without installing.

## Development copy

As your own user, in a clone:

```bash
./setup.sh --dev                 # venv, dependencies incl. pytest, config.yaml and .env from the examples, SSH key, empty database
.venv/bin/python -m pytest -q
.venv/bin/python -m app admin    # the console, without sudo (the copy is yours)
.venv/bin/python -m app web --dev  # the dashboard on Flask's dev server
```

`setup.sh` is safe to re-run and never overwrites existing files. It checks prerequisites (Python 3.11+,
`python3-venv`, `openssh-client`, `iputils-ping`), creates `.venv`, `data/`, `keys/`, the config files and the SSH key,
adds the private files to `.gitignore`, and creates the database. Every installation makes its own SSH key; do not
copy the dev key to production. Never run a real poweroff while developing: the tests block all process launches and
the drill forces dry run.

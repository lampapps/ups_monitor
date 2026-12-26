# Admin console

`sudo ups-monitor` (or `ups-monitor` — it re-runs itself through sudo) opens a terminal console for everything an
operator does. The web dashboard is read-only; the console is the only place to change or trigger anything.

`ups-monitor COMMAND` runs the matching `python -m app COMMAND` as root, so every console action also has a command.
Keys: `1`–`7` switch tabs, `r` refreshes, `q` quits.

| Tab | What it does |
|---|---|
| 1 Status | Version, install and service account, config validity, UPS state, last sample, machines by readiness, last shutdown run, database, unit states. Refreshes every 5 s. |
| 2 Machines | Shutdown readiness per machine (the same results as the dashboard). **Check now** (`c`) runs `check` immediately; **Check + pin new hosts** (`t`) also stores the SSH host keys of machines not met before; **Set up a target** (`s`) shows (and can copy) the `setup-target.sh` command with this host's public key and address. A check is refused while a shutdown run is in progress. |
| 3 Config | Edit `config.yaml` and `.env` in an editor; validated before it is kept (a bad edit is reverted or reopened), offers to restart the services afterwards. |
| 4 Database | `initdb`, backup, restore, vacuum, integrity check, reset, retention run. Restore and reset need the services stopped. |
| 5 Diagnostics | Poll the UPS, test mail, test Kuma, rehearse the shutdown (drill; sends real emails, powers nothing off), list releases. Runs as the service account, so a pass proves what the service can do. |
| 6 Service | Shows both units (active, enabled, since); start, stop, restart; install or reinstall them (which also enables them); update to the newest release; journal view. |
| 7 Docs | Reads the Markdown files of this install. |

Keys per tab (also shown in the footer):

| Tab | Keys |
|---|---|
| Machines | `c` check now, `t` check + pin new hosts, `s` set up a target |
| Config | `e` edit, `v` validate all |
| Database | `b` backup, `o` restore, `c` check, `v` vacuum, `m` migrate, `n` retention now, `z` reset |
| Diagnostics | `p` poll, `m` test mail, `k` test Kuma, `d` drill, `u` releases, `c` clear |
| Service | `u` start, `p` stop, `e` restart, `i` install/reinstall, `v` update, `f` live/pause journal, `o` older, `/` filter |
| Docs | `f` file list, `b` back |

Every action has a command; the full table is in [operations.md](operations.md).

## Privileges

The code tree, `config.yaml` and `.env` belong to root; the services run as the unprivileged account `ups-monitor`,
which may write only `data/` and `keys/`. The console runs as root (the wrapper re-runs itself through sudo) and puts
ownership right after every action. Diagnostics run as the service account, so a pass proves what the service can do.
A development copy owned by your own user can open the console without sudo.

## Check now

The dashboard has no buttons. *Check now* is the Machines tab (or `ups-monitor check`); the result is stored the same
way, so the dashboard shows it.

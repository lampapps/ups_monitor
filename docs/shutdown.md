# Shutdown: readiness, rehearsal and going live

When the UPS is on battery and its estimated runtime falls to `shutdown.runtime_threshold_minutes` for
`consecutive_polls` polls in a row, the monitor shuts down every configured machine over SSH, in list order, waiting for
each to stop answering ping (`wait_for_down_s`), and then this host. If power returns before the sequence has started
shutting machines down, it aborts. With `dry_run: true` every step is only logged and emailed.

If the monitor restarts during a sequence, the interrupted run is closed and a new one starts if the condition
persists; machines that are already down are skipped. If the database, mail, Kuma or the web UI fail, monitoring and
shutdown keep working.

## Readiness

The dashboard's **Shutdown readiness** panel (and the console's **Machines** tab) shows, per machine in shutdown order,
the last result of:

1. **ping**,
2. **SSH login** (pinned host key, key authentication),
3. the **sudo rule**,
4. **dry run**: `systemctl poweroff --dry-run` through sudo.

Everything is verified except the actual power-off, which only a live test can prove.

- The monitor checks 60 s after it starts and then every `shutdown.preflight_interval_hours` (default 24).
- **Check now** is in the console only (Machines tab `c`, or `ups-monitor check`); the dashboard cannot trigger anything.
  Either way the result appears on the dashboard. A check is refused while a shutdown run is in progress.
- A machine not checked within twice the interval shows as *unverified*. Failures are emailed (`preflight_failed`);
  repeating the check does not repeat the email.
- *Partial* means everything required passed but the dry run is not enabled on that machine: re-run `setup-target.sh`
  there (for "this host", `sudo deploy/install.sh`).

## Rehearsing, then going live

1. **Drill** (Diagnostics tab `d`, or `ups-monitor drill`) runs the whole sequence in forced dry-run mode. Events,
   emails and the dashboard's shutdown history are real; nothing is powered off.
2. Optional outage test with `dry_run: true`: set `runtime_threshold_minutes` above the UPS's current runtime, unplug
   the UPS from the wall for a minute and watch the log, emails and dashboard. Plug it back in; the sequence aborts if
   it has not started shutting machines down.
3. Live test on one non-critical machine: temporarily list only that machine, set `shutdown_self: false` and
   `dry_run: false`, repeat the unplug test, then restore your real settings.
4. Set `dry_run: false` in `config.yaml` and restart the services (the Config tab offers to).

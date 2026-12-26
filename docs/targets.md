# Preparing a target machine

A target is any Linux machine the monitor should power off over SSH. It needs a locked-down user, the monitor's
public key, and a sudo rule for one command. The target must also run `sshd` and answer ping, because the monitor uses
ping to confirm a machine is down.

## From the console

**Machines** tab → **Set up a target** (`s`) shows the command, with this host's public key and address filled in, and
**Copy** puts it on your clipboard. On the target, from a checkout of this repository (or after copying
`deploy/setup-target.sh` there), as root:

```bash
sudo ./deploy/setup-target.sh --pubkey "ssh-ed25519 AAAA... ups_monitor@pi5-1" --from 10.10.1.50
```

| Option | Meaning |
|---|---|
| `--pubkey` | contents of `keys/ups_shutdown.pub` from the monitor |
| `--from` | the monitor's IP(s), comma separated; the key then works only from there |
| `--user` | account to create (default `upsshutdown`; must match `shutdown.machines[].user`) |
| `--dry-run` | show what would be done and change nothing (no root needed) |

It creates `upsshutdown` (no password), installs the key as `restrict,from="..."` (never a forced command), and adds
`/etc/sudoers.d/ups-shutdown` allowing only `/usr/bin/systemctl poweroff` and its `--dry-run` form (used by the
readiness check). It is safe to re-run.

## Then on the monitor

1. Add the machine to `shutdown.machines` in the Config tab, in the order it should be shut down.
2. **Machines** → **Check + pin new hosts** (`t`): the first time only, on a trusted LAN, the machine's SSH host key
   is stored in `keys/known_hosts` and checked from then on.
3. **Check now** (`c`) must show OK. See [shutdown.md](shutdown.md) for what each step means.

The monitor's own host needs no setup script: `deploy/install.sh` adds the local sudo rule for its poweroff.

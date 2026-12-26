# Backup and restore

```bash
sudo ups-monitor backup [FILE] [--db-only]   # default: data/backups/ups-backup-<time>.tar.gz
sudo ups-monitor restore FILE [--no-files] --yes
sudo ups-monitor check-db                    # schema version and integrity
sudo ups-monitor vacuum                      # reclaim space
sudo ups-monitor reset --yes                 # delete ALL history
```

All are in the console's **Database** tab.

A bundle (tar.gz, mode 0600) holds a consistent copy of `ups.db`, `config.yaml`, `.env` and `keys/` (including the
private SSH key), with a manifest and SHA-256 checksums. **Treat it as a secret.** `--db-only` leaves the secrets out.

Restore validates the bundle first (only known members, size limits, checksums, schema not newer than this code),
requires the services to be stopped, takes a `pre-restore-*` safety bundle of the current state (the newest 3 are kept),
and then replaces the database and, unless `--no-files` is given, the config, `.env` and keys.

Backups do not run automatically; schedule `ups-monitor backup` with cron if you want that.

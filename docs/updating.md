# Updating

Installs follow release tags (`vMAJOR.MINOR.PATCH`, the number in `VERSION`).

```bash
sudo ups-monitor releases              # list releases
sudo ups-monitor update --check        # is a newer one available?
sudo ups-monitor update                # install the newest (asks first; --yes skips the question)
sudo ups-monitor update --to v0.2.0    # a specific release, including an older one
```

The same is in the console's **Service** tab. An update:

1. refuses if tracked files have local changes, or the clone is on a branch (`--force` overrides a branch);
2. stops the two services, checks out the tag, and runs `setup.sh --quiet` (dependencies, schema migration, config check);
3. reinstalls the systemd units when `deploy/` changed, then starts the services again — whatever the outcome;
4. if the refresh fails, goes back to the previous version and says so.

A release tag must never move: a tag that points somewhere new from what was installed before is refused.
An open console keeps running the old code; it says "restart needed" — quit and reopen it.
`--no-units` leaves systemd alone.

## Publishing a release

Bump `VERSION`, commit, then `git tag vX.Y.Z && git push --tags`.

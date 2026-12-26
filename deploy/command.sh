#!/bin/sh
# UPS Monitor wrapper for @APP_DIR@ (written by deploy/install.sh; edit the template, not this file)
# No arguments: open the admin console. Otherwise: python -m app ARGS. Always runs as root (the code tree and the
# config are root's; the services themselves run as an unprivileged account).
APP_DIR="@APP_DIR@"

if [ "$(id -u)" -ne 0 ]; then
    exec sudo -- "$0" "$@"
fi
cd "$APP_DIR" || exit 1
[ $# -gt 0 ] || set -- admin
exec "$APP_DIR/.venv/bin/python" -m app "$@"

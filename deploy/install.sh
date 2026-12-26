#!/usr/bin/env bash
# Installs the systemd units (ups-monitor, ups-web), the sudoers rule that lets the service account power off this host,
# and the command NAME in /usr/local/bin that opens the admin console (as root, through sudo) or runs
# `python -m app ARGS`. Run as root after ./setup.sh, from any directory:
#   sudo deploy/install.sh [--user NAME] [--name COMMAND] [--no-start] [--bin-dir DIR] [--no-wrapper | --wrapper-only]
#                          [--take-over]
# Preview without touching the system:   deploy/install.sh --render-only DIR
#
# Run again at any time: without --user the user of the installed units is kept, so an update never drops it.
# The first install defaults to the account ups-monitor (made by deploy/bootstrap.sh). The services never run as
# root; the code tree stays root's and read-only to them, and they may write only data/ and keys/.
# --wrapper-only  install only the command (deploy/bootstrap.sh does this before the config exists).
# --take-over     replace the units of another install on this host (otherwise refused, so a development clone
#                 never overwrites production's units).
# UPS_UNIT_DIR and UPS_SUDOERS_DIR override /etc/systemd/system and /etc/sudoers.d (for tests).
set -euo pipefail

APP_DIR=$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)
# The app is run as "python -m app", which only works from the project root.
cd "$APP_DIR"

SERVICE_USER=""
DEFAULT_USER=ups-monitor
NAME=ups-monitor
START=1
RENDER_ONLY=""
WRAPPER=1
WRAPPER_ONLY=0
TAKE_OVER=0
BIN_DIR=/usr/local/bin
UNIT_DIR=${UPS_UNIT_DIR:-/etc/systemd/system}
SUDOERS_DIR=${UPS_SUDOERS_DIR:-/etc/sudoers.d}
UNIT_NAMES=(ups-monitor ups-web)

usage() {
    echo "Usage: sudo $0 [--user NAME] [--name COMMAND] [--no-start] [--bin-dir DIR] [--no-wrapper | --wrapper-only] [--take-over]   |   $0 --render-only DIR" >&2
    exit 2
}

while (($#)); do
    case "$1" in
        --user) [[ $# -ge 2 && -n $2 ]] || usage; SERVICE_USER=$2; shift 2 ;;
        --name) [[ $# -ge 2 ]] || usage; NAME=$2; shift 2 ;;
        --no-start) START=0; shift ;;
        --bin-dir) [[ $# -ge 2 ]] || usage; BIN_DIR=$2; shift 2 ;;
        --no-wrapper) WRAPPER=0; shift ;;
        --wrapper-only) WRAPPER_ONLY=1; shift ;;
        --take-over) TAKE_OVER=1; shift ;;
        --render-only) [[ $# -ge 2 ]] || usage; RENDER_ONLY=$2; shift 2 ;;
        *) usage ;;
    esac
done

die() { echo "error: $*" >&2; exit 1; }

[[ $NAME =~ ^[a-z][a-z0-9-]*$ ]] || die "command name must be lowercase letters, digits and dashes"
[[ $APP_DIR =~ ^[A-Za-z0-9_./-]+$ ]] || die "app directory path has unsupported characters: $APP_DIR"
[[ $BIN_DIR =~ ^/[A-Za-z0-9_./-]*$ ]] || die "unsupported characters in --bin-dir"
((WRAPPER_ONLY && WRAPPER == 0)) && die "--wrapper-only and --no-wrapper contradict each other"

render() {  # render SRC DEST
    sed -e "s|@USER@|$SERVICE_USER|g" -e "s|@APP_DIR@|$APP_DIR|g" -e "s|@NAME@|$NAME|g" "$1" > "$2"
}

# The command is ours to replace only if it points at this directory; never overwrite another program or install.
install_wrapper() {
    local target=$BIN_DIR/$NAME tmp=""
    if [[ -e $target ]] && ! grep -qF -e "# UPS Monitor wrapper for $APP_DIR (" "$target"; then
        die "$target exists and is not the command of this install; use --name, --bin-dir or --no-wrapper"
    fi
    tmp=$(mktemp)
    render "$APP_DIR/deploy/command.sh" "$tmp"
    install -m 0755 -o root -g root "$tmp" "$target"
    rm -f "$tmp"
    echo "Installed $target"
}

if ((WRAPPER_ONLY)); then
    [[ $EUID -eq 0 ]] || die "run with sudo"
    install_wrapper
    exit 0
fi

# What an earlier install chose, so running this script again (after an update) keeps it.
INSTALLED_UNIT=$UNIT_DIR/${UNIT_NAMES[0]}.service
if [[ -z $SERVICE_USER && -r $INSTALLED_UNIT ]] \
    && [[ $(sed -n 's/^WorkingDirectory=//p' "$INSTALLED_UNIT" | head -n 1) == "$APP_DIR" ]]; then
    SERVICE_USER=$(sed -n 's/^User=//p' "$INSTALLED_UNIT" | head -n 1)
    [[ -z $SERVICE_USER ]] || echo "Keeping user $SERVICE_USER from the installed unit."
fi
SERVICE_USER=${SERVICE_USER:-$DEFAULT_USER}
[[ $SERVICE_USER =~ ^[a-z_][a-z0-9_-]*$ ]] || die "unusual user name: $SERVICE_USER"
[[ $SERVICE_USER != root ]] || die "do not run the service as root; use an unprivileged account (default $DEFAULT_USER)"

if [[ -n $RENDER_ONLY ]]; then
    mkdir -p "$RENDER_ONLY"
    for unit in "${UNIT_NAMES[@]}"; do
        render "$APP_DIR/deploy/$unit.service" "$RENDER_ONLY/$unit.service"
    done
    render "$APP_DIR/deploy/command.sh" "$RENDER_ONLY/$NAME.command"
    echo "Rendered units into $RENDER_ONLY"
    exit 0
fi

# Never take over the units of another install (for example a development clone next to production).
for unit in "${UNIT_NAMES[@]}"; do
    if ((TAKE_OVER == 0)) && [[ -r $UNIT_DIR/$unit.service ]]; then
        OTHER=$(sed -n 's/^WorkingDirectory=//p' "$UNIT_DIR/$unit.service" | head -n 1)
        [[ -z $OTHER || $OTHER == "$APP_DIR" ]] \
            || die "$UNIT_DIR/$unit.service belongs to the install in $OTHER, not $APP_DIR; stop it, then use --take-over to replace its units"
    fi
done

[[ $EUID -eq 0 ]] || die "run with sudo"
id "$SERVICE_USER" >/dev/null 2>&1 || die "user $SERVICE_USER does not exist"

# The service must already be runnable by that user: venv, config and secrets in place.
[[ -x $APP_DIR/.venv/bin/python ]] || die "no .venv found; run ./setup.sh first"
[[ -f $APP_DIR/config.yaml && -f $APP_DIR/.env ]] || die "config.yaml or .env missing; run ./setup.sh first"

# Root made this install: the config stays root's (readable by the service), data/ and keys/ are the service's.
mkdir -p "$APP_DIR/data" "$APP_DIR/keys"
.venv/bin/python -c 'import sys; from app import perms; perms.fix_permissions(sys.argv[1])' "$SERVICE_USER"
runuser -u "$SERVICE_USER" -- "$APP_DIR/.venv/bin/python" -m app config \
    || die "config check failed as $SERVICE_USER (fix config.yaml/.env, or check that the account can read them)"

SYSTEMCTL=$(readlink -f "$(command -v systemctl)")
[[ $SYSTEMCTL == /usr/bin/systemctl ]] \
    || die "systemctl is $SYSTEMCTL but the app runs /usr/bin/systemctl; adjust POWEROFF_COMMAND in app/settings.py"

# Sudo rules: the poweroff command and its --dry-run form, validated before they are put in place. The file is
# rewritten as a whole, so a rule for an earlier service account does not outlive a change of --user.
SUDOERS=$SUDOERS_DIR/ups-monitor
tmp=$(mktemp)
trap 'rm -f "${tmp:-}"' EXIT
printf '%s\n%s\n' \
    "$SERVICE_USER ALL=(root) NOPASSWD: /usr/bin/systemctl poweroff" \
    "$SERVICE_USER ALL=(root) NOPASSWD: /usr/bin/systemctl poweroff --dry-run" > "$tmp"
visudo -cf "$tmp" >/dev/null || die "generated sudoers rule failed validation"
install -m 0440 -o root -g root "$tmp" "$SUDOERS"
echo "Installed $SUDOERS"

for unit in "${UNIT_NAMES[@]}"; do
    render "$APP_DIR/deploy/$unit.service" "$tmp"
    install -m 0644 -o root -g root "$tmp" "$UNIT_DIR/$unit.service"
    echo "Installed $UNIT_DIR/$unit.service"
done
systemctl daemon-reload

units=("${UNIT_NAMES[@]/%/.service}")
if ((START)); then
    systemctl enable --now "${units[@]}"
else
    systemctl enable "${units[@]}"
fi

((WRAPPER)) && install_wrapper

WEB_PORT=$(cd "$APP_DIR" && runuser -u "$SERVICE_USER" -- .venv/bin/python -c \
    'from app.config import load_config; print(load_config(check_env=False).web.port)')

cat <<EOT

Done. Shutdown stays in dry-run until you change shutdown.dry_run in config.yaml.
  Status:   systemctl status ups-monitor ups-web
  Logs:     journalctl -u ups-monitor -f
  Web UI:   http://$(hostname):$WEB_PORT/
  Console:  $NAME            (any command: $NAME check, $NAME update --check)
  Restart after editing config.yaml or .env:  sudo systemctl restart ups-monitor ups-web
EOT

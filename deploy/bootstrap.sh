#!/usr/bin/env bash
# One-command install of UPS Monitor on a host: the account, prerequisites, a clone at the latest release tag, the
# virtual environment, and the command that opens the admin console. Run as root, safe to re-run.
#
#   sudo bash bootstrap.sh [--user NAME] [--dir DIR] [--name NAME] [--ref TAG] [--yes] [--no-deps]
#                          [--install-units] [--import-from DIR] [--python CMD] [--dry-run]
#
# The tree in DIR belongs to root and the services never write to it. The web service and the monitor run as the
# system account NAME (default ups-monitor: no login shell, no password, not in sudo), which may read the config and
# write only data/ and keys/. The admin console runs as root: `ups-monitor` (through sudo).
#
# Python 3.11 or newer is looked up as python3, then python3.14 ... python3.11, so a newer interpreter that is
# installed but not the default is used; --python CMD chooses one explicitly.
# It never starts the services unless you pass --install-units: configure first
# (the console's Service tab, or `sudo DIR/deploy/install.sh`, installs them afterwards).
#
# --import-from DIR  move an existing install (for example a clone run as your own user) into the new tree: copies its
#                    config.yaml, .env, keys/ (the SSH key the shutdown targets already trust, and known_hosts) and
#                    data/ (the database). Stop that install's services first. Nothing is changed in DIR.
set -euo pipefail

# ---- this install's identity -----------------------------------------------------------------------------
NAME=ups-monitor
REPO_URL=https://github.com/lampapps/ups_monitor.git
TOOLS=(git:git ssh:openssh-client ssh-keygen:openssh-client ping:iputils-ping)   # command:apt package
# ----------------------------------------------------------------------------------------------------------

SVC_USER=ups-monitor   # --user changes it
DIR=""
REF=""
YES=0
DEPS=1
INSTALL_UNITS=0
IMPORT_FROM=""
DRY=0
PYTHON_CMD=""   # interpreter handed to setup.sh (--python, else found by find_python); empty = setup.sh's python3

die() { echo "error: $*" >&2; exit 1; }
say() { echo "==> $*"; }

usage() {
    echo "Usage: sudo bash bootstrap.sh [--user NAME] [--dir DIR] [--name NAME] [--ref TAG] [--yes] [--no-deps]" >&2
    echo "                            [--install-units] [--import-from DIR] [--python CMD] [--dry-run]" >&2
    exit 2
}

while (($#)); do
    case "$1" in
        --user) [[ $# -ge 2 ]] || usage; SVC_USER=$2; shift 2 ;;
        --dir) [[ $# -ge 2 ]] || usage; DIR=$2; shift 2 ;;
        --name) [[ $# -ge 2 ]] || usage; NAME=$2; shift 2 ;;
        --ref) [[ $# -ge 2 ]] || usage; REF=$2; shift 2 ;;
        --yes) YES=1; shift ;;
        --no-deps) DEPS=0; shift ;;
        --install-units) INSTALL_UNITS=1; shift ;;
        --import-from) [[ $# -ge 2 ]] || usage; IMPORT_FROM=$2; shift 2 ;;
        --python) [[ $# -ge 2 ]] || usage; PYTHON_CMD=$2; shift 2 ;;
        --dry-run) DRY=1; shift ;;
        -h|--help) usage ;;
        *) usage ;;
    esac
done

[[ $SVC_USER =~ ^[a-z_][a-z0-9_-]*$ && $SVC_USER != root ]] || die "--user must be a lowercase account name other than root"
[[ $NAME =~ ^[a-z][a-z0-9-]*$ ]] || die "--name must be lowercase letters, digits and dashes"
DIR=${DIR:-/opt/$NAME}
[[ $DIR =~ ^/[A-Za-z0-9_./-]*[A-Za-z0-9_-]$ ]] || die "--dir must be an absolute path of letters, digits and _ . / -"
[[ -z $REF || $REF =~ ^[A-Za-z0-9._/-]+$ ]] || die "unsupported characters in --ref"
if [[ -n $IMPORT_FROM ]]; then
    [[ $IMPORT_FROM =~ ^/[A-Za-z0-9_./-]*[A-Za-z0-9_-]$ ]] || die "--import-from must be an absolute path of letters, digits and _ . / -"
    [[ -f $IMPORT_FROM/config.yaml ]] || die "--import-from: $IMPORT_FROM/config.yaml was not found"
    [[ $IMPORT_FROM != "$DIR" ]] || die "--import-from must differ from --dir"
fi
if [[ -n $PYTHON_CMD ]]; then
    PYTHON_CMD=$(command -v "$PYTHON_CMD" 2>/dev/null) || die "--python: $PYTHON_CMD was not found"
fi
((DRY)) || [[ $EUID -eq 0 ]] || die "run as root: sudo bash $0 ..."
cd /

run() {  # run a command, or only show it with --dry-run
    if ((DRY)); then echo "+ $*"; else "$@"; fi
}

have_tty() { ( : </dev/tty ) 2>/dev/null; }

confirm() {  # confirm QUESTION: yes with --yes, else ask on the terminal
    ((YES)) && return 0
    have_tty || die "$1 needs a confirmation but there is no terminal; run again with --yes"
    local answer
    read -r -p "$1 [y/N] " answer </dev/tty
    [[ $answer == [yY]* ]]
}

python_ok() { "$1" -c 'import sys; sys.exit(0 if sys.version_info >= (3, 11) else 1)' 2>/dev/null; }

find_python() {  # set PYTHON_CMD to the first Python 3.11+ on PATH: python3, then the newest versioned one
    local cand path
    for cand in python3 python3.14 python3.13 python3.12 python3.11; do
        path=$(command -v "$cand" 2>/dev/null) || continue
        if python_ok "$path"; then PYTHON_CMD=$path; return 0; fi
    done
    return 1
}

ensure_dependencies() {
    local packages=() pair
    for pair in "${TOOLS[@]}"; do
        command -v "${pair%%:*}" >/dev/null 2>&1 || packages+=("${pair#*:}")
    done
    if [[ -n $PYTHON_CMD ]]; then
        python_ok "$PYTHON_CMD" || die "--python: $PYTHON_CMD is not Python 3.11 or newer ($("$PYTHON_CMD" --version 2>&1))"
    elif ! find_python; then
        if command -v python3 >/dev/null 2>&1; then
            die "Python 3.11 or newer is required ($(python3 --version 2>&1) is the default and no python3.11 or newer is on PATH); install one, or use --python CMD"
        fi
        packages+=(python3 python3-venv)
    fi
    if [[ -n $PYTHON_CMD ]]; then
        say "using $PYTHON_CMD ($("$PYTHON_CMD" --version 2>&1))"
        "$PYTHON_CMD" -c 'import ensurepip, venv' 2>/dev/null || packages+=("$(basename "$PYTHON_CMD")-venv")
    fi
    ((${#packages[@]})) || { say "prerequisites present"; return; }
    mapfile -t packages < <(printf '%s\n' "${packages[@]}" | sort -u)
    command -v apt-get >/dev/null 2>&1 \
        || die "missing: ${packages[*]}. Install them with your package manager and run this again."
    say "missing prerequisites: ${packages[*]}"
    if ((DRY)); then echo "+ apt-get install -y ${packages[*]}"; return; fi
    confirm "Install ${packages[*]} with apt-get?" || die "prerequisites are required"
    apt-get update -qq
    apt-get install -y "${packages[@]}"
}

ensure_user() {
    if id "$SVC_USER" >/dev/null 2>&1; then
        say "account $SVC_USER exists"
    else
        say "creating the service account $SVC_USER (no login, no password, no home)"
        run useradd --system --no-create-home --shell /usr/sbin/nologin "$SVC_USER"
    fi
}

latest_tag() {
    git ls-remote --tags --refs "$REPO_URL" 'v*' 2>/dev/null | sed 's|.*refs/tags/||' \
        | grep -E '^v[0-9]+\.[0-9]+\.[0-9]+$' | sort -V | tail -n 1
}

ensure_clone() {
    if [[ -d $DIR/.git ]]; then
        [[ $(stat -c %u "$DIR") -eq 0 ]] || die "$DIR is not owned by root"
        say "$DIR is already a clone; to move to a newer release run: $NAME update"
        return
    fi
    if [[ -e $DIR ]] && [[ -n $(ls -A "$DIR" 2>/dev/null) ]]; then
        die "$DIR exists and is not empty; choose another --dir"
    fi
    local ref=$REF
    if [[ -z $ref ]] && command -v git >/dev/null 2>&1; then
        ref=$(latest_tag || true)
        [[ -n $ref ]] || { echo "warning: no release tag found at $REPO_URL; using the main branch" >&2; ref=main; }
    fi
    ref=${ref:-"<latest release tag>"}
    say "cloning $REPO_URL ($ref) into $DIR"
    run install -d -o root -g root -m 0755 "$DIR"
    run git -c advice.detachedHead=false clone --quiet --branch "$ref" "$REPO_URL" "$DIR"
}

import_install() {  # copy what an earlier install owns into the new tree, never over files that already exist
    local item
    for item in config.yaml .env keys data; do
        [[ -e $IMPORT_FROM/$item ]] || continue
        if [[ -e $DIR/$item ]]; then
            echo "warning: $DIR/$item exists; not replaced by $IMPORT_FROM/$item" >&2
            continue
        fi
        say "importing $item from $IMPORT_FROM"
        run cp -a "$IMPORT_FROM/$item" "$DIR/$item"
    done
}

check_old_services() {
    command -v systemctl >/dev/null 2>&1 || return 0
    local unit
    for unit in ups-monitor ups-web; do
        if systemctl is-active --quiet "$unit.service" 2>/dev/null; then
            die "$unit.service is running; stop and disable the old install first: systemctl disable --now ups-monitor ups-web"
        fi
    done
}

((DEPS)) && ensure_dependencies
[[ -z $IMPORT_FROM ]] || check_old_services
ensure_user
ensure_clone
[[ -z $IMPORT_FROM ]] || import_install

say "setting up the virtual environment and the config files"
if ((DRY)); then
    echo "+ UPS_SERVICE_USER=$SVC_USER ${PYTHON_CMD:+PYTHON=$PYTHON_CMD }$DIR/setup.sh --quiet"
else
    # shellcheck disable=SC2016  # $1 is for the inner shell
    env UPS_SERVICE_USER="$SVC_USER" PYTHON="$PYTHON_CMD" bash -c 'cd "$1" && ./setup.sh --quiet' _ "$DIR"
fi
say "installing the command /usr/local/bin/$NAME"
run "$DIR/deploy/install.sh" --name "$NAME" --wrapper-only
if ((INSTALL_UNITS)); then
    say "installing the systemd units"
    takeover=()
    [[ -z $IMPORT_FROM ]] || takeover=(--take-over)
    run "$DIR/deploy/install.sh" --name "$NAME" --user "$SVC_USER" ${takeover[@]+"${takeover[@]}"}
fi

cat <<EOF

Done. Next:
  1. Run:  $NAME          (opens the admin console as root through sudo, from any admin account)
  2. Config tab: edit config.yaml (UPS address, shutdown machines, email) and .env (SMTP login, Kuma URL).
  3. Machines tab: copy the public key and the setup-target.sh command to each machine that should be shut down,
     then run the readiness check.${IMPORT_FROM:+ (The imported key is already trusted by the machines you set up before.)}
  4. Service tab: install the services$( ((INSTALL_UNITS)) && echo " (already done)" ), or: sudo $DIR/deploy/install.sh --user $SVC_USER
  5. Open http://127.0.0.1:8080/ (web.host and web.port in config.yaml).
Later, to move to a newer release: $NAME update
EOF

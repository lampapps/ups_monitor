#!/usr/bin/env bash
# First-run setup for ups_monitor. Idempotent: safe to re-run, never overwrites existing files.
# On a production install run it as root (deploy/bootstrap.sh does); it then hands data/ and keys/ to the service
# account and the config files to root:service (mode 0640).
# Usage: ./setup.sh [--dev] [--quiet]   (--dev also installs test dependencies; --quiet skips the next-steps text)
#        PYTHON=python3.12 ./setup.sh   (use another interpreter than python3 to create the venv)
set -euo pipefail

cd "$(dirname "${BASH_SOURCE[0]}")"
APP_DIR=$PWD

dev=0
quiet=0
for arg in "$@"; do
    case "$arg" in
        --dev) dev=1 ;;
        --quiet) quiet=1 ;;
        *) echo "Usage: $0 [--dev] [--quiet]" >&2; exit 2 ;;
    esac
done

# A production install is root's (the service account only reads it); the venv must stay readable by that account.
umask 022

PYTHON=${PYTHON:-python3}

# 1. Prerequisites
missing=()
command -v "$PYTHON" >/dev/null || missing+=("$(basename "$PYTHON")")
"$PYTHON" -c 'import venv, ensurepip' 2>/dev/null || missing+=("$(basename "$PYTHON")-venv")
command -v ssh >/dev/null || missing+=("openssh-client")
command -v ssh-keygen >/dev/null || missing+=("openssh-client")
command -v ping >/dev/null || missing+=("iputils-ping")
if ((${#missing[@]})); then
    echo "Missing prerequisites. Install with:" >&2
    echo "  sudo apt install $(printf '%s\n' "${missing[@]}" | sort -u | tr '\n' ' ')" >&2
    exit 1
fi
if [[ -x .venv/bin/python ]]; then
    # The venv pins its interpreter, so an update works even when python3 is older than the one it was built with.
    .venv/bin/python -c 'import sys; sys.exit(sys.version_info < (3, 11))' || {
        echo "The virtual environment uses $(.venv/bin/python --version), but Python 3.11 or newer is required;" >&2
        echo "remove .venv and run again with PYTHON=python3.11 ./setup.sh" >&2
        exit 1
    }
else
    "$PYTHON" -c 'import sys; sys.exit(sys.version_info < (3, 11))' || {
        echo "Python 3.11 or newer is required (found $("$PYTHON" --version); set PYTHON=python3.11 to choose another)." >&2
        exit 1
    }
fi

# 2. Virtual environment and dependencies
if [[ ! -x .venv/bin/python ]]; then
    echo "Creating .venv"
    "$PYTHON" -m venv .venv
fi
.venv/bin/python -m pip install --quiet --upgrade pip
.venv/bin/python -m pip install --quiet -r requirements.txt
if ((dev)); then
    .venv/bin/python -m pip install --quiet -r requirements-dev.txt
fi

# 3. Directories
mkdir -p data keys
chmod 700 keys

# 4. Config files from examples, only if absent
if [[ ! -f .env ]]; then
    cp .env.example .env
    echo "Created .env (fill in secrets)"
fi
if [[ $EUID -ne 0 ]]; then chmod 600 .env; fi   # as root, fix_permissions makes it root:service 0640
if [[ ! -f config.yaml ]]; then
    cp config.example.yaml config.yaml
    echo "Created config.yaml (edit machines and thresholds)"
fi

# 5. SSH key used to shut down the other machines
if [[ ! -f keys/ups_shutdown ]]; then
    ssh-keygen -q -t ed25519 -N "" -C "ups_monitor@$(hostname)" -f keys/ups_shutdown
    echo "Generated keys/ups_shutdown (new key: every shutdown target needs it; to keep an existing one, copy keys/ from the old install first)"
fi
chmod 600 keys/ups_shutdown
touch keys/known_hosts
chmod 600 keys/known_hosts

# 6. Keep secrets out of git
touch .gitignore
for entry in .env keys/ data/ .venv/ config.yaml; do
    grep -qxF "$entry" .gitignore || echo "$entry" >> .gitignore
done

# 7. Empty database
.venv/bin/python -m app initdb
.venv/bin/python -c 'from app import perms; perms.fix_permissions()'

((quiet)) && exit 0
cat <<EOF

Setup complete in $APP_DIR.

Next steps:
  1. Open the admin console:  .venv/bin/python -m app admin
     (edit .env and config.yaml there, or by hand)
  2. Prepare each target machine with deploy/setup-target.sh (see README.md); this is its public key:
       $(cat keys/ups_shutdown.pub)
  3. Validate the config:  .venv/bin/python -m app config
  4. Install the services:  sudo deploy/install.sh
EOF

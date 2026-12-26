import getpass
import os
import shutil
import subprocess

import pytest

from app import settings

DEPLOY = settings.BASE_DIR / "deploy"
SCRIPTS = [
    DEPLOY / "install.sh",
    DEPLOY / "bootstrap.sh",
    DEPLOY / "command.sh",
    DEPLOY / "setup-target.sh",
    settings.BASE_DIR / "setup.sh",
]


def run(args, **kw):
    return subprocess.run([str(a) for a in args], capture_output=True, text=True, timeout=30, **kw)


@pytest.fixture(scope="module")
def pubkey(tmp_path_factory):
    if not shutil.which("ssh-keygen"):
        pytest.skip("ssh-keygen not installed")
    key = tmp_path_factory.mktemp("k") / "id"
    subprocess.run(["ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-C", "ups_monitor@test host", "-f", str(key)], check=True)
    return key.with_suffix(".pub").read_text().strip()


@pytest.mark.skipif(not shutil.which("shellcheck"), reason="shellcheck not installed")
def test_scripts_pass_shellcheck():
    result = run(["shellcheck", *SCRIPTS])
    assert result.returncode == 0, result.stdout


def test_scripts_are_executable():
    assert all(s.stat().st_mode & 0o111 for s in SCRIPTS)


# ---------------------------------------------------------------- install.sh


def test_render_only_fills_in_user_and_paths(tmp_path):
    result = run([DEPLOY / "install.sh", "--render-only", tmp_path, "--user", "svcuser"])
    assert result.returncode == 0, result.stderr
    monitor = (tmp_path / "ups-monitor.service").read_text()
    web = (tmp_path / "ups-web.service").read_text()
    for text in (monitor, web):
        assert "@" not in text and "User=svcuser" in text and f"WorkingDirectory={settings.BASE_DIR}" in text
    assert f"ExecStart={settings.BASE_DIR}/.venv/bin/python -m app monitor" in monitor
    assert f"ExecStart={settings.BASE_DIR}/.venv/bin/python -m app web" in web


def test_monitor_unit_allows_sudo_and_web_unit_does_not():
    assert "NoNewPrivileges=yes" not in (DEPLOY / "ups-monitor.service").read_text()
    assert "NoNewPrivileges=yes" in (DEPLOY / "ups-web.service").read_text()


@pytest.mark.skipif(not shutil.which("systemd-analyze"), reason="systemd-analyze not installed")
@pytest.mark.skipif(not (settings.BASE_DIR / ".venv/bin/python").exists(), reason="no venv")
def test_rendered_units_verify(tmp_path):
    run([DEPLOY / "install.sh", "--render-only", tmp_path, "--user", getpass.getuser()])
    result = run(["systemd-analyze", "verify", tmp_path / "ups-monitor.service", tmp_path / "ups-web.service"])
    assert result.returncode == 0, result.stderr


@pytest.mark.parametrize("user", ["root", "a;b", "$(id)", "Bad User", ""])
def test_install_rejects_bad_users(tmp_path, user):
    result = run([DEPLOY / "install.sh", "--render-only", tmp_path, "--user", user])
    assert result.returncode != 0 and not (tmp_path / "ups-monitor.service").exists()


def test_install_refuses_to_run_without_root():
    result = run([DEPLOY / "install.sh", "--user", getpass.getuser()])
    assert result.returncode == 1 and "run with sudo" in result.stderr


def test_install_rejects_unknown_options():
    assert run([DEPLOY / "install.sh", "--bogus"]).returncode == 2


# ---------------------------------------------------------------- setup-target.sh


def test_target_dry_run_shows_the_exact_changes(pubkey):
    result = run([DEPLOY / "setup-target.sh", "--dry-run", "--pubkey", pubkey, "--from", "10.10.1.50,10.10.1.51"])
    assert result.returncode == 0, result.stderr
    assert f'restrict,from="10.10.1.50,10.10.1.51" {pubkey}' in result.stdout
    assert "upsshutdown ALL=(root) NOPASSWD: /usr/bin/systemctl poweroff\n" in result.stdout
    assert "upsshutdown ALL=(root) NOPASSWD: /usr/bin/systemctl poweroff --dry-run" in result.stdout


def test_target_key_is_never_forced_to_a_command(pubkey):
    out = run([DEPLOY / "setup-target.sh", "--dry-run", "--pubkey", pubkey, "--from", "10.0.0.1"]).stdout
    assert "command=" not in out  # a forced command would make the preflight check power the machine off


def test_target_custom_user(pubkey):
    out = run([DEPLOY / "setup-target.sh", "--dry-run", "--pubkey", pubkey, "--user", "pwrdown"]).stdout
    assert "user pwrdown" in out and "pwrdown ALL=(root) NOPASSWD" in out


@pytest.mark.parametrize(
    "args",
    [
        [],
        ["--pubkey", "ssh-rsa AAAAB3NzaC1yc2E"],
        ["--pubkey", "not a key"],
        ["--pubkey", "ssh-ed25519 AAAA\nssh-ed25519 BBBB"],
        ["--pubkey", "ssh-ed25519 AAAA", "--from", "10.0.0.1; rm -rf /"],
        ["--pubkey", "ssh-ed25519 AAAA", "--from", 'x" command="evil'],
        ["--pubkey", "ssh-ed25519 AAAA", "--user", "root"],
        ["--pubkey", "ssh-ed25519 AAAA", "--user", "a b"],
    ],
)
def test_target_rejects_bad_input(args):
    result = run([DEPLOY / "setup-target.sh", "--dry-run", *args])
    assert result.returncode != 0 and "Would write" not in result.stdout


def test_target_refuses_to_change_anything_without_root(pubkey):
    result = run([DEPLOY / "setup-target.sh", "--pubkey", pubkey])
    assert result.returncode == 1 and "run as root" in result.stderr


@pytest.mark.skipif(not shutil.which("visudo"), reason="visudo not installed")
def test_sudoers_rules_are_valid_and_match_the_commands_the_app_runs(tmp_path):
    rules = tmp_path / "rules"
    rules.write_text(
        f"u ALL=(root) NOPASSWD: {settings.POWEROFF_COMMAND.removeprefix('sudo -n ')}\n"
        f"u ALL=(root) NOPASSWD: {settings.DRYRUN_COMMAND.removeprefix('sudo -n ')}\n"
    )
    assert run(["visudo", "-cf", rules]).returncode == 0
    target = (DEPLOY / "setup-target.sh").read_text()
    assert settings.POWEROFF_COMMAND.removeprefix("sudo -n ") in target
    assert settings.DRYRUN_COMMAND.removeprefix("sudo -n ") in target


def test_install_runs_the_config_check_from_the_project_root(tmp_path):
    script = (DEPLOY / "install.sh").read_text()
    assert script.index('cd "$APP_DIR"') < script.index("-m app config")
    other = tmp_path / "elsewhere"
    other.mkdir()
    # Invoked from another directory the script must still find its units.
    result = run([DEPLOY / "install.sh", "--render-only", tmp_path / "out", "--user", "svcuser"], cwd=other)
    assert result.returncode == 0 and (tmp_path / "out" / "ups-monitor.service").exists()


# ---------------------------------------------------------------- bootstrap.sh, command.sh, install.sh options

BOOTSTRAP = DEPLOY / "bootstrap.sh"


def bootstrap(*args, env=None):
    return subprocess.run(
        ["bash", str(BOOTSTRAP), "--dry-run", "--no-deps", "--user", "no-such-account", "--ref", "v0.0.1", *map(str, args)],
        capture_output=True, text=True, timeout=30, env=env,
    )


def test_bootstrap_dry_run_shows_every_step_and_changes_nothing(tmp_path):
    target = tmp_path / "ups"
    result = bootstrap("--dir", target, "--install-units")
    assert result.returncode == 0, result.stderr
    out = result.stdout
    assert "+ useradd --system --no-create-home --shell /usr/sbin/nologin no-such-account" in out
    assert f"clone --quiet --branch v0.0.1 https://github.com/lampapps/ups_monitor.git {target}" in out
    assert f"+ UPS_SERVICE_USER=no-such-account {target}/setup.sh --quiet" in out
    assert f"+ {target}/deploy/install.sh --name ups-monitor --wrapper-only" in out
    assert f"+ {target}/deploy/install.sh --name ups-monitor --user no-such-account\n" in out
    assert not target.exists()


def test_bootstrap_installs_the_services_only_when_asked(tmp_path):
    out = bootstrap("--dir", tmp_path / "a").stdout
    assert "--wrapper-only" in out and "systemd units" not in out


def test_bootstrap_defaults_to_opt_ups_monitor():
    assert "/opt/ups-monitor" in bootstrap().stdout


def test_bootstrap_imports_an_existing_install_and_takes_over_its_units(tmp_path):
    old = tmp_path / "old"
    (old / "keys").mkdir(parents=True)
    (old / "config.yaml").write_text("ups: {host: x}\n")
    (old / ".env").write_text("")
    target = tmp_path / "new"
    out = bootstrap("--dir", target, "--import-from", old, "--install-units").stdout
    for item in ("config.yaml", ".env", "keys"):
        assert f"+ cp -a {old}/{item} {target}/{item}" in out
    assert "--user no-such-account --take-over" in out


@pytest.mark.parametrize(
    "args",
    [["--user", "root"], ["--dir", "relative"], ["--name", "Bad_Name"], ["--ref", "a;b"], ["--import-from", "/nonexistent"],
     ["--bogus"]],
)
def test_bootstrap_rejects_bad_arguments(args):
    assert subprocess.run(["bash", str(BOOTSTRAP), "--dry-run", *args], capture_output=True, timeout=30).returncode != 0


def test_bootstrap_needs_root_unless_dry():
    if getpass.getuser() == "root":
        pytest.skip("running as root")
    result = run([BOOTSTRAP, "--no-deps"])
    assert result.returncode != 0 and "run as root" in result.stderr


@pytest.fixture
def render(tmp_path):
    """The deploy scripts copied beside a fake install, so the rendered files name a known directory."""
    root = tmp_path / "ups"
    shutil.copytree(DEPLOY, root / "deploy")
    shutil.copy(settings.BASE_DIR / "setup.sh", root / "setup.sh")

    def go(*args, env=None):
        out = root / "out"
        result = subprocess.run(
            [str(root / "deploy" / "install.sh"), *map(str, args), "--render-only", str(out)],
            capture_output=True, text=True, timeout=30, env={**os.environ, "UPS_UNIT_DIR": str(root / "no-units"), **(env or {})},
        )
        return result, out

    go.root = root
    return go


def installed_unit(root, text, name="ups-monitor"):
    units = root / "installed-units"
    units.mkdir(exist_ok=True)
    (units / f"{name}.service").write_text(text)
    return {"UPS_UNIT_DIR": str(units)}


def test_the_default_service_user_is_the_dedicated_account(render):
    result, out = render()
    assert result.returncode == 0, result.stderr
    assert "User=ups-monitor\n" in (out / "ups-monitor.service").read_text()


def test_a_rerun_keeps_the_user_of_the_installed_units(render):
    env = installed_unit(render.root, f"[Service]\nUser=svc\nWorkingDirectory={render.root}\n")
    result, out = render(env=env)
    assert "User=svc" in (out / "ups-web.service").read_text() and "Keeping user svc" in result.stdout
    result, out = render("--user", "other", env=env)
    assert "User=other" in (out / "ups-web.service").read_text()


def test_the_user_of_another_install_is_not_kept(render):
    env = installed_unit(render.root, "[Service]\nUser=jim\nWorkingDirectory=/home/jim/old\n")
    _, out = render(env=env)
    assert "User=ups-monitor\n" in (out / "ups-monitor.service").read_text()


def test_units_of_another_install_are_not_overwritten_unless_taken_over(tmp_path):
    units = tmp_path / "units"
    units.mkdir()
    (units / "ups-monitor.service").write_text("[Service]\nWorkingDirectory=/opt/other\n")
    env = {**os.environ, "UPS_UNIT_DIR": str(units)}
    result = subprocess.run([str(DEPLOY / "install.sh"), "--user", "nobody"], capture_output=True, text=True, env=env, timeout=30)
    assert result.returncode != 0 and "belongs to the install in /opt/other" in result.stderr


def test_the_command_is_rendered_and_runs_the_app_as_root(render):
    result, out = render()
    command = (out / "ups-monitor.command").read_text()
    assert f"# UPS Monitor wrapper for {render.root} (" in command and "@APP_DIR@" not in command
    fake = render.root / ".venv" / "bin" / "python"
    fake.parent.mkdir(parents=True)
    fake.write_text('#!/bin/sh\necho "cwd=$PWD args=$*"\n')
    fake.chmod(0o755)
    command_path = out / "ups-monitor.command"
    command_path.chmod(0o755)
    bin_dir = render.root / "fakebin"
    bin_dir.mkdir()
    for name, body in (("id", "echo 0"), ("sudo", 'echo "sudo $*"')):
        (bin_dir / name).write_text(f"#!/bin/sh\n{body}\n")
        (bin_dir / name).chmod(0o755)
    env = {**os.environ, "PATH": f"{bin_dir}:{os.environ['PATH']}"}

    def call(*args):
        return subprocess.run([str(command_path), *args], capture_output=True, text=True, env=env, timeout=30).stdout.strip()

    assert call() == f"cwd={render.root} args=-m app admin"
    assert call("check", "--trust-new-hosts") == f"cwd={render.root} args=-m app check --trust-new-hosts"
    (bin_dir / "id").write_text("#!/bin/sh\necho 1000\n")
    assert call("check") == f"sudo -- {command_path} check"


def test_wrapper_only_excludes_no_wrapper_and_needs_root(render):
    script = str(render.root / "deploy" / "install.sh")
    both = subprocess.run([script, "--wrapper-only", "--no-wrapper"], capture_output=True, text=True, timeout=30)
    assert both.returncode != 0 and "contradict" in both.stderr
    if getpass.getuser() != "root":
        alone = subprocess.run([script, "--wrapper-only"], capture_output=True, text=True, timeout=30)
        assert alone.returncode != 0 and "run with sudo" in alone.stderr


def test_the_sudoers_rule_is_written_as_a_whole_file_for_the_service_account():
    script = (DEPLOY / "install.sh").read_text()
    assert 'SUDOERS=$SUDOERS_DIR/ups-monitor' in script and '> "$tmp"' in script
    assert "fix_permissions" in script and script.index("fix_permissions") < script.index("-m app config")

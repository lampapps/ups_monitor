import json
import time

import pytest

from app import db, readiness, settings
from app.config import Config, MachineConfig, ShutdownConfig, UpsConfig
from app.shutdown import StepResult, TargetCheck
from app.web import create_app

NOW = 1_800_000_000
OK = StepResult(True, "fine")


def make_cfg(hours=24.0):
    return Config(
        ups=UpsConfig(host="x"),
        shutdown=ShutdownConfig(
            preflight_interval_hours=hours,
            machines=[MachineConfig(name="iMac", host="10.10.2.20", user="u"),
                      MachineConfig(name="pi4-2", host="10.10.1.3", user="u")],
        ),
    )


@pytest.fixture
def db_path(tmp_path):
    path = tmp_path / "ups.db"
    db.init_db(path)
    conn = db.connect(path)
    with conn:
        conn.execute("INSERT INTO monitor_state (key, value, updated_ts) VALUES ('last_poll', ?, ?)",
                     (json.dumps({"ok": True}), NOW - 1))
    conn.close()
    return path


def client_for(db_path, cfg=None, now=NOW):
    return create_app(db_path, cfg or make_cfg(), clock=lambda: now).test_client()


def save(db_path, checks, ts=NOW - 100, trigger="daily"):
    conn = db.connect(db_path)
    try:
        readiness.save(conn, checks, ts, trigger)
    finally:
        conn.close()


def set_run(db_path, state, **kw):
    conn = db.connect(db_path)
    try:
        readiness.set_run(conn, NOW, state, "manual", **kw)
    finally:
        conn.close()


HEADERS = {"X-Requested-With": "ups-monitor-ui"}


# ---------------------------------------------------------------- GET /api/readiness


def test_before_any_check_lists_configured_machines_as_unverified(db_path):
    d = client_for(db_path).get("/api/readiness").get_json()
    assert [(t["position"], t["name"], t["overall"]) for t in d["targets"]] == [
        (1, "iMac", "unverified"), (2, "pi4-2", "unverified"), (3, "this host", "unverified")]
    assert d["state"] == "idle" and d["checked_ts"] is None and d["monitor_alive"] is True
    assert all(set(t["steps"]) == {"ping", "ssh", "sudo", "dry"} and not any(t["steps"].values()) for t in d["targets"])


def test_results_are_returned_in_configured_order(db_path):
    save(db_path, [
        TargetCheck("this host", 3, None, None, OK, OK),
        TargetCheck("pi4-2", 2, OK, OK, OK, StepResult(None, "not enabled: re-run setup-target.sh")),
        TargetCheck("iMac", 1, OK, OK, OK, OK, "imac-1"),
    ], trigger="manual")
    d = client_for(db_path).get("/api/readiness").get_json()
    imac, pi, me = d["targets"]
    assert (imac["name"], imac["overall"], imac["remote_hostname"], imac["checked_ts"]) == ("iMac", "ready", "imac-1", NOW - 100)
    assert imac["steps"]["dry"] == {"ok": True, "detail": "fine"}
    assert pi["overall"] == "partial" and pi["steps"]["dry"]["ok"] is None and "setup-target.sh" in pi["steps"]["dry"]["detail"]
    assert me["steps"]["ping"] is None and me["steps"]["ssh"] is None
    assert d["checked_ts"] == NOW - 100 and d["trigger"] is None  # trigger of the run state, not of the rows


def test_failures_show_as_attention_with_the_reason(db_path):
    bad = StepResult(False, "sudo check failed (exit 1): sudo: a password is required")
    save(db_path, [TargetCheck("iMac", 1, OK, OK, bad, OK)])
    t = client_for(db_path).get("/api/readiness").get_json()["targets"][0]
    assert t["overall"] == "attention" and t["steps"]["sudo"]["ok"] is False
    assert "password is required" in t["steps"]["sudo"]["detail"]


def test_old_verification_becomes_unverified_but_failures_stay_failures(db_path):
    old = NOW - 3 * 24 * 3600
    save(db_path, [TargetCheck("iMac", 1, OK, OK, OK, OK), TargetCheck("pi4-2", 2, OK, StepResult(False, "x"), None, None)], ts=old)
    targets = client_for(db_path).get("/api/readiness").get_json()["targets"]
    assert targets[0]["overall"] == "unverified" and targets[0]["stale"] is True
    assert targets[1]["overall"] == "attention"


def test_staleness_is_off_when_the_schedule_is_off(db_path):
    save(db_path, [TargetCheck("iMac", 1, OK, OK, OK, OK)], ts=NOW - 400 * 24 * 3600)
    t = client_for(db_path, make_cfg(hours=0)).get("/api/readiness").get_json()["targets"][0]
    assert t["overall"] == "ready" and t["stale"] is False


def test_state_running_idle(db_path):
    c = client_for(db_path)
    assert c.get("/api/readiness").get_json()["state"] == "idle"
    set_run(db_path, "running", started_ts=NOW - 3)
    assert c.get("/api/readiness").get_json()["state"] == "running"


def test_a_dead_monitor_never_looks_like_a_running_check(db_path):
    set_run(db_path, "running", started_ts=NOW - 3)
    d = client_for(db_path, now=NOW + 3600).get("/api/readiness").get_json()
    assert d["state"] == "idle" and d["monitor_alive"] is False


def test_no_addresses_in_the_api(db_path):
    save(db_path, [TargetCheck("iMac", 1, OK, OK, OK, OK, "imac-1")])
    text = client_for(db_path).get("/api/readiness").get_data(as_text=True)
    assert "10.10." not in text and '"host"' not in text and "upsshutdown" not in text


def test_panel_is_hidden_data_when_nothing_is_configured(db_path):
    cfg = Config(ups=UpsConfig(host="x"), shutdown=ShutdownConfig(shutdown_self=False))
    assert client_for(db_path, cfg).get("/api/readiness").get_json()["targets"] == []


def test_no_route_changes_anything(db_path):
    c = client_for(db_path)
    for path in ("/", "/api/current", "/api/readiness", "/api/history", "/api/events", "/healthz"):
        assert c.post(path, headers=HEADERS).status_code == 405
    assert c.post("/api/check-now", headers=HEADERS).status_code == 404


def test_page_has_the_readiness_panel_but_no_button(db_path):
    html = client_for(db_path).get("/").get_data(as_text=True)
    for element_id in ("readiness-panel", "rd-body", "rd-summary", "rd-status"):
        assert f'id="{element_id}"' in html
    assert "Check now" not in html and "<button" not in html.split('id="readiness-panel"')[1].split("</section>")[0]


def test_javascript_never_posts_and_never_uses_inner_html():
    text = (settings.STATIC_DIR / "app.js").read_text()
    assert "POST" not in text and "check-now" not in text
    assert "innerHTML" not in text

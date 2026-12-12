import json
from datetime import datetime
from unittest.mock import Mock

import pytest

from panel import jp_daily_schedule as schedule


def test_schedule_is_opt_in_and_runs_once_with_latest_saved_daily_parameters(monkeypatch, tmp_path):
    monkeypatch.setattr(schedule, "_PATH", tmp_path / "daily_schedule.json")
    runner = Mock(is_running=False)
    runner.start.return_value = "jp-test"
    params = Mock(return_value={"steps": ["内番"]})
    open_game = Mock()
    today = datetime(2026, 12, 12, 18, 10)

    assert schedule.tick("jp-config", runner, params, open_game, today) == "disabled"
    schedule.save(True, "18:10")
    assert schedule.tick("jp-config", runner, params, open_game, today.replace(minute=9)) == "early"
    runner.is_running = True
    assert schedule.tick("jp-config", runner, params, open_game, today) == "busy"
    open_game.assert_not_called()
    runner.is_running = False
    assert schedule.tick("jp-config", runner, params, open_game, today.replace(minute=11)) == "started"
    runner.start.assert_called_once_with("jp-daily", "jp-config",
                                         {"steps": ["内番"], "_scheduled_start": True})
    assert schedule.load()["last_run_id"] == "jp-test"
    schedule.save(True, "18:20")
    assert schedule.tick("jp-config", runner, params, open_game, today.replace(minute=20)) == "already"
    assert schedule.tick("jp-config", runner, params, open_game,
                         today.replace(day=13, minute=50)) == "missed"


def test_failed_to_acquire_runner_does_not_claim_the_day(monkeypatch, tmp_path):
    monkeypatch.setattr(schedule, "_PATH", tmp_path / "daily_schedule.json")
    schedule.save(True, "12:10")
    runner = Mock(is_running=False)
    runner.start.side_effect = [None, "started-later"]
    args = ("jp-config", runner, lambda: {}, Mock(), datetime(2026, 12, 12, 12, 10))
    assert schedule.tick(*args) == "busy"
    assert schedule.load()["last_started_day"] is None
    assert schedule.tick(*args) == "started"


def _plan(*times, redispatch=False):
    return {"enabled": True, "times": list(times), "redispatch": redispatch}


def test_legacy_daily_preserved_and_old_client_keeps_expedition(monkeypatch, tmp_path):
    path = tmp_path / "daily_schedule.json"
    monkeypatch.setattr(schedule, "_PATH", path)
    path.write_text(json.dumps({"enabled": True, "time": "13:00", "last_started_day": "2026-12-12"}))
    assert schedule.load()["expedition"]["enabled"] is False
    schedule.save(True, "13:00", _plan("18:00", "08:00", "18:00"))
    saved = schedule.save(False, "14:00")
    assert saved["last_started_day"] == "2026-12-12"
    assert saved["expedition"]["times"] == ["08:00", "18:00"]


@pytest.mark.parametrize("bad", [_plan(), _plan("24:00"), _plan("0:00"), _plan(0), _plan("08:00", redispatch=1)])
def test_bad_expedition_cannot_overwrite_schedule(monkeypatch, tmp_path, bad):
    monkeypatch.setattr(schedule, "_PATH", tmp_path / "daily_schedule.json")
    old = schedule.save(True, "12:00")
    with pytest.raises(ValueError):
        schedule.save(False, "12:00", bad)
    assert schedule.load() == old


def test_expedition_only_no_daily_leak_busy_merge_and_midnight(monkeypatch, tmp_path):
    monkeypatch.setattr(schedule, "_PATH", tmp_path / "daily_schedule.json")
    plan = _plan("10:00", "10:10", "23:50", redispatch=True)
    schedule.save(False, "10:00", plan)
    runner = Mock(is_running=True)
    runner.start.return_value = "collect"
    args = ("jp", runner, Mock(side_effect=AssertionError), Mock())
    now = datetime(2026, 12, 12, 10, 0)
    assert schedule.tick(*args, now) == "busy"
    args[-1].assert_not_called()
    runner.is_running = False
    assert schedule.tick(*args, now.replace(minute=11)) == "started"
    runner.start.assert_called_once_with("jp-daily", "jp", {
        "steps": ["收远征"], "_scheduled_start": True, "expedition_redispatch": True})
    assert schedule.load()["last_started_day"] is None
    assert schedule.load()["expedition"]["last_slot"] == "2026-12-12 10:10"
    schedule.save(False, "10:00", {**plan, "last_slot": None})
    schedule.tick(*args, now.replace(minute=12))
    assert runner.start.call_count == 1
    assert schedule.tick(*args, now.replace(day=13, hour=0)) == "started"
    assert schedule.load()["expedition"]["last_slot"] == "2026-12-12 23:50"
    schedule.tick(*args, now.replace(day=13, minute=40))
    assert runner.start.call_count == 2


@pytest.mark.parametrize("includes", [True, False])
def test_daily_takes_priority_at_same_time(monkeypatch, tmp_path, includes):
    monkeypatch.setattr(schedule, "_PATH", tmp_path / "daily_schedule.json")
    schedule.save(True, "12:00", _plan("12:00", redispatch=True))
    runner = Mock(is_running=False)
    runner.start.return_value = "day"
    settings = {"steps": ["收远征"] if includes else ["内番"], "expedition_redispatch": False}
    args = ("jp", runner, lambda: settings, Mock(), datetime(2026, 12, 12, 12))
    assert schedule.tick(*args) == "started"
    runner.start.assert_called_once_with("jp-daily", "jp", {**settings, "_scheduled_start": True})
    assert schedule.tick(*args) == ("already" if includes else "started")
    assert schedule.tick(*args) == "already"
    assert runner.start.call_count == (1 if includes else 2)


def test_expedition_rollback_and_default_no_redispatch(monkeypatch, tmp_path):
    monkeypatch.setattr(schedule, "_PATH", tmp_path / "daily_schedule.json")
    schedule.save(False, "12:00", _plan("13:00"))
    runner = Mock(is_running=False)
    runner.start.side_effect = [None, "ok"]
    args = ("jp", runner, Mock(), Mock(side_effect=[RuntimeError, None, None]), datetime(2026, 12, 12, 13))
    with pytest.raises(RuntimeError):
        schedule.tick(*args)
    assert schedule.tick(*args) == "busy"
    assert schedule.load()["expedition"]["last_slot"] is None
    assert schedule.tick(*args) == "started"
    assert runner.start.call_args.args[2]["expedition_redispatch"] is False


def test_schedule_api_keeps_expedition_in_jp_mode_only(monkeypatch, tmp_path):
    from fastapi.testclient import TestClient
    from panel import server

    monkeypatch.setattr(schedule, "_PATH", tmp_path / "daily_schedule.json")
    monkeypatch.setattr(server, "_jp_mode", lambda: False)
    monkeypatch.setattr(server, "_ledger_mode", lambda: False)
    client = TestClient(server.app)
    url = "/api/jp-daily-schedule"
    body = {"enabled": False, "time": "12:00", "expedition": _plan("09:00", redispatch=True)}
    assert client.put(url, json=body).status_code == 403
    assert not schedule._PATH.exists()
    monkeypatch.setattr(server, "_jp_mode", lambda: True)
    assert client.put(url, json=body).status_code == 200
    assert client.put(url, json={**body, "expedition": _plan()}).status_code == 400
    assert client.get(url).json()["expedition"] == {
        **body["expedition"], "on_return": False, "last_slot": None, "last_return": None}
    monkeypatch.setattr(server, "_ledger_mode", lambda: True)
    assert client.put(url, json=body).status_code == 403


@pytest.fixture
def live_updates(monkeypatch, tmp_path):
    from touken.jp_ledger import JpLedgerSession
    from touken.netlog import Transaction
    from touken.telemetry import TelemetryStore

    store = TelemetryStore(tmp_path / "jp.db")
    monkeypatch.setattr(schedule, "_PATH", tmp_path / "daily_schedule.json")
    monkeypatch.setattr(schedule, "get_jp_telemetry_store", lambda: store)

    def update(now, *finishes, script="jp_listener"):
        teams = {str(n): {"finished_at": finish} for n, finish in enumerate(finishes, 1)}
        payload = {"now": now, "situation": {"conquest": teams}}
        tx = Transaction(url="/home/index", path="/home/index", method="POST", request_line=None,
                         response_body=json.dumps(payload).encode())
        JpLedgerSession(store, script=script).feed(tx)

    yield update
    store.close()


def test_live_returns_ignore_imports_busy_and_manual_collection(live_updates):
    schedule.save(False, "12:00", {"enabled": False, "on_return": True, "times": [], "redispatch": True})
    runner = Mock(is_running=False)
    runner.start.return_value = "collect"
    args = ("jp", runner, Mock(side_effect=AssertionError), Mock())
    now = datetime(2026, 12, 12, 14, 0, 4, tzinfo=schedule.DISPLAY_TZ)
    live_updates("2026-12-12 14:59:00", "2026-12-12 15:00:03", script="jp_netlog")
    schedule.tick(*args, now)
    runner.start.assert_not_called()
    live_updates("2026-12-12 14:58:00", "2026-12-12 15:00:05")
    schedule.tick(*args, now)
    runner.start.assert_not_called()
    runner.is_running = True
    assert schedule.tick(*args, now.replace(second=6)) == "busy"
    assert schedule.load()["expedition"]["last_return"] is None
    live_updates("2026-12-12 15:00:07")
    runner.is_running = False
    schedule.tick(*args, now.replace(second=8))
    runner.start.assert_not_called()
    live_updates("2026-12-12 15:00:09", "2026-12-12 15:02:00", "2026-12-12 15:03:00")
    runner.is_running = True
    assert schedule.tick(*args, now.replace(minute=2)) == "busy"
    runner.is_running = False
    assert schedule.tick(*args, now.replace(minute=3)) == "started"
    assert schedule.load()["expedition"]["last_return"] == "2026-12-12 14:03:00"
    schedule.tick(*args, now.replace(minute=4))
    runner.start.assert_called_once_with("jp-daily", "jp", {
        "steps": ["收远征"], "expedition_redispatch": True, "_scheduled_start": True})


def test_return_and_fixed_slot_merge_and_follow_manual_replacement(live_updates):
    plan = {**_plan("15:00"), "on_return": True}
    schedule.save(False, "12:00", plan)
    runner = Mock(is_running=False)
    runner.start.return_value = "collect"
    args = ("jp", runner, Mock(), Mock())
    now = datetime(2026, 12, 12, 14, 30, tzinfo=schedule.DISPLAY_TZ)
    live_updates("2026-12-12 14:58:00", "2026-12-12 15:00:00")
    schedule.tick(*args, now)
    runner.start.assert_not_called()
    live_updates("2026-12-12 15:30:00", "2026-12-12 15:32:00")
    live_updates("2026-12-12 15:31:00", "2026-12-12 16:00:00")
    schedule.tick(*args, now.replace(minute=32))
    runner.start.assert_not_called()
    assert schedule.tick(*args, now.replace(hour=15, minute=0)) == "started"
    saved = schedule.save(False, "12:00", {**plan, "last_return": None})
    assert saved["expedition"]["last_slot"] == "2026-12-12 15:00"
    assert saved["expedition"]["last_return"] == "2026-12-12 15:00:00"
    schedule.tick(*args, now.replace(hour=15, minute=1))
    assert runner.start.call_count == 1

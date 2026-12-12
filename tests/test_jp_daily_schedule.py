from datetime import datetime
from unittest.mock import Mock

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

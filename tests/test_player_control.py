from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from fastapi.testclient import TestClient

from panel import daily_autoschedule, day_conductor, inbox_pulse, server, workflow, workflow_waits
from panel.script_runner import ScriptRunner
from touken import player_control
from touken.flows.battle import BattleMixin
from touken.flows.daily import DailyMixin


@pytest.fixture(autouse=True)
def isolated(tmp_path, monkeypatch):
    monkeypatch.setattr(player_control, "PATH", tmp_path / "control.json")
    monkeypatch.setattr(workflow_waits, "PATH", tmp_path / "wait.json")
    monkeypatch.setattr(workflow, "STATUS_DIR", tmp_path)
    monkeypatch.setattr(server, "_ledger_mode", lambda: False)


def test_request_waits_until_worker_exits_and_survives_restart(monkeypatch):
    runner = ScriptRunner()
    runner._proc = SimpleNamespace(poll=lambda: None)
    monkeypatch.setattr(server, "get_runner", lambda *a: runner)
    client = TestClient(server.app)
    url = "/api/scripts/player-control"
    assert client.post(url, json={"hold": True}).json()["player_control"] == "yielding"
    assert BattleMixin()._expedition_takeover_requested()
    assert client.post(url, json={"hold": False}).json()["player_control"] == "yielding"
    runner._proc = None
    assert runner.player_control() == ScriptRunner().player_control() == "player"
    assert ScriptRunner("jp").player_control() == "auto"
    assert client.post(url, json={"hold": "false"}).status_code == 400
    assert client.post("/api/scripts/run", json={"script": "osaka"}).status_code == 409
    runner._spawn = Mock(side_effect=AssertionError)
    assert runner.start("dispatch", "cfg") is None
    runner._spawn.assert_not_called()
    assert daily_autoschedule.maybe_schedule() == "player"
    assert inbox_pulse.maybe_autoscan("cfg", runner) == "player"
    assert client.post(url, json={"hold": False}).json()["player_control"] == "auto"


def test_held_wait_cannot_launch_expire_or_revive_cancelled_job(monkeypatch):
    player_control.set_held(True)
    runner = SimpleNamespace(is_running=False, start=Mock(return_value="new"))
    for key in ("cancel", "keep"):
        assert workflow_waits.park(key, "cfg", {}, 5, dict(reason="expedition", player_hold=True,
                                   remaining_runs=3), "挖地", script="osaka")
    workflow_waits.cancel("cancel")
    workflow_waits.recover()
    workflow_waits.resume_due(10000, runner)
    day_conductor.tick(10000, runner, None, None, "cfg", None)
    runner.start.assert_not_called()
    assert workflow_waits.load()["keep"]["status"] == "waiting"
    assert "交还" in workflow_waits.public_records()[0]["reason"]
    assert "还剩 3 层" in workflow_waits.public_records()[0]["reason"]
    assert workflow_waits.waiting_teams() == {3}
    monkeypatch.setattr("panel.scheduler.load_config", lambda: {"automation": {}, "entries": []})
    player_control.set_held(False)
    workflow_waits.resume_due(10001, runner)
    runner.start.assert_called_once()
    assert runner.start.call_args.args[2]["workflow_wait_root"] == "keep"


def test_reservations_follow_unfinished_steps_and_release_on_cancel(monkeypatch):
    monkeypatch.setattr("touken.custom_formations.load_formations",
                        lambda: [{"id": "fixed", "target_team": 4}])
    plan = [{"type": "yosari", "params": {"team_no": 2}},
            {"type": "daily_sortie", "params": {"sortie_mode": "osaka", "team_no": "preset:fixed"}},
            {"type": "hyakki", "params": {"team_no": 3}}]
    workflow_waits.park("a", "cfg", {}, 5, dict(reason="expedition", nodes=plan, next_index=1), "挖地")
    assert workflow_waits.waiting_teams() == {4}
    workflow_waits.cancel("a")
    assert not workflow_waits.waiting_teams()


def test_osaka_standalone_two_interruptions_keep_floor_and_remaining(monkeypatch):
    monkeypatch.setenv("MAAMARU_SCRIPT", "osaka")
    monkeypatch.setenv("MAAMARU_WORKER", "1")
    calls = []

    class Agent:
        current_location = "本丸"

        def navigate_to_stream(self, dest):
            self.current_location = dest
            yield dest

        def osaka_stream(self, **params):
            calls.append((params["select_floor"], params["target_floor"], params["max_floors"]))
            if len(calls) <= 2:
                self._expedition_takeover_remaining = 7 if len(calls) == 1 else 3
                yield "远征排班请求接管"

    monkeypatch.setattr(server, "_make_agent", lambda _: Agent())
    params = dict(runs=10, team_no=3, select_floor=True, target_floor=99)
    run = server._SCRIPTS["osaka"]["fn"]
    for manual in (True, False):
        player_control.set_held(manual)
        with pytest.raises(workflow.WorkflowPaused) as exc:
            list(run("test", params))
        assert exc.value.resume["player_hold"] is manual
        params.update(workflow_wait_root="root", workflow_resume=exc.value.resume)
    list(run("test", params))
    assert calls == [(True, 99, 10), (True, 99, 7), (True, 99, 3)]


def test_daily_does_not_repeat_completed_steps_or_log_out_while_held(monkeypatch):
    seen = []

    class Agent(DailyMixin):
        config = {}
        _daily_can_park = True

        def _daily_update_gate(self):
            yield "ok"
            return True

        def signin_stream(self):
            seen.append("signin")
            player_control.set_held(True)
            yield "ok"

        def _flush_report(self, *args, **kwargs):
            pass

        def set_progress(self, step):
            pass

    monkeypatch.setattr("touken.flows.daily.time.sleep", lambda _: None)
    agent = Agent()
    list(agent.daily_stream(only=["签到", "内番"], after="shutdown"))
    assert seen == ["signin"]
    assert agent._daily_pending["next_step"] > 0
    assert agent._daily_pending["report"][0][0] == "签到"
    agent._daily_checkpoint = agent._daily_pending
    list(agent.daily_stream(only=["签到", "内番"], after="shutdown"))
    assert seen == ["signin"]


def test_only_matching_manual_victories_reduce_budget(monkeypatch):
    player_control.set_held(False)
    until = player_control.PATH.stat().st_mtime
    since = until - 120

    def victory(t, name):
        return dict(endpoint="/battle/battle", direction="S->C", status=200,
                    payload=dict(status=0, now_time=t, koban=dict(is_boss_defeat=True), enemy=dict(name=name)))

    match = victory(since + 2, "地下99层")
    events = [match, match, victory(since, "地下99层"), victory(until + 1, "地下99层"),
              victory(since + 5, "地下98层"), victory(since + 6, "敌军")]
    monkeypatch.setattr("touken.game_state.available_events", lambda _: events)
    resume = dict(manual_at=since, remaining_runs=7)
    params = dict(select_floor=True, target_floor=99)
    assert player_control.manual_rounds(None, "osaka", params, resume) == 1
    assert player_control.manual_rounds(None, "osaka", {}, resume) == 3
    assert player_control.manual_rounds(None, "osaka", {}, dict(resume, remaining_runs=2)) == 2
    assert player_control.manual_rounds(None, "osaka", {}, {}) == 0
    assert player_control.manual_rounds(None, "daily_sortie", dict(sortie_mode="osaka",
        osaka_select_floor=True, osaka_target_floor=99), resume) == 1


def test_yosari_manual_target_met_does_not_launch_another_sortie(monkeypatch):
    player_control.set_held(False)
    now = player_control.PATH.stat().st_mtime - 20
    monkeypatch.setenv("MAAMARU_SCRIPT", "yosari")
    monkeypatch.setenv("MAAMARU_WORKER", "1")
    monkeypatch.setattr(server, "_make_agent", lambda _: SimpleNamespace())
    rows = [(now, dict(node=node, started=now - 30, team=4, completed=complete))
            for node, complete in [("1-3", True), ("1-4", False), ("1-4", True)]]
    monkeypatch.setattr("touken.training_history.observations", lambda _: rows)
    resume = dict(standalone="yosari", manual_at=now-100, remaining_runs=1)
    params = dict(workflow_wait_root="qa", workflow_resume=resume, runs=3, map_no=4)
    output = list(server._SCRIPTS["yosari"]["fn"]("qa", params))
    assert len(output) == 1 and "剩余 0 次" in output[0]
    assert params["runs"] == 3


def test_osaka_handoff_end_to_end_without_device(monkeypatch):
    import json
    from test_osaka_flow import OsakaFlow

    monkeypatch.setenv("MAAMARU_SCRIPT", "osaka")
    monkeypatch.setenv("MAAMARU_WORKER", "1")
    monkeypatch.setattr("touken.flows.osaka.time.sleep", lambda _: None)
    monkeypatch.setattr("panel.script_runner.get_store", Mock())
    monkeypatch.setattr("panel.script_runner._telemetry_for_script", Mock())
    monkeypatch.setattr("panel.scheduler.load_config", lambda: {"automation": {}, "entries": []})
    flows = []
    selected = []

    def make_agent(_):
        agent = OsakaFlow([True])
        agent._read_osaka_floor = lambda cfg: 1
        agent._select_osaka_floor = lambda cfg, n: selected.append(n) or n

        def handoff():
            if len(flows) == 1:
                player_control.set_held(True)
            return player_control.held()
        agent._expedition_takeover_requested = handoff
        flows.append(agent)
        return agent

    monkeypatch.setattr(server, "_make_agent", make_agent)
    params = dict(runs=2, team_no=3, select_floor=True, target_floor=99, auto_equip=False)
    run = server._SCRIPTS["osaka"]["fn"]
    with pytest.raises(workflow.WorkflowPaused) as exc:
        list(run("cfg", params))
    runner = ScriptRunner()
    line = "@@MAAMARU_WORKFLOW_WAIT@@" + json.dumps(dict(config_path="cfg", params=params,
              resume=exc.value.resume, wake_at=1))
    proc = SimpleNamespace(stdout=[line], wait=lambda: 44)
    runner._proc = proc
    runner._pump(proc, "root", "osaka")
    assert runner.last_run_result == ("root", "waiting")
    assert workflow_waits.waiting_teams() == {3}
    assert workflow_waits.load()["root"]["params"]["workflow_resume"]["remaining_runs"] == 1
    assert "重进时选第 99 层，还剩 1 次" in workflow_waits.public_records()[0]["reason"]
    player_control.set_held(False)
    start = Mock(return_value="next")
    workflow_waits.resume_due(10, SimpleNamespace(is_running=False, start=start))
    script, cfg, settings = start.call_args.args
    assert script == "osaka"
    list(run(cfg, settings))
    assert selected == [99, 99]
    assert [f._osaka_floors_total for f in flows] == [1, 1]

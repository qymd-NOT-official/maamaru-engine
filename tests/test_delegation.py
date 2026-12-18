import copy

import pytest

from panel import delegation, scheduler, server, workflow
from touken.flow_control import FlowAborted


@pytest.fixture(autouse=True)
def data(monkeypatch):
    nodes = [{"type": k, "params": {}} for k in
             ("login", "practice", "forge", "auto_activity", "task_rewards", "logout")]
    nodes.insert(3, {"type": "yosari", "params": {"team_no": 4, "auto_refill": True}})
    monkeypatch.setattr(workflow, "find_preset", lambda _: {"nodes": nodes, "after": "shutdown"})
    monkeypatch.setattr(delegation, "current_event", lambda: ("hyakki", "week1"))
    monkeypatch.setattr(server, "_load_panel_settings", lambda: {"params": {
        "hyakki": {"auto_refill": True}, "sortie": {"repair_threshold": "medium"}}})
    monkeypatch.setattr(scheduler, "load_config", lambda: {
        "common_plan": [{"team_no": i, "enabled": True, "map_code": "x"} for i in range(2, 6)],
        "automation": {"enabled": True, "mode": "preset", "teams": [5]}})
    monkeypatch.setattr(scheduler, "find_map", lambda _: {"name": "测试", "era": 1, "slot": 1})
    return nodes


def test_only_activity(data):
    original = copy.deepcopy(data)
    plan, summary = delegation.build({"goals": ["event"], "eventRuns": 2})
    assert [n["type"] for n in plan["nodes"]] == ["boot_emulator", "login", "hyakki", "task_rewards"]
    assert plan["nodes"][-2]["params"]["auto_equip"] is True
    assert "用库存补空位" in summary["details"]["event"][0]
    assert plan["nodes"][-2]["params"]["auto_refill"] is False
    assert plan["nodes"][-2]["params"]["runs"] == 2
    assert summary["ready"] and not plan["daily_mode"] and plan["after"] == "none"
    assert data == original


@pytest.mark.parametrize("requested,expected", [(1, 6), (12, 12)])
def test_merge_and_reserve(data, requested, expected):
    plan, summary = delegation.build({"goals": sorted(delegation.GOALS), "eventRuns": requested})
    assert [n["type"] for n in plan["nodes"]] == [
        "boot_emulator", "login", "expedition", "practice", "forge", "yosari", "hyakki",
        "sortie", "task_rewards"]
    p = {n["type"]: n["params"] for n in plan["nodes"]}
    assert p["hyakki"]["runs"] == expected
    assert p["yosari"]["runs"] == 3 and p["yosari"]["auto_refill"] is False
    assert data[3]["params"]["auto_refill"] is True
    assert p["sortie"]["repair_threshold"] == "medium"
    assert summary["details"]["expedition"] == ["收取归来奖励"]
    assert server._daily_plan_inputs({"expedition": p["expedition"]})[4] == []


def test_expedition_only():
    plan, _ = delegation.build({"goals": ["expedition"]})
    routes = server._daily_plan_inputs({"expedition": plan["nodes"][-2]["params"]})[4]
    assert [r["team_no"] for r in routes] == [2, 3, 4]


def test_unavailable(monkeypatch):
    monkeypatch.setattr(delegation, "current_event", lambda: None)
    assert not delegation.build({"goals": ["event"]})[1]["ready"]
    assert delegation.build({"goals": ["daily"]})[1]["ready"]
    assert not delegation.build({"goals": []})[1]["ready"]


def test_worker_rechecks_and_passes_floor(monkeypatch):
    monkeypatch.setattr(delegation, "current_event", lambda: ("osaka", "week1"))
    choices = {"goals": ["event"], "floor": 81}
    params = {"workflow_id": delegation.ID, "choices": choices,
              "signature": delegation.build(choices)[1]["signature"]}
    captured = []

    def run(path, plan, **kwargs):
        captured.extend(plan)
        yield "started"

    monkeypatch.setattr(workflow, "run_workflow", run)
    assert list(server._build_workflow("unused", params)) == ["started"]
    assert captured[-2]["params"]["target_floor"] == 81
    assert captured[-2]["params"]["select_floor"] is True
    monkeypatch.setattr(delegation, "current_event", lambda: ("osaka", "week2"))
    with pytest.raises(FlowAborted):
        list(server._build_workflow("unused", params))


@pytest.mark.parametrize("bad", [0, 100, True, "1", 1.5])
def test_reject_invalid_count(bad):
    with pytest.raises(ValueError):
        delegation.build({"goals": ["training"], "loops": bad})


def test_one_off_yosari_switch_releases_the_old_team(data):
    choices = {"goals": ["daily", "expedition"], "yosariTeam": 3}
    plan, _ = delegation.build(choices)
    p = {n["type"]: n["params"] for n in plan["nodes"]}
    assert p["yosari"]["team_no"] == 3
    assert data[3]["params"]["team_no"] == 4
    routes = server._daily_plan_inputs({"expedition": p["expedition"]})[4]
    assert [r["team_no"] for r in routes] == [4]


def test_preview_rejects_changed_plan_and_does_not_run_in_ledger(monkeypatch):
    from fastapi.testclient import TestClient
    monkeypatch.setattr(server, "_jp_mode", lambda: False)
    monkeypatch.setattr(server, "_ledger_mode", lambda: False)
    client = TestClient(server.app)
    choices = {"goals": ["event"]}
    preview = client.post("/api/delegation/preview", json=choices).json()
    choices["eventRuns"] = 10
    response = client.post("/api/scripts/run", json={"script": "workflow", "params": {
        "workflow_id": delegation.ID, "signature": preview["signature"], "choices": choices}})
    assert response.status_code == 409
    monkeypatch.setattr(server, "_ledger_mode", lambda: True)
    assert client.post("/api/delegation/preview", json=choices).status_code == 403
    monkeypatch.setattr(server, "_jp_mode", lambda: True)
    monkeypatch.setattr(server, "_ledger_mode", lambda: False)
    assert client.post("/api/delegation/preview", json=choices).status_code == 403


@pytest.mark.parametrize("goals", [["daily"], ["event"], ["training"], ["expedition"], sorted(delegation.GOALS)])
def test_reward_check_once_after_all_goals(data, goals):
    data.extend([{"type": "task_rewards", "params": {}}, {"type": "snapshot", "params": {}}])
    nodes = delegation.build({"goals": goals})[0]["nodes"]
    kinds = [n["type"] for n in nodes]
    assert kinds.count("task_rewards") == 1
    assert kinds[kinds.index("task_rewards") + 1:] == (["snapshot"] if "daily" in goals else [])

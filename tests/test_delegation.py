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


def test_today_merges_once_and_rechecks_before_start(tmp_path, monkeypatch):
    from panel import daily_progress
    from touken.sword_receipts import build_receipts, write_receipts
    from touken.telemetry import TelemetryStore
    from datetime import datetime
    now = datetime.fromisoformat("2026-12-19T09:00:00+08:00").timestamp()
    window = dict(start_at=now - 86400, end_at=now + 86400, event_key="week1")
    monkeypatch.setattr(delegation, "_event_sources", lambda: ({}, []))
    monkeypatch.setattr(delegation.scheduled_gameplay, "event_window", lambda *a: window)
    monkeypatch.setattr(daily_progress, "LOG_DIR", tmp_path)
    monkeypatch.setattr(daily_progress, "time", type("Clock", (), {"time": lambda: now}))
    store = TelemetryStore(tmp_path / "telemetry.db")

    def response(ep, offset, **data):
        return dict(direction="S->C", endpoint=ep, status=200,
                    payload=dict(now_time=now - 1000 + offset, status=0, **data))

    events = [response("/login/start", 0, secretary=1),
              response("/sally", 1, event={"5": dict(event_id=5, raid={"time": 2}, **window)})]
    def add_round(i):
        events.extend([response("/sally/raid_sally", i), response("/battle/battle", i + 1, result={"exp": 1}),
                       response("/sally/eventreturn", i + 2)])
        write_receipts(store, build_receipts(events))

    for i in (10, 110, 210, 310):
        add_round(i)
    choices = dict(goals=["daily", "event", "training"], eventMode="today", eventRuns=12, loops=7)
    plan, summary = delegation.build(choices)
    runs = {n["type"]: n["params"].get("runs") for n in plan["nodes"]}
    assert (runs["hyakki"], runs["sortie"], runs["yosari"]) == (8, 7, 3)
    assert summary["progress"][-1]["confirmed"] == 4
    assert summary["todayTarget"] == 12
    params = dict(choices=choices, signature=summary["signature"])
    assert delegation.verified(params) == plan
    assert delegation.build(dict(choices, eventRuns=2))[1]["progress"][-1]["remainingMax"] == 2
    add_round(410)
    # 新版预览携带原上限，交给执行时逐块缩减；无上限的旧请求仍需刷新。
    approved = dict(params, limits=summary["limits"])
    assert delegation.verified(approved) == plan
    with pytest.raises(ValueError):
        delegation.verified(dict(approved, limits=dict(approved["limits"], eventRuns=9)))
    with pytest.raises(ValueError, match="刷新"):
        delegation.verified(params)
    assert delegation.build(choices)[1]["progress"][-1]["remainingMax"] == 7
    only = dict(choices, goals=["event"], eventRuns=5)
    done, summary = delegation.build(only)
    assert summary["ready"] and [n["type"] for n in done["nodes"]] == ["boot_emulator", "login", "task_rewards"]
    write_receipts(store, build_receipts([response("/login/start", 500, secretary=1)]))
    assert not delegation.build(only)[1]["ready"]
    other, summary = delegation.build(choices)
    assert summary["ready"] and summary["progress"][-1]["confirmed"] is None
    assert "hyakki" not in [n["type"] for n in other["nodes"]]
    assert delegation.build(dict(only, eventMode="extra", eventRuns=2))[0]["nodes"][-2]["params"]["runs"] == 2


def test_today_does_not_fall_back_to_full_runs(monkeypatch):
    monkeypatch.setattr(delegation, "current_event", lambda: ("osaka", "week2"))
    choices = dict(goals=["event"], eventMode="today", eventRuns=12)
    assert not delegation.build(choices)[1]["ready"]
    with pytest.raises(ValueError):
        delegation.build(dict(choices, eventMode="unexpected"))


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
        "workflow_id": delegation.ID, "signature": preview["signature"], "choices": choices,
        "limits": preview["limits"]}})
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

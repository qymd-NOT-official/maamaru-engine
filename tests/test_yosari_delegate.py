from types import SimpleNamespace
from panel import yosari_delegate as auto
from panel import activity_automation as aa
from panel import delegation, workflow


def body():
    return {"party": {"2": {"status": "1", "slot": {
        str(n): {"serial_id": n} for n in range(1, 7)}}},
        "sword": {str(n): {"sword_id": 1, "hp": 33, "hp_max": 33} for n in range(1, 7)}}


def test_no_switch_for_scratch_or_permitted_injury(monkeypatch):
    monkeypatch.setattr(auto.youzu_log, "_sword_name", lambda *args: "鹤丸国永·极")
    state = body()
    settings = {"repair_threshold": "medium", "repair_on_injury": "repair_stop"}
    state["sword"]["1"]["hp"] = 31
    assert not auto.blocked(state, 2, settings, ["鹤丸国永"])
    state["sword"]["1"]["hp"] = 15
    assert not auto.blocked(state, 2, settings, [])
    assert "中伤" in auto.blocked(state, 2, settings, ["鹤丸国永"])
    assert not auto.blocked(state, 2, {"repair_threshold": "heavy"}, ["鹤丸国永"])
    state["sword"]["1"]["hp"] = 3
    assert auto.blocked(state, 2, {"repair_threshold": "heavy"}, [])


def test_explicit_team_or_preset_disables_switch(monkeypatch):
    from panel import server
    saved = {"type": "yosari", "params": {"team_no": 2, "map_no": 4}}
    monkeypatch.setattr(workflow, "find_preset", lambda _: {"nodes": [saved]})
    monkeypatch.setattr(server, "_load_panel_settings", lambda: {})
    monkeypatch.setattr(delegation, "current_event", lambda: ("hyakki", "x"))
    def build(**kw):
        plan, _ = delegation.build(dict(goals=["daily","training"], **kw))
        return plan["nodes"][2]["params"]
    assert build()["delegate_reserved"] == [1, 3]
    assert not build(yosariTeam=2).get("delegate_fallback")
    assert "delegate_fallback" not in saved["params"]
    saved["params"]["team_no"] = "preset:x"
    monkeypatch.setattr(server, "_resolve_team", lambda *args: (2, {"name":"x"}, None))
    assert not build().get("delegate_fallback")


def test_live_state_beats_old_estimate(monkeypatch):
    def fresh(*args):
        yield from ()
        return body()
    monkeypatch.setattr(aa, "_pending", lambda: None)
    monkeypatch.setattr(auto, "fresh_body_stream", fresh)
    settings = {"team_no": 2, "map_no": 4}
    host = SimpleNamespace(config={})
    assert list(auto.run(host, "", settings, lambda a,p,s: iter([s]))) == [settings]


def test_replacement_respects_ownership_and_only_changes_bench_slots(monkeypatch):
    state = body()
    state["party"]["4"] = {"status": "1", "slot": {
        str(i): {"serial_id": i + 6} for i in range(1, 7)}}
    state["equip"] = {}
    archive = {"entries": []}
    monkeypatch.setattr(auto.sword_db, "find_game_sword", lambda n: (
        str(n), {"type": "短刀", "slots": 1, "name_zh": f"刀{n}"}, "kiwame"))
    for i in range(7, 14):
        row = dict(sword_id=i, hp=40, hp_max=40, fatigue=90, level=99, status="0")
        state["sword"][str(i)] = row
        archive["entries"].append(dict(serial_id=i, observation_id=f"youzu:{i}",
            sword_catalog_id=str(i), form_status="kiwame", name_zh=f"刀{i}"))
        if i != 7:
            for k in (1, 2):
                row[f"equip_serial_id{k}"] = i*10+k
                state["equip"][str(i*10+k)] = dict(serial_id=i*10+k, equip_id=30, soldier=6)
    settings = dict(team_no=2, map_no=4)
    pick = lambda: auto.choose(state, settings, [], set(), [], archive)
    plan = pick()
    assert plan["team"] == 4 and plan["restore"]
    assert plan["changes"]["1"]["observation_id"] == "youzu:13"
    assert plan["original"]["1"]["observation_id"] == "youzu:7"
    assert len(plan["changes"]) == 1
    assert not auto.choose(state, settings, [], {4}, [], archive)
    settings["delegate_reserved"] = [4]
    assert not pick()
    settings["delegate_reserved"] = []
    archive["entries"][0]["observation_id"] = "unknown"
    assert not pick()


def test_fallback_cannot_buy_rotate_or_repair(monkeypatch):
    def fresh(*args):
        yield from ()
        return state
    monkeypatch.setattr(aa, "_pending", lambda: None)
    monkeypatch.setattr(auto, "fresh_body_stream", fresh)
    state = body()
    state["sword"]["1"]["hp"] = 15
    monkeypatch.setattr(auto.youzu_log, "_sword_name", lambda *args: "鹤丸国永·极")
    monkeypatch.setattr(auto, "choose", lambda *a: {"team": 4, "reason": "替补"})
    monkeypatch.setattr(auto.training_history, "recent", lambda: [])
    monkeypatch.setattr(auto.sword_archive, "get_sword_archive", lambda: {})
    monkeypatch.setattr(auto.scheduler, "managed_teams", set)
    monkeypatch.setattr(aa, "execute_lineup", lambda a, p, call, script, settings, path:
                        call(script, a, settings, path))
    settings = dict(team_no=2, map_no=4, runs=2, auto_equip=True, rotate_captain=True,
                    auto_refill=True, repair_on_injury="repair_stop")
    host = SimpleNamespace(config={"repair": {"blacklist": ["鹤丸国永"]}})
    notice, result = list(auto.run(host, "", settings, lambda a,p,s: iter([s])))
    assert "中伤" in notice and not workflow._is_fail(notice)
    assert result["team_no"] == 4 and result["runs"] == 2
    assert not result["auto_equip"] and not result["rotate_captain"] and not result["auto_refill"]
    assert result["repair_on_injury"] == "stop"
    assert settings["team_no"] == 2


def test_failed_sortie_can_return_loan_without_touching_other_slots(monkeypatch, tmp_path):
    import pytest
    from touken.flow_control import FlowAborted
    monkeypatch.setattr(aa, "_PENDING", tmp_path / "loan.json")
    state = body()
    lineup = aa._lineup(state, 2)
    plan = dict(team=2, before=lineup, after={**lineup, "1": "9"},
                original={"1": {"observation_id": "youzu:1"}},
                changes={"1": {"observation_id": "youzu:9"}},
                mode="异去", restore=True, decision_id="test")
    def fresh(*args):
        yield from ()
        return state
    def apply(agent, record, *, preserve_unselected):
        assert preserve_unselected and set(record["slots"]) == {"1"}
        value = record["slots"]["1"]["observation_id"].split(":")[1]
        state["party"]["2"]["slot"]["1"]["serial_id"] = value
        yield from ()
        return True
    def dispatch(*args):
        raise FlowAborted("模拟出阵异常")
    monkeypatch.setattr(aa, "fresh_body_stream", fresh)
    monkeypatch.setattr(aa.custom_formations, "apply_formation_preset_stream", apply)
    monkeypatch.setattr(aa, "_verify", lambda a,t,x: aa._lineup(state,t) == x)
    agent = SimpleNamespace(current_location="本丸", navigate_to_stream=lambda _: iter(()))
    with pytest.raises(FlowAborted):
        list(aa.execute_lineup(agent, plan, dispatch, "yosari", {}, "unused"))
    assert aa._pending() and aa._lineup(state, 2) == plan["after"]
    list(aa.recover_current(agent))
    assert not aa._pending() and aa._lineup(state, 2) == lineup

from types import SimpleNamespace

import pytest

from panel import activity_automation as activity


def party(members):
    return {
        "party": {"1": {"status": "1", "slot": {
            str(i): {"serial_id": serial} for i, serial in enumerate(members, 1)
        }}},
    }


def test_plan_accepts_live_numeric_strings_and_avoids_other_teams(monkeypatch):
    body = party("123456")
    body["party"]["2"] = party(["8", None, None, None, None, None])["party"]["1"]
    body["sword"] = {str(i): {"status": "0", "hp": "33", "hp_max": "33",
                             "level": "99", "sword_id": str(i), "fatigue": "49"}
                     for i in range(1, 9)}
    body["sword"]["6"]["hp"] = "30"
    entries = [{"serial_id": str(i), "observation_id": f"youzu:{i}", "level": 99,
                "name_zh": f"刀{i}", "form_status": "normal", "sword_catalog_id": i}
               for i in range(1, 9)]
    monkeypatch.setattr(activity.sword_db, "find_game_sword",
                        lambda i: (i, {"name_zh": f"刀{i}"}, "normal"))
    monkeypatch.setattr(activity, "archive_to_roster", lambda archive: archive["entries"])

    def recommend(event, rows):
        assert [row["serial_id"] for row in rows] == list("123457")
        return {"formation": {"candidates": [
            {"name": row["name_zh"], "level": row["level"], "form": row["form_status"]}
            for row in rows
        ]}}

    monkeypatch.setattr(activity.event_briefing, "build_briefing", recommend)
    plan, reason = activity._plan(body, 1, {"recommended_level": 50},
                                  {"done": True, "entries": entries}, True)
    assert reason is None
    assert plan["after"]["6"] == "7"
    assert plan["original"]["6"]["observation_id"] == "youzu:6"


@pytest.mark.parametrize(("script", "restore", "tickets", "expected_team", "missing"), [
    ("hyakki", True, 3, 1, False), ("hyakki", False, None, 1, False),
    ("edocastle", True, None, 4, False), ("edocastle", False, None, 4, False),
    ("hyakki", True, 3, 1, True), ("hyakki", True, 2, 1, False),
])
def test_run_selects_correct_team_and_only_restores_when_enabled(
        monkeypatch, tmp_path, script, restore, tickets, expected_team, missing):
    monkeypatch.setattr(activity, "_PENDING", tmp_path / "restore.json")
    selection = (script, "open")
    monkeypatch.setattr(activity, "_select_activity", lambda _: selection)
    monkeypatch.setattr(activity.sword_archive, "get_sword_archive", dict)
    before, after = dict(zip("123456", "123456")), dict(zip("123456", "123457"))
    calls, observed = [], before.copy()
    agent = SimpleNamespace(current_location="本丸", config={"edocastle": {"configured": True}})

    def navigate(location):
        agent.current_location = location
        yield location

    def tokens():
        yield "查令牌"
        return tickets

    def enter(config):
        yield "查江户城入口"
        return True

    def fresh(host, team):
        yield "读编队"
        return {"party": {str(team): party(list(observed.values()))["party"]["1"]},
                "sword": {"7": {"sword_id": "3", "equip_serial_id1": None if missing else "21"}}}

    def plan(body, team, event, archive, should_restore):
        assert team == expected_team
        return {"team": team, "before": before, "after": after,
                "changes": {"6": "7"}, "original": {"6": "6"}}, None

    def apply(host, record, *, preserve_unselected):
        assert preserve_unselected
        calls.append(("apply", record["target_team"], record["slots"]))
        observed.update(record["slots"])
        yield "换好了"
        return True

    def dispatch(script, agent, params, path):
        calls.append((script, params["team_no"]))
        assert params["runs"] == 1
        if tickets == 2:
            raise RuntimeError("断线")
        yield "打完了"

    agent.navigate_to_stream = navigate
    agent.hyakki_available_tokens_stream = tokens
    agent._open_edocastle_entry = enter
    monkeypatch.setattr(activity, "fresh_body_stream", fresh)
    monkeypatch.setattr(activity, "_plan", plan)
    monkeypatch.setattr(activity, "_verify", lambda host, team, expected: observed == expected)
    monkeypatch.setattr(activity.custom_formations, "apply_formation_preset_stream", apply)
    records = []
    agent.record_event = lambda kind, **payload: records.append(payload)
    stream = activity.run(agent, {"team_no": "4", "restore_formation": restore}, "", dispatch, None)
    if tickets == 2:
        with pytest.raises(RuntimeError, match="断线"):
            list(stream)
        assert activity._pending() and observed == after
        messages = list(activity.recover_current(agent))
        assert [r["status"] for r in records] == ["planned", "verified", "interrupted", "restored"]
        assert len({r["decision_id"] for r in records}) == 1
    else:
        messages = list(stream)
    if missing:
        assert not calls and not activity._pending()
        assert activity.report_status(messages[-1], None).startswith("⏭")
        assert "三日月宗近刀装未满" in messages[-1]
        return
    if script == "hyakki" and tickets is None:
        assert not calls
        return
    assert calls[:2] == [("apply", expected_team, {"6": "7"}), (script, expected_team)]
    assert observed == (before if restore else after)
    assert activity._pending() is None


@pytest.mark.parametrize("moved_to_other_team", [False, True])
def test_recovery_respects_manual_changes(monkeypatch, tmp_path, moved_to_other_team):
    before, after = dict(zip("123456", "123456")), dict(zip("123456", "123457"))
    checkpoint = {"team": 1, "before": before, "after": after,
                  "original": {"6": "6"}, "status": "pending"}
    monkeypatch.setattr(activity, "_PENDING", tmp_path / "restore.json")
    activity._save_pending(checkpoint)

    def fresh(agent, team):
        yield "读编队"
        body = party("123457" if moved_to_other_team else "123459")
        if moved_to_other_team:
            body["party"]["2"] = party(["6", None, None, None, None, None])["party"]["1"]
        return body

    monkeypatch.setattr(activity, "fresh_body_stream", fresh)
    step = activity._restore(None, activity._pending())
    assert next(step) == "读编队"
    assert "保留游戏里的现状" in next(step)
    with pytest.raises(StopIteration) as done:
        next(step)
    assert done.value.value is True
    assert activity._pending() is None

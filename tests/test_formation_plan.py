import pytest

from panel import formation_workflow as wf
from touken.formation_plan import Conflict, plan_moves


def test_free_member_first_then_release_other_slot():
    current = {(1, 1): "a", (1, 2): "b"}
    moves = plan_moves(current, 1, {1: "b", 2: "c"}, {1})
    assert [m.serial for m in moves] == ["c", "b"]
    assert not plan_moves(current, 1, {2: "b"}, {1})
    with pytest.raises(Conflict, match="未指定"):
        plan_moves(current, 1, {1: "b"}, {1, 2}, allow=True)


@pytest.mark.parametrize("allow,ready,reserved,slot", [
    (False, {1, 2}, (), 2), ("true", {1, 2}, (), 2),
    (True, {1}, (), 2), (True, {1, 2}, (2,), 2), (True, {1, 2}, (), 1),
])
def test_no_partial_plan_if_later_slot_is_protected(allow, ready, reserved, slot):
    with pytest.raises(Conflict):
        plan_moves({(2, slot): "b"}, 1, {1: "a", 2: "b"}, ready,
                   allow=allow, reserved=reserved)


def test_cycle_uses_only_unreserved_empty_team_then_restores_it():
    current = {(1, 1): "a", (1, 2): "b", (1, 3): "c", (2, 1): "d"}
    desired = {1: "c", 2: "a", 3: "b"}
    with pytest.raises(Conflict):
        plan_moves(current, 1, desired, {1, 2, 3}, allow=True, reserved={3})
    moves = plan_moves(current, 1, desired, {1, 2, 3, 4}, allow=True, reserved={3})
    assert moves[0].dest == (4, 1)
    for move in moves:
        current = move.after(current)
    assert current == {(1, 1): "c", (1, 2): "a", (1, 3): "b", (2, 1): "d"}


def test_reserves_future_teams_defaults_and_schedule(monkeypatch):
    from panel import scheduler
    monkeypatch.setattr(scheduler, "managed_teams", lambda: {5})
    records = [{"id": str(i), "target_team": i, "slots": {"1": {"observation_id": "youzu:8"}}}
               for i in [1, 2]]
    monkeypatch.setattr(wf.custom_formations, "load_formations", lambda: records)
    records[1]["slots"]["1"]["observation_id"] = "youzu:9"
    steps = [("apply_formation_preset", {"preset_id": "1", "allow_cross_team": True}),
             ("sortie", {"team_no": "preset:2"}), ("practice", {}),
             ("expedition", {"enabled_4": True})]
    registry = {k: {} for k, _ in steps}
    registry["practice"] = {"params": [{"key": "team_no", "default": "3"}]}
    assert wf.reservations(steps, registry)[0] == {2, 3, 4, 5}
    records[1]["slots"]["1"]["observation_id"] = "youzu:8"
    steps[1] = ("apply_formation_preset", {"preset_id": "2", "allow_cross_team": True})
    steps.append(("sortie", {"team_no": "1"}))
    with pytest.raises(Conflict, match="同一振"):
        wf.reservations(steps, registry)


def test_jp_workflow_cannot_pull_future_expedition_team(monkeypatch):
    from panel import jp_workflow
    from touken.jp_formation_preset import selection_key
    preset = {"id": "pf1", "target_team": 1, "slots": {"2": {"observation_id": "jp:12"}}}
    monkeypatch.setattr(wf.custom_formations, "load_formations", lambda server: [preset])
    monkeypatch.setattr(jp_workflow.jp_daily, "_home", lambda **_: None)
    settings = {"preset_id": selection_key(preset), "allow_cross_team": True}
    steps = [("jp-formation-preset", "套用", settings), ("jp-expedition", "派遣", {"team_no": "2"})]
    seen = []
    def run(path, params):
        seen.append(params)
        return []
    list(jp_workflow.run(steps, None, {s: {"fn": run} for s, _, _ in steps}))
    assert seen[0]["_reserved"] == {2}
    assert "_reserved" not in settings


def test_cn_failed_preset_does_not_continue_even_at_home(monkeypatch):
    from panel import workflow
    from types import SimpleNamespace
    monkeypatch.setattr(workflow, "_flush_report", lambda *args, **kw: None)
    monkeypatch.setattr(wf.custom_formations, "load_formations", lambda: [])
    agent = SimpleNamespace(current_location="本丸")
    nodes = [{"type": "apply_formation_preset", "params": {"preset_id": "missing"}},
             {"type": "login", "params": {}}]
    log = []
    with pytest.raises(workflow.WorkflowFailed):
        log.extend(workflow.run_workflow("cfg", nodes, lambda _: agent, notify_report=False))
    assert any("预设未完成" in line for line in log)
    assert not any("▶ 第 2 块" in line for line in log)


@pytest.mark.parametrize("source_emptied", [True, False])
def test_cn_editor_verifies_transfer_before_next_click(monkeypatch, source_emptied):
    from unittest.mock import Mock
    from touken import selection_identity as evidence
    from touken.flows import formation_editor as editor
    from types import SimpleNamespace

    def navigate(dest):
        host.current_location = dest
        yield dest

    def ensure(team, slot, entry, **kwargs):
        calls.append((team, slot))
        yield "换人"
        return {"result": editor.CHANGED}

    calls = []
    host = SimpleNamespace(navigate_to_stream=navigate, device=Mock(),
                           ensure_team_member_stream=ensure)
    slots = {"2": {"observation_id": "youzu:11"}, "3": {"observation_id": "youzu:12"}}
    initial = {(2, 3): "11"}
    def plan(events, now, team, records, allow, reserved):
        return initial, plan_moves(initial, team, {2: "11", 3: "12"}, {1, 2},
                                   allow=allow, reserved=reserved)
    after = {(1, 2): "11"}
    if not source_emptied:
        after.update(initial)
    monkeypatch.setattr(editor.time, "sleep", lambda _: None)
    monkeypatch.setattr(evidence, "client_events", lambda _: [])
    monkeypatch.setattr(evidence, "formation_moves", plan)
    monkeypatch.setattr(evidence, "formation_snapshot", Mock(side_effect=[
        (after, {1, 2}), ({(1, 2): "11", (1, 3): "12"}, {1, 2})]))
    stream = editor.FormationEditorMixin.apply_preset_formation_stream(
        host, 1, slots, allow_cross_team=True)
    with pytest.raises(StopIteration) as stopped:
        while True:
            next(stream)
    assert stopped.value.value is source_emptied
    assert calls == ([(1, 2), (1, 3)] if source_emptied else [(1, 2)])

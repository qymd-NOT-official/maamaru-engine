from types import SimpleNamespace

import pytest

from panel import delegation, delegation_limits as limits, workflow, server
from test_training_history import event, sortie


@pytest.fixture
def day(monkeypatch):
    import time
    start = limits.day_start(time.time()) - 86400
    data = [event("/home", start-10)]
    monkeypatch.setattr(limits, "available_events", lambda _: data)
    monkeypatch.setattr(limits, "time", SimpleNamespace(time=lambda: start+3600))
    return start, data, dict(day=start, recorded={})


def test_confirmed_consumption_only_and_no_change_to_preset(day):
    start, rows, budget = day
    forge = dict(times=3, recipe_charcoal=700)
    rows.extend([event("/forge/startmultiple", start-1, multiple=[2]),
                 event("/forge/complete", start+2, sword={}),
                 event("/forge/startmultiple", start+5, multiple=[1])])
    actual, _ = limits.adjust(None, "forge", forge, budget)
    assert actual == dict(times=2, recipe_charcoal=700)
    assert forge["times"] == 3
    assert limits.adjust(None, "forge", dict(forge_limited="true", ten_batches=1), budget)[0] is None
    rows.extend([event("/forge/fastmultiple", start+7, finish_count=1),
                 event("/forge/startmultiple", start+8, multiple=[3])])
    assert limits.adjust(None, "forge", forge, budget)[1].startswith("✓")
    for kind, ep, request, response in [
        ("dismantle", "/sword/dismantle_many", dict(serial_ids="12"), {}),
        ("synthesize", "/composition/compose", dict(base_id=1, material_id="2"), dict(sword=dict(serial_id=1))),
    ]:
        assert limits.adjust(None, kind, {}, budget)[0] == {}
        rows.append(event(ep, start+10, True, **request))
        assert limits.adjust(None, kind, {}, budget)[1].startswith("⚠")
        rows.append(event(ep, start+11, **response))
        assert limits.adjust(None, kind, {}, budget)[1].startswith("✓")


def test_missing_changed_or_ambiguous_never_spends(day):
    start, rows, budget = day
    budget["recorded"]["forge"] = 2
    for sample in ([], [event("/home", start+1)],
                   [event("/home", start-1), event("/forge/startmultiple", start+2)],
                   [event("/home", start-1), event("/forge/startmultiple", start+2, multiple=[1])]):
        rows[:] = sample
        actual, reason = limits.adjust(None, "forge", dict(times=3), budget)
        assert actual is None and reason.startswith("⚠")
    assert limits.adjust(None, "sortie", dict(runs=9), budget)[0]["runs"] == 9
    assert limits.adjust(None, "yosari", dict(runs=3), budget, now=start+86400)[0] is None


def test_event_target_and_extra(day, monkeypatch):
    start, rows, budget = day
    w = dict(event_key="a", start_at=start-1, end_at=start+90000)
    monkeypatch.setattr(delegation, "current_event", lambda: ("hyakki", "a"))
    monkeypatch.setattr(delegation, "_event_sources", lambda: ({}, []))
    monkeypatch.setattr(delegation.scheduled_gameplay, "event_window", lambda *args: w)
    budget.update(target=12, event=["hyakki", "a"], recorded={"hyakki": 4}, login=start+1)
    rows.extend([event("/login/start", start+1),
                 event("/sally", start+2, event={"5": dict(event_id=5, raid={"time": 2}, **w)})])
    for n in range(5):
        t = start+10+n*100
        rows.extend([event("/sally/raid_sally", t), event("/battle/battle", t+1, result={"exp": 1}),
                     event("/sally/eventreturn", t+2)])
    def actual(cap, **kw):
        return limits.adjust(None, "hyakki", {"runs": cap}, dict(budget, **kw))[0]
    assert actual(8) == {"runs": 7}
    assert actual(2, target=None, extra=2) == {"runs": 2}
    assert actual(6, target=6, extra=2) == {"runs": 2}
    assert actual(6, target=6) == {"runs": 1}
    assert actual(6, target=5) is None
    assert actual(6, login=start-1) is None
    monkeypatch.setattr(delegation, "current_event", lambda: ("hyakki", "b"))
    assert actual(2, target=None, extra=2) is None


def test_resume_manual_round_only_once(day, monkeypatch, tmp_path):
    start, rows, budget = day
    for ev in sortie():
        ev["payload"]["now_time"] += start
        rows.append(ev)
    calls = []
    monkeypatch.setattr(workflow, "STATUS_DIR", tmp_path)
    monkeypatch.setattr(workflow, "_finale", lambda *a, **kw: iter(()))
    monkeypatch.setattr("touken.player_control.manual_rounds", lambda *a: 1)
    monkeypatch.setattr("panel.workflow_preflight.preview", lambda *a, **kw: [])
    def run(agent, params, path):
        calls.append(params["runs"])
        yield "完成"
    for kind in ("boot_emulator", "login", "yosari"):
        monkeypatch.setitem(workflow.NODE_REGISTRY, kind, dict(type=kind, label=kind,
                            run=run if kind == "yosari" else lambda *a: iter(["✓"])))
    plan = workflow.normalize_nodes([dict(type="yosari", params=dict(map_no=4, runs=3))])
    resume = dict(nodes=plan, next_index=0, report=[], reason="expedition", remaining_runs=3)
    agent = SimpleNamespace(current_location="本丸", navigate_to_stream=lambda _: iter(()))
    list(workflow.run_workflow("qa", plan, lambda _: agent, resume=resume, defer_expedition=True,
                               delegation_limits=budget))
    assert calls == [2] and plan[0]["params"]["runs"] == 3
    assert limits.adjust(None, "yosari", plan[0]["params"], budget)[0]["runs"] == 2


def test_unverified_chore_does_not_prevent_rewards(day, monkeypatch, tmp_path):
    _, rows, budget = day
    rows.clear()
    monkeypatch.setattr(workflow, "STATUS_DIR", tmp_path)
    monkeypatch.setattr(workflow, "_finale", lambda *a, **kw: iter(()))
    calls = []
    for kind in ("synthesize", "task_rewards"):
        def run(*args, key=kind):
            calls.append(key)
            yield "完成"
        monkeypatch.setitem(workflow.NODE_REGISTRY, kind, dict(type=kind, label=kind, run=run))
    agent = SimpleNamespace(current_location="本丸", navigate_to_stream=lambda _: iter(()))
    plan = [dict(type=k, params={}) for k in ("synthesize", "task_rewards")]
    with pytest.raises(workflow.WorkflowPartial):
        list(workflow.run_workflow("qa", plan, lambda _: agent, report_partial=True, delegation_limits=budget))
    assert calls == ["task_rewards"]
    list(workflow.run_workflow("qa", plan, lambda _: agent))
    assert calls[-2:] == ["synthesize", "task_rewards"]

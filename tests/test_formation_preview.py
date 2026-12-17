from copy import deepcopy
import json
import sqlite3

import pytest

from panel import formation_preview as sim, workflow_preflight
from panel import activity_automation

PLAN = [{"type": "yosari", "params": {"map_no": "4", "team_no": "2"}},
        {"type": "auto_activity", "params": {"restore_formation": False}}]


@pytest.fixture
def roster(monkeypatch):
    def lookup(n):
        kind = "太刀" if n >= 100 else "短刀"
        return str(n), {"type": kind, "slots": 3 if kind == "太刀" else 1,
                        "name_zh": f"刀{n}"}, "kiwame"

    monkeypatch.setattr(sim.sword_db, "find_game_sword", lookup)
    teams = {str(t): {"home": True, "slots": {str(i): (t - 1)*6 + i for i in range(1, 7)}}
             for t in (1, 2)}
    troops = {}
    swords = {}
    for n in range(1, 16):
        row = {"sword_id": n, "hp": 50, "hp_max": 50, "fatigue": 80, "level": 99}
        if n not in (4, 5, 6, 10, 11, 12):
            for slot in (1, 2):
                row[f"equip_serial_id{slot}"] = 10*n + slot
                troops[10*n + slot] = "铳兵·特上"
        swords[str(n)] = row
    return {"formation": {"teams": teams}, "swords": swords, "complete_at": 1}, troops


def test_lookahead_preserves_bench_for_hyakki_and_changes_nothing(roster):
    state, troops = roster
    saved = deepcopy((PLAN, state, troops))
    single = sim.simulate(PLAN[:1], state, troops, hyakki=False)
    assert "用部队2" in single[0]
    first, second = sim.simulate(PLAN, state, troops, hyakki=True)
    assert "用部队1" in first and first.count("号位换") == 3
    assert "沿用" in second and "战损" in second
    assert (PLAN, state, troops) == saved


def test_protected_team_cannot_be_rebuilt_even_when_alone(roster):
    state, troops = roster
    state["swords"]["7"].update(sword_id=107, hp=25)
    assert "用部队1" in sim.simulate(PLAN[:1], state, troops, hyakki=False)[0]
    state["formation"]["teams"]["1"]["home"] = False
    assert "没有找到" in sim.simulate(PLAN[:1], state, troops, hyakki=False)[0]


def test_automatic_restore_releases_bench_in_projection(roster):
    state, troops = roster
    plan = [{"type": "auto_activity", "params": {"restore_formation": True}}, PLAN[0]]
    first, second = sim.simulate(plan, state, troops, hyakki=True)
    assert "用部队1" in first
    assert "用部队2" in second and second.count("号位换") == 3


def test_training_keeps_matching_learner_and_does_not_lower_map_threshold(roster):
    state, troops = roster
    state["swords"]["7"]["level"] = 41
    lower = [{"type": "yosari", "params": {"map_no": 3, "team_no": 1}}]
    first, = sim.simulate(lower, state, troops, hyakki=False)
    assert "用部队2" in first and "刀7·极 41级" in first
    assert "极40级" in first and "可远战12/12" in first
    harder, = sim.simulate(PLAN[:1], state, troops, hyakki=False)
    assert "用部队1" in harder and "已满级" in harder


def test_training_may_replace_a_maxed_member_but_never_borrows(roster):
    state, troops = roster
    for n in [4, 5, 6]:
        for i in [1, 2]:
            state["swords"][str(n)][f"equip_serial_id{i}"] = n*10+i
            troops[n*10+i] = "投石兵·特上"
    state["swords"]["7"]["level"] = 50
    state["swords"]["14"]["level"] = 52
    plan = [{"type": "daily_sortie", "params": {"sortie_mode": "yosari", "yosari_map_no": 4}}]
    line, = sim.simulate(plan, state, troops, hyakki=False, managed={2})
    assert "刀14·极 52级" in line and "刀7·极" not in line and line.count("号位换") == 1


@pytest.mark.parametrize("problem", ["ambiguous", "missing", "melee", "tired", "low", "hurt", "heavy"])
def test_no_guessing_or_poaching(roster, problem):
    state, troops = roster
    row = state["swords"]["15"]
    if problem == "ambiguous":
        state["swords"]["16"] = dict(row)
    elif problem == "missing":
        troops.pop(151)
    elif problem == "melee":
        troops[151] = "轻步兵·特上"
    elif problem == "tired":
        row["fatigue"] = 19
    elif problem == "low":
        row["level"] = 49
    else:
        row["hp"] = 30 if problem == "hurt" else 5
    assert "没有找到" in sim.simulate(PLAN, state, troops, hyakki=True)[0]


def test_reservations_presets_and_unsupported_map(roster):
    state, troops = roster
    later = {"type": "practice", "params": {"team_no": 2}}
    result = sim.simulate(PLAN + [later], state, troops, hyakki=True, managed={1})
    assert all("没有找到" in line for line in result)
    later["params"]["team_no"] = "preset:xyz"
    assert "保留预设" in sim.simulate(PLAN + [later], state, troops, hyakki=True)[0]
    assert "其他地图" in sim.simulate([{"type": "yosari", "params": {"map_no": 2}}],
                                     state, troops, hyakki=False)[0]


def test_fallback_needs_three_troops_each(roster):
    state, troops = roster
    for n in [1, 2, 3, 13, 14, 15]:
        state["swords"][str(n)].update(sword_id=100+n, equip_serial_id3=10*n+3)
        troops[10*n+3] = "盾兵·特上"
    assert "三槽极太刀" in sim.simulate(PLAN[:1], state, troops, hyakki=False)[0]
    troops.pop(153)
    assert "没有找到" in sim.simulate(PLAN[:1], state, troops, hyakki=False)[0]


def test_inventory_partial_update_unknown_and_expired(tmp_path):
    path = tmp_path / "ledger.db"
    assert sim.recent_troops(1, path) == {} and not path.exists()
    db = sqlite3.connect(path)
    db.execute("CREATE TABLE events(id INTEGER PRIMARY KEY, ts, script, event_type, payload)")
    for t, data in [(1, [(5, 3)]), (2, [(6, 30), (7, 3)]), (3, [(7, 99999)])]:
        payload = {"equip": [{"serial_id": str(s), "equip_id": k, "soldier": "5"} for s, k in data]}
        db.execute("INSERT INTO events VALUES(NULL,?,'youzu_log','game_assets.captured',?)",
                   (t, json.dumps(payload)))
    db.commit()
    db.close()
    assert sim.recent_troops(2, path) == {6: "铳兵·特上", 7: None}


def test_preflight_labels_rehearsal_separately(roster, monkeypatch):
    state, troops = roster
    monkeypatch.setattr(workflow_preflight.game_sword_archive, "read_archive", lambda _: state)
    monkeypatch.setattr(sim, "recent_troops", lambda _: troops)
    monkeypatch.setattr("panel.scheduler.managed_teams", lambda: set())
    monkeypatch.setattr(activity_automation, "_select_activity", lambda _: ("hyakki", "open"))
    monkeypatch.setattr(activity_automation, "estimate_hyakki", lambda *_: "缺刀装")
    monkeypatch.setattr("touken.training_history.recent", lambda: [])
    recorded = []
    messages = list(workflow_preflight.preview(PLAN, {}, offset=3,
                    record=lambda kind, **p: recorded.append((kind, p))))
    assert [d["step"] for _, d in recorded] == [4, 5]
    assert all(k == "formation.decision" and d["status"] == "preview" for k, d in recorded)
    assert recorded[0][1]["cost"] == dict(runs=1, unit="提灯", auto_refill=False)
    assert sum(m.startswith("[编队试排·不执行]") for m in messages) == 2


def test_training_preview_appears_even_without_injury_conflicts(roster, monkeypatch):
    state, troops = roster
    state["swords"]["7"]["level"] = 41
    monkeypatch.setattr(workflow_preflight.game_sword_archive, "read_archive", lambda _: state)
    monkeypatch.setattr(sim, "recent_troops", lambda _: troops)
    monkeypatch.setattr("panel.scheduler.managed_teams", lambda: set())
    nodes = [{"type": "yosari", "params": {"map_no": 3, "team_no": 2}}]
    messages = list(workflow_preflight.preview(nodes, {}))
    assert any("可练级成员有刀7·极 41级" in m for m in messages)
    assert not any("黑名单" in m for m in messages)


def learned_history(state, n):
    state["swords"]["7"]["level"] = 41
    members = [dict(serial=str(i), sword_id=i, level=41 if i == 7 else 99, gear=[30, 30, 0], horse=0)
               for i in [7, 8, 9, 13, 14, 15]]
    return [dict(node="1-4", members=members, clean=True, receipt_key=str(i)) for i in range(n)]


def test_same_six_can_repeat_but_not_relax_other_teams(roster):
    state, troops = roster
    history = learned_history(state, 1)
    decisions = []
    line, = sim.simulate(PLAN[:1], state, troops, hyakki=False, history=history, decisions=decisions)
    assert "低于参考等级" in line and "无损1圈" in line and "刀7·极 41级" in line
    assert decisions[0]["team"] == 2 and decisions[0]["evidence"] == ["0"]
    for altered in [dict(history[0], node="1-3"), dict(history[0], clean=False)]:
        assert "41级" not in sim.simulate(PLAN[:1], state, troops, hyakki=False, history=[altered])[0]
    for changes in [dict(horse_serial_id=8), dict(hp=40), dict(fatigue=10), dict(level=40)]:
        copy = deepcopy(state)
        copy["swords"]["7"].update(changes)
        assert "41级" not in sim.simulate(PLAN[:1], copy, troops, hyakki=False, history=history)[0]
    assert "41级" not in sim.simulate(PLAN[:1], state, troops, hyakki=False, history=history, managed={2})[0]


def test_expand_by_one_without_changing_plan_and_back_off_on_damage(roster):
    state, troops = roster
    history = learned_history(state, 5)
    state["swords"]["16"] = dict(state["swords"]["15"], sword_id=16, level=55,
                                 equip_serial_id1=161, equip_serial_id2=162)
    troops.update({161: "铳兵·特上", 162: "铳兵·特上"})
    saved = deepcopy(state)
    decisions = []
    assert "多带一振" not in sim.simulate(PLAN[:1], state, troops, hyakki=False, history=history[:1]*5)[0]
    line, = sim.simulate(PLAN[:1], state, troops, hyakki=False, history=history, decisions=decisions)
    assert "多带一振" in line and decisions[0]["learners"] == 2 and state == saved
    assert decisions[0]["after"][-1] == "16"
    failed = deepcopy(history[0])
    failed["members"][-1].update(serial="16", sword_id=16, level=55)
    failed.update(clean=False, receipt_key="loss")
    history.insert(0, failed)
    # Other untested combinations must not bypass a failed attempt to expand.
    line, = sim.simulate(PLAN[:1], state, troops, hyakki=False, history=history)
    assert "多带一振" not in line
    history.insert(0, dict(history[1], clean=False, receipt_key="loss2"))
    assert "41级" not in sim.simulate(PLAN[:1], state, troops, hyakki=False, history=history)[0]

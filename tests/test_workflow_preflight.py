from types import SimpleNamespace

import pytest

from panel import activity_automation as activity, workflow_preflight as checks
from touken import injury_recovery as recovery
from touken.flow_control import FlowAborted


def test_preview_uses_only_requested_team_and_threshold(monkeypatch):
    state = {"formation": {"teams": {"2": {"slots": {"1": 12}}, "3": {"slots": {"1": 13}}}},
             "swords": {"12": {"sword_id": "4", "hp": 40, "hp_max": 80},
                        "13": {"sword_id": "3", "hp": 10, "hp_max": 80}}}
    monkeypatch.setattr(checks.game_sword_archive, "read_archive", lambda _: state)
    config = {"repair": {"blacklist": ["三日月宗近"]}}
    params = {"team_no": "2", "repair_threshold": "medium", "repair_on_injury": "repair_stop"}
    plan = [{"type": "yosari", "params": params}, {"type": "auto_activity", "params": {}}]
    monkeypatch.setattr(checks, "_cached_calendar", lambda: (_ for _ in ()).throw(FileNotFoundError()))
    messages = list(checks.preview(plan, config))
    assert "三日月宗近·极（中伤）" in messages[0] and "重伤" not in messages[0]
    assert "部分资料不全" in messages[1]
    for override in ({"team_no": "preset:other"}, {"repair_threshold": "heavy"},
                     {"repair_on_injury": "stop"}):
        node = {"type": "yosari", "params": {**params, **override}}
        assert "三日月" not in "".join(checks.preview([node], config))


@pytest.mark.parametrize("action", ["continue", "repair_stop"])
def test_fresh_team_controls_repair(monkeypatch, action):
    agent = SimpleNamespace(_injury_reaches_threshold=recovery.injury_reaches_threshold)
    member = SimpleNamespace(name="三日月宗近·极", injury="中伤")
    snapshot = SimpleNamespace(injury_known=True, max_injury="中伤", members=[member])
    monkeypatch.setattr(recovery, "read_team_snapshot", lambda *_: snapshot)

    def run():
        return recovery.recover_injury_stream(
            agent, team_no=2, injury="中伤", threshold="medium", action=action,
            repair_blacklist=["三日月宗近"], progress=recovery.RecoveryProgress(3, 0), tag="[异去]")

    with pytest.raises(FlowAborted, match="手入黑名单"):
        list(run())
    snapshot.members = []
    snapshot.max_injury = None
    assert "继续剩余" in next(run())
    snapshot.members = [member, SimpleNamespace(name="其他刀", injury="轻伤")]
    snapshot.max_injury = "中伤"
    assert "开始手入" in next(run())


def test_troop_capacity_and_unknown_fields(monkeypatch):
    monkeypatch.setattr(activity.sword_db, "find_game_sword",
                        lambda n: (1, {"slots": 1, "type": "短刀", "name": "短刀"},
                                   "kiwame" if n == 2 else "normal"))
    row = {"sword_id": 1, "equip_serial_id1": "21", "equip_serial_id2": None}
    assert not activity.missing_troops({"7": row}, ["7"])
    row["sword_id"] = 2
    assert activity.missing_troops({"7": row}, ["7"]) == ["短刀"]
    row.pop("equip_serial_id2")
    assert not activity.missing_troops({"7": row}, ["7"])


def test_activity_estimate_excludes_other_teams(monkeypatch):
    monkeypatch.setattr(activity, "_select_activity", lambda _: ("hyakki", "open"))
    teams = {"1": {"slots": {"1": 1}}, "2": {"slots": {"1": 7}}}
    swords = {str(n): {"sword_id": 3, "level": 100 + n, "hp": 60, "hp_max": 60,
                       "fatigue": 80, "equip_serial_id1": None if n == 6 else "20"}
              for n in range(1, 8)}

    def recommend(event, entries):
        assert [e["serial_id"] for e in entries] == list("123456")
        return [{"name": e["name_zh"], "form": e["form_status"], "level": e["level"]}
                for e in entries]

    monkeypatch.setattr(activity, "_recommend", recommend)
    assert "三日月宗近" in activity.estimate_hyakki(swords, teams, None)

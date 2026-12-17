"""Shared map rules, briefing and read-only lineup rehearsal."""
import pytest

from touken import event_briefing
from touken.battlefield import Battlefield


GUIDE = {e["id"]: e for e in event_briefing.load_guide()["entries"]}


def field(key, **kwargs):
    return Battlefield.from_event(GUIDE[key], **kwargs)


def test_all_maps_have_structured_difficulty_and_valid_nodes():
    for entry in GUIDE.values():
        f = Battlefield.from_event(entry)
        if entry["kind"] == "map":
            assert entry["recommended_level"] in f.levels.values()
        for node in entry.get("battlefield_nodes", {}):
            Battlefield.from_event(entry, node=node)


def test_two_level_curves_are_not_interchangeable():
    for difficulty, level in enumerate((10, 25, 50, 75, 90), 1):
        assert Battlefield(difficulty).levels["normal"] == level
    for difficulty, level in enumerate((35, 40, 50, 65, 80, 90), 5):
        assert Battlefield(difficulty).levels["kiwame"] == level
    f = field("map-7-1")
    assert f.meets_level("normal", 89) is False
    assert f.meets_level("kiwame", 35)
    assert f.meets_level("unknown", 99) is None
    assert field("map-7-2").meets_level("normal", 99) is None


@pytest.mark.parametrize("bad", [{"difficulty": True}, {"difficulty": 11}, {"horse": 1},
                                 {"weather": "台风"}, {"place": []}, {"no_ranged": "false"}])
def test_bad_conditions_never_silently_become_clear_weather(bad):
    with pytest.raises(ValueError):
        Battlefield.from_event({"battlefield": bad})


def test_same_gear_in_sun_rain_indoors_and_no_ranged_nodes():
    gear = ["铳兵·特上", "铳兵·新春"] * 4 + ["投石兵·特上"] * 4
    for key, node, expected in (("yosari", "1-4", 12), ("map-7-2", None, 4),
                                ("map-6-3", None, 8), ("map-7-4", "no-ranged", 0)):
        f = field(key, node=node)
        assert f"可远战{expected}/12格" in f.describe(gear)
    assert field("edocastle", node="boss").ranged("铳兵") is False
    assert field("yosari").difficulty is None
    assert field("yosari").ranged("铳兵") is None
    assert field("map-7-2", overrides={"weather": "雾雨"}).ranged_factor("铳兵") == 0.5
    assert field("map-7-2", overrides={"weather": "晴"}).ranged("铳兵") is True
    assert field("map-7-2").ranged("铳兵") is False


def test_mixed_route_and_explicit_horse_override():
    assert field("map-6-4").horse_bonus(17) is None
    night = field("map-6-4", node="regular")
    assert night.horse_bonus(17) == 0
    assert "夜战强化" in night.effects("脇差")
    assert "夜战削弱" in night.effects("太刀")
    assert "改为单体攻击" in night.effects("大太刀")
    boss = field("map-6-4", node="third-boss")
    assert boss.horse_bonus(17) == 8.5 and not boss.effects("大太刀")
    assert field("map-8-4", node="river").horse_bonus(17) == 17
    assert field("map-8-4", overrides={"horse": "无效"}).horse_bonus(17) == 0
    assert field("hyakki-low-c").ranged("投石兵") is None


def test_gear_and_horse_bonuses_are_evaluated_per_member():
    roster = [{"name": "甲", "type": "太刀", "level": 65, "form": "kiwame",
               "horse_bonus": 17, "gear": ["盾兵·特上"]},
              {"name": "乙", "type": "太刀", "level": 60, "form": "kiwame"}]
    a, b = event_briefing.build_briefing(GUIDE["map-7-2"], roster)["battlefield"]["members"]
    assert a["horse_bonus"] == 8.5 and a["ranged_factors"] == [0]
    assert b["horse_bonus"] is None and b["ranged_factors"] is None


def test_briefing_uses_form_specific_levels_and_indoor_troops():
    roster = [{"name": "初", "type": "太刀", "form": "normal", "level": 89},
              {"name": "极", "type": "太刀", "form": "kiwame", "level": 35},
              {"name": "待确认", "type": "太刀", "level": 99}]
    results = event_briefing.build_briefing(GUIDE["map-7-1"], roster)
    assert [r["level_status"] for r in results["battlefield"]["members"]] == [
        "达到参考等级", "低于参考等级", "未知"]
    indoors = event_briefing.build_briefing(GUIDE["map-6-3"], [
        {"name": "短", "type": "短刀", "level": 90, "fatigue": 30}])
    assert indoors["troops"][0]["troop"] == "重步"
    assert any("弓兵" in warning for warning in indoors["warnings"])


def test_rehearsal_does_not_count_wet_guns():
    from panel import formation_preview as sim
    current = {(1, i): str(i) for i in range(1, 7)}
    pool = {s: sim.Candidate(s, s, "kiwame", "短刀", 99, 80, ("铳兵·特上",)*2)
            for s in current.values()}
    args = (pool, current, 1, {}, 50, "极短满远程", {"preferred_type": "短刀"})
    assert len(sim._choose(*args, field("yosari", node="1-4"))) == 6
    assert sim._choose(*args, field("map-7-2")) is None

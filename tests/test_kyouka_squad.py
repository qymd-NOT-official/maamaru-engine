# -*- coding: utf-8 -*-
"""对大规模作战强化计划 · 练级编队推荐（kyouka_squad）的测试。

覆盖：正常推荐、满级过滤、极化优先、难度线过滤、库存缺失/过旧降级、
支援队长范围取舍、同位刀互斥、advisor 活动卡接线。
"""
import tempfile
import unittest
from datetime import datetime
from pathlib import Path

from touken import advisor, kyouka_squad

NOW = datetime(2026, 12, 2, 12, 0, tzinfo=advisor._TZ)  # 活动窗口内
NOW_TS = NOW.timestamp()

# 名册真 id（touken/data/swords.json）：刀种/范围/稀有度都按真数据走
MIKAZUKI = "touken_003_mikazuki_munechika"      # 三日月宗近 太刀 5 単
OOTENTA = "touken_013_ootenta_mitsuyo"          # 大典太光世 太刀 5 単
KOUSETSU = "touken_079_kousetsu_samonji"        # 江雪左文字 太刀 4 単
HIGEKIRI = "touken_107_higekiri"                # 髭切 太刀 2 単
HIZAMARU = "touken_112_hizamaru"                # 膝丸 太刀 2 単
KASHUU = "touken_085_kashuu_kiyomitsu"          # 加州清光 打刀 2 単
YAMANBAGIRI = "touken_095_yamanbagiri_kunihiro"  # 山姥切国广 打刀 2 単
NIKKARI = "touken_019_nikkari_aoe"              # 笑面青江 胁差 2 単
IMAGIRI = "touken_011_imagiri_no_toshiro"       # 今剑 短刀 1 単
ISHIKIRIMARU = "touken_007_ishikirimaru"        # 石切丸 大太刀 3 複
HOTARUMARU = "touken_059_hotarumaru"            # 萤丸 大太刀 4 複
TONBO = "touken_065_tonbokiri"                  # 蜻蛉切 枪 3 貫
IWATOOSHI = "touken_009_iwa_toushi"             # 岩融 薙刀 3 全

_NAMES = {
    MIKAZUKI: "三日月宗近", OOTENTA: "大典太光世", KOUSETSU: "江雪左文字",
    HIGEKIRI: "髭切", HIZAMARU: "膝丸", KASHUU: "加州清光",
    YAMANBAGIRI: "山姥切国广", NIKKARI: "笑面青江", IMAGIRI: "今剑",
    ISHIKIRIMARU: "石切丸", HOTARUMARU: "萤丸", TONBO: "蜻蛉切",
    IWATOOSHI: "岩融",
}

_seq = 0


def _entry(catalog, level, form, **kw):
    """候选池 entry（honmaru_profile 候选行形状的最小集）。"""
    global _seq
    _seq += 1
    entry = {"observation_id": f"1:{_seq}", "sword_catalog_id": catalog,
             "same_team_exclusion_key": catalog, "name_zh": _NAMES[catalog],
             "level": level, "form_status": form}
    entry.update(kw)
    return entry


def _kiwame_pool():
    """上级满编素材：6 振够线极刀（70~75）+ 4 位支援队长候选。"""
    return [
        _entry(KOUSETSU, 70, "kiwame"), _entry(OOTENTA, 71, "kiwame"),
        _entry(NIKKARI, 72, "kiwame"), _entry(YAMANBAGIRI, 73, "kiwame"),
        _entry(KASHUU, 74, "kiwame"), _entry(MIKAZUKI, 75, "kiwame"),
        _entry(TONBO, 85, "kiwame"), _entry(IWATOOSHI, 88, "kiwame"),
        _entry(ISHIKIRIMARU, 90, "kiwame"), _entry(HIGEKIRI, 95, "kiwame"),
    ]


class MainTeamTests(unittest.TestCase):
    def test_recent_formation_keeps_positions_and_targets_only_home_teams(self):
        pool = _kiwame_pool()
        for index, row in enumerate(pool, 1):
            row["observation_id"] = f"youzu:{index}"

        def team(home, assignments):
            return {"home": home, "slots": {slot: assignments.get(slot) for slot in range(1, 7)}}

        formation = {
            1: team(True, {5: "youzu:1"}),
            2: team(False, {1: "youzu:8"}),
            3: team(True, {1: "youzu:9", 4: "youzu:2"}),
            4: team(True, {5: "youzu:7"}),
        }
        result = kyouka_squad.recommend_all(pool, now=NOW, formation=formation)
        plan = result["plans"]["上级"]
        main_by_id = {row["observation_id"]: row["slot_no"] for row in plan["main"]}
        self.assertEqual(main_by_id["youzu:1"], 5)
        self.assertTrue({"youzu:2", "youzu:7", "youzu:8", "youzu:9"}.isdisjoint(main_by_id))
        self.assertEqual([(row["team_no"], row["observation_id"], row["already_captain"])
                          for row in plan["support"]], [(3, "youzu:9", True)])

        # 多一振空闲刀时，可以补进第四队，并保持部队编号不被前面跳过的二队挤偏。
        extra = _entry(TONBO, 96, "kiwame", observation_id="youzu:99")
        result = kyouka_squad.recommend_all([*pool, extra], now=NOW, formation=formation)
        self.assertEqual(len(result["plans"]["上级"]["support"]), 1)  # 四队五号位已有同名
        extra = _entry(HIZAMARU, 96, "kiwame", observation_id="youzu:99")
        extra_two = _entry(HOTARUMARU, 97, "kiwame", observation_id="youzu:100")
        result = kyouka_squad.recommend_all([*pool, extra, extra_two], now=NOW, formation=formation)
        self.assertEqual([(row["team_no"], row["already_captain"]) for row in result["plans"]["上级"]["support"]],
                         [(3, True), (4, False)])

    def test_full_team_kiwame_first_lowest_level_first(self):
        result = kyouka_squad.recommend(_kiwame_pool(), "上级",
                                        observed_at=NOW_TS, now=NOW_TS)
        self.assertEqual(result["status"], "ok")
        plan = result["plan"]
        self.assertEqual(plan["status"], "ok")
        self.assertEqual([c["level"] for c in plan["main"]],
                         [70, 71, 72, 73, 74, 75])
        self.assertTrue(all(c["form"] == "kiwame" for c in plan["main"]))
        self.assertTrue(all("非满级" in c["reason"] for c in plan["main"]))
        self.assertEqual(plan["fillers"], [])

    def test_kiwame_priority_over_normal(self):
        # 初级没有等级线：极化刀即使等级高也排在普通刀前面（连击加成）
        pool = [_entry(KASHUU, 10, "normal"), _entry(MIKAZUKI, 60, "kiwame"),
                _entry(NIKKARI, 5, "normal"), _entry(ISHIKIRIMARU, 50, "kiwame")]
        plan = kyouka_squad.recommend(pool, "初级",
                                      observed_at=NOW_TS, now=NOW_TS)["plan"]
        self.assertEqual([c["form"] for c in plan["main"]],
                         ["kiwame", "kiwame", "normal", "normal"])
        self.assertEqual([c["level"] for c in plan["main"]], [50, 60, 5, 10])

    def test_same_catalog_never_twice_in_main(self):
        # 同位刀（普通+极化同名）不能同队：留优先级高的极化
        pool = [_entry(MIKAZUKI, 60, "kiwame"), _entry(MIKAZUKI, 50, "normal"),
                _entry(KASHUU, 40, "kiwame")]
        plan = kyouka_squad.recommend(pool, "初级",
                                      observed_at=NOW_TS, now=NOW_TS)["plan"]
        names = [c["name_zh"] for c in plan["main"]]
        self.assertEqual(names.count("三日月宗近"), 1)
        self.assertEqual(plan["main"][0]["form"], "kiwame")
        self.assertTrue(any("同名刀" in note for note in plan["notes"]))

    def test_unleveled_entries_counted_not_recommended(self):
        pool = _kiwame_pool() + [_entry(HIZAMARU, None, "kiwame")]
        result = kyouka_squad.recommend(pool, "上级",
                                        observed_at=NOW_TS, now=NOW_TS)
        self.assertEqual(result["inventory"]["unleveled"], 1)
        self.assertEqual(len(result["plan"]["main"]), 6)

    def test_survival_warning_attached(self):
        pool = _kiwame_pool()
        pool[0]["survival"], pool[0]["survival_max"] = 5, 40
        plan = kyouka_squad.recommend(pool, "上级",
                                      observed_at=NOW_TS, now=NOW_TS)["plan"]
        wounded = next(c for c in plan["main"] if c["name_zh"] == "江雪左文字")
        self.assertIn("残血", wounded["warning"])


class MaxLevelFilterTests(unittest.TestCase):
    def test_max_level_never_in_main(self):
        pool = [_entry(KOUSETSU, 70, "kiwame"), _entry(OOTENTA, 72, "kiwame"),
                _entry(NIKKARI, 74, "kiwame"), _entry(MIKAZUKI, 99, "kiwame")]
        plan = kyouka_squad.recommend(pool, "上级",
                                      observed_at=NOW_TS, now=NOW_TS)["plan"]
        self.assertEqual(plan["status"], "partial")
        self.assertNotIn(99, [c["level"] for c in plan["main"]])
        # 主队不满 6 振：满级极刀进垫刀位，标注经验零收益
        self.assertEqual([c["level"] for c in plan["fillers"]], [99])
        self.assertIn("经验零收益", plan["fillers"][0]["reason"])
        self.assertTrue(any("连击" in note for note in plan["notes"]))

    def test_max_level_normal_is_filler_for_beginner(self):
        # 中级萌新线 = 普 99：满级普刀够线但只能当垫刀
        pool = [_entry(KASHUU, 99, "normal"), _entry(MIKAZUKI, 60, "kiwame")]
        plan = kyouka_squad.recommend(pool, "中级",
                                      observed_at=NOW_TS, now=NOW_TS)["plan"]
        self.assertEqual([c["name_zh"] for c in plan["main"]], ["三日月宗近"])
        self.assertEqual([c["name_zh"] for c in plan["fillers"]], ["加州清光"])


class DifficultyLineTests(unittest.TestCase):
    def test_upper_short_sword_needs_80(self):
        pool = [_entry(IMAGIRI, 75, "kiwame"), _entry(IMAGIRI, 80, "kiwame"),
                _entry(MIKAZUKI, 69, "kiwame"), _entry(OOTENTA, 70, "kiwame")]
        plan = kyouka_squad.recommend(pool, "上级",
                                      observed_at=NOW_TS, now=NOW_TS)["plan"]
        levels = sorted((c["name_zh"], c["level"]) for c in plan["main"])
        self.assertEqual(levels, [("今剑", 80), ("大典太光世", 70)])

    def test_upper_excludes_normal_form(self):
        pool = [_entry(KASHUU, 98, "normal"), _entry(MIKAZUKI, 70, "kiwame")]
        plan = kyouka_squad.recommend(pool, "上级",
                                      observed_at=NOW_TS, now=NOW_TS)["plan"]
        self.assertEqual([c["name_zh"] for c in plan["main"]], ["三日月宗近"])

    def test_middle_line_and_estimated_flag(self):
        pool = [_entry(KASHUU, 98, "normal"), _entry(MIKAZUKI, 49, "kiwame"),
                _entry(OOTENTA, 50, "kiwame")]
        plan = kyouka_squad.recommend(pool, "中级",
                                      observed_at=NOW_TS, now=NOW_TS)["plan"]
        self.assertTrue(plan["estimated_line"])
        self.assertEqual([c["name_zh"] for c in plan["main"]], ["大典太光世"])
        self.assertTrue(any("推算" in note for note in plan["notes"]))

    def test_special_is_paradoxically_empty_for_leveling(self):
        # 特级稳线 = 极 99 = 国服满级：非满级池天然为空，如实说明不硬塞
        pool = [_entry(MIKAZUKI, 98, "kiwame"), _entry(OOTENTA, 99, "kiwame")]
        plan = kyouka_squad.recommend(pool, "特级",
                                      observed_at=NOW_TS, now=NOW_TS)["plan"]
        self.assertEqual(plan["status"], "empty")
        self.assertEqual(plan["main"], [])
        self.assertEqual([c["level"] for c in plan["fillers"]], [99])
        self.assertTrue(any("经验全蒸发" in note for note in plan["notes"]))

    def test_unknown_form_treated_as_normal(self):
        pool = [_entry(MIKAZUKI, 80, "unknown")]
        upper = kyouka_squad.recommend(pool, "上级",
                                       observed_at=NOW_TS, now=NOW_TS)["plan"]
        self.assertEqual(upper["main"], [])  # 上级极刀线，未识别形态按普通刀
        easy = kyouka_squad.recommend(pool, "初级",
                                      observed_at=NOW_TS, now=NOW_TS)["plan"]
        self.assertEqual(len(easy["main"]), 1)
        self.assertIn("按普通刀", easy["main"][0]["reason"])


class SupportCaptainTests(unittest.TestCase):
    def test_wide_range_captains_first(self):
        plan = kyouka_squad.recommend(_kiwame_pool(), "上级",
                                      observed_at=NOW_TS, now=NOW_TS)["plan"]
        self.assertEqual([c["name_zh"] for c in plan["support"]],
                         ["石切丸", "岩融", "蜻蛉切", "髭切"])
        wide = plan["support"][0]
        self.assertIn("范围", wide["reason"])
        self.assertIn("室内战", wide["reason"])  # 大太/薙的室内战取舍写明
        single = plan["support"][-1]
        self.assertIn("单体", single["reason"])

    def test_main_members_not_reused_as_captains(self):
        plan = kyouka_squad.recommend(_kiwame_pool(), "上级",
                                      observed_at=NOW_TS, now=NOW_TS)["plan"]
        main_ids = {c["observation_id"] for c in plan["main"]}
        self.assertTrue(main_ids.isdisjoint(
            {c["observation_id"] for c in plan["support"]}))
        self.assertTrue(any("支援攻击" in note for note in plan["notes"]))


class DegradeTests(unittest.TestCase):
    def test_no_inventory_degrades(self):
        result = kyouka_squad.recommend(None, "上级", now=NOW_TS)
        self.assertEqual(result["status"], "no_inventory")
        self.assertEqual(result["plans"], {})
        self.assertIn("刀帐盘点", result["message"])

    def test_stale_inventory_degrades(self):
        old_ts = NOW_TS - 30 * 86400
        result = kyouka_squad.recommend(_kiwame_pool(), "上级",
                                        observed_at=old_ts, now=NOW_TS)
        self.assertEqual(result["status"], "stale_inventory")
        self.assertIn("老黄历", result["message"])
        self.assertIn("刀帐盘点", result["message"])

    def test_fresh_inventory_passes(self):
        result = kyouka_squad.recommend(_kiwame_pool(), "上级",
                                        observed_at=NOW_TS - 86400, now=NOW_TS)
        self.assertEqual(result["status"], "ok")
        self.assertEqual(result["inventory"]["age_days"], 1.0)

    def test_unknown_difficulty_rejected(self):
        with self.assertRaises(ValueError):
            kyouka_squad.recommend([], "地狱", observed_at=NOW_TS, now=NOW_TS)


class _BareStore:
    """什么盘点能力都没有的 store（老假 store 的形状）。"""
    def resource_ledger(self, from_ts, to_ts):
        return {"per_resource": [], "daily_series": []}

    def recent_events(self, limit=100, event_type=None, **kwargs):
        return []


class _SwordStore(_BareStore):
    """带一份完整刀帐盘点的假 store（OCR 快照路径，无 db_path）。"""
    def __init__(self, rows, captured_at):
        self._rows = rows
        self._captured_at = captured_at

    def _head(self):
        return {"id": 1, "captured_at": self._captured_at,
                "owned": len(self._rows), "capacity": 200,
                "sword_count": len(self._rows), "missing": 0,
                "source": "owned_inventory", "completeness": "complete"}

    def recent_sword_snapshots(self, limit=20):
        return [self._head()]

    def latest_sword_snapshot(self, *, source=None, completeness=None):
        if source == "owned_inventory" and completeness == "complete":
            return self._head()
        return None

    def sword_snapshot_detail(self, snapshot_id):
        return {**self._head(), "swords": self._rows}


def _snapshot_rows():
    rows = []
    for index, entry in enumerate(_kiwame_pool(), start=1):
        rows.append({"row_id": index, "sword_id": entry["sword_catalog_id"],
                     "name_zh": entry["name_zh"], "level": entry["level"],
                     "tou_level": 5, "survival": 40, "survival_max": 40,
                     "fatigue": None, "fatigue_max": None,
                     "stats": {"生存": 40}, "kiwame_date": "2026-1-1",
                     "locked": None, "page_no": 1,
                     "form_fact": {"status": entry["form_status"],
                                   "evidence": ["测试直读"]}})
    return rows


class StoreEntryTests(unittest.TestCase):
    def test_from_store_without_snapshot_degrades(self):
        result = kyouka_squad.recommend_from_store(_BareStore(), now=NOW)
        self.assertEqual(result["status"], "no_inventory")
        self.assertIn("刀帐盘点", result["message"])

    def test_from_store_fresh_snapshot(self):
        store = _SwordStore(_snapshot_rows(), NOW_TS - 86400)
        result = kyouka_squad.recommend_from_store(store, now=NOW)
        self.assertEqual(result["status"], "ok")
        self.assertEqual(result["headline"], "上级")
        self.assertEqual(len(result["plans"]["上级"]["main"]), 6)

    def test_from_store_stale_snapshot(self):
        store = _SwordStore(_snapshot_rows(), NOW_TS - 30 * 86400)
        result = kyouka_squad.recommend_from_store(store, now=NOW)
        self.assertEqual(result["status"], "stale_inventory")


class AdvisorWiringTests(unittest.TestCase):
    def _planning(self, store, now):
        with tempfile.TemporaryDirectory() as tmp:
            return advisor.get_planning(store, Path(tmp) / "goals.json",
                                        now=now)

    def test_kyouka_card_gets_squad_plan_while_open(self):
        store = _SwordStore(_snapshot_rows(), NOW_TS - 86400)
        planning = self._planning(store, NOW)
        abacus = next(e for e in planning["events"]
                      if e["event"] == "对大规模作战强化计划")
        self.assertIn("squad_plan", abacus)
        self.assertEqual(abacus["squad_plan"]["status"], "ok")
        self.assertEqual(abacus["message"], abacus["squad_plan"]["message"])
        self.assertIn("练级队", abacus["message"])

    def test_kyouka_card_untouched_outside_window(self):
        store = _SwordStore(_snapshot_rows(), NOW_TS - 86400)
        planning = self._planning(
            store, datetime(2026, 8, 25, 12, 0, tzinfo=advisor._TZ))
        abacus = next(e for e in planning["events"]
                      if e["event"] == "对大规模作战强化计划")
        self.assertNotIn("squad_plan", abacus)

    def test_kyouka_card_degrades_without_inventory(self):
        planning = self._planning(_BareStore(), NOW)
        abacus = next(e for e in planning["events"]
                      if e["event"] == "对大规模作战强化计划")
        self.assertEqual(abacus["squad_plan"]["status"], "no_inventory")
        self.assertIn("刀帐盘点", abacus["message"])


if __name__ == "__main__":
    unittest.main()

# -*- coding: utf-8 -*-
"""异去官方暂时关闭（2026-11-26 公告）的体面跳过：
命中关闭文案 → 三态 "closed" → 跳过日志不判红；普通失败照旧判红；
老安装缺 yosari.closed_ocr 配置 → 补键逻辑自动补上。"""

import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from touken.device_adapter import Point
from touken.flows.report_judge import _is_fail
from touken.flows.sortie import SortieMixin
from touken.runtime_paths import _fill_missing_config_keys


EXAMPLE = Path(__file__).resolve().parent.parent / "touken_config.example.json"

SKIP_MSG = "[异去] 官方公告暂时关闭异去，本次跳过；游戏重开后自动恢复，不用动配置"
FAIL_MSG = "[异去] 没能从过去切换到异去，停止"


class _EntryMaa:
    """异去入口场景：归城提灯永远认不到（切换失败）；
    closed=True 时画面里能 OCR 到官方关闭文案。"""

    def __init__(self, closed=False):
        self.closed = closed
        self.clicks = []

    def screenshot(self, force=False):
        pass

    def click(self, point):
        self.clicks.append((point.x, point.y))

    def ocr(self, expected, roi, match_mode="contains"):
        if self.closed and expected in ("暂时无法出阵", "暂时关闭"):
            return Point(640, 360)
        return None


class _OpenMaa(_EntryMaa):
    """正常开放：点了入口之后归城提灯出现。"""

    def ocr(self, expected, roi, match_mode="contains"):
        if expected == "归城提灯" and self.clicks:
            return Point(500, 90)
        return None


class _Host(SortieMixin):
    """最小异去宿主：导航直接落在出阵页，走到 _enter_yosari 为止。"""

    def __init__(self, device):
        self.config = {
            "sortie": {"decide_button": {"template": "decide.png"}},
            "yosari": {
                "entry": {"target": [978, 93], "expected": "归城提灯",
                          "verify_roi": [285, 50, 850, 145]},
                "closed_ocr": {"expected": ["暂时无法出阵", "暂时关闭"],
                               "roi": [200, 100, 1080, 620]},
            },
            "map_select": {"异去": {"chapters": {"1": [10, 10]},
                                    "maps": {"1": [20, 20]}}},
            "team_select": {"teams": {"3": [30, 30]}},
        }
        self.current_location = "出阵"
        self.device = device
        self.clicks = []

    def navigate_to_stream(self, dest):
        yield f"nav→{dest}"

    def _expedition_takeover_requested(self, now=None):
        return False

    def _click_point(self, pt):
        self.clicks.append(tuple(pt))
        if hasattr(self.device, "clicks"):
            self.device.clicks.append(tuple(pt))


def _run_yosari(host):
    with patch("touken.flows.sortie.time.sleep"), \
         patch("touken.flows.sortie_cn.time.sleep"):
        return list(host.yosari_stream(map_no=1, team_no=3))


class YosariClosedDetectTests(unittest.TestCase):
    def test_closed_text_returns_third_state(self):
        host = _Host(_EntryMaa(closed=True))
        cfg = host._sortie_config("yosari", "异去")[0]
        self.assertEqual(host._enter_yosari(cfg), "closed")

    def test_plain_failure_still_returns_false(self):
        host = _Host(_EntryMaa(closed=False))
        cfg = host._sortie_config("yosari", "异去")[0]
        self.assertIs(host._enter_yosari(cfg), False)

    def test_normal_switch_still_returns_true(self):
        host = _Host(_OpenMaa())
        cfg = host._sortie_config("yosari", "异去")[0]
        self.assertIs(host._enter_yosari(cfg), True)

    def test_closed_text_as_single_string_config(self):
        # expected 写成单字符串（老配置手工改的）也认
        host = _Host(_EntryMaa(closed=True))
        cfg = host._sortie_config("yosari", "异去")[0]
        cfg["closed_ocr"]["expected"] = "暂时关闭"
        self.assertEqual(host._enter_yosari(cfg), "closed")


class YosariClosedStreamTests(unittest.TestCase):
    def test_closed_skips_without_fail_verdict(self):
        host = _Host(_EntryMaa(closed=True))
        logs = _run_yosari(host)
        self.assertIn(SKIP_MSG, logs)
        self.assertNotIn(FAIL_MSG, logs)
        skip = next(m for m in logs if "暂时关闭" in m)
        self.assertFalse(_is_fail(skip))

    def test_plain_failure_still_judged_red(self):
        host = _Host(_EntryMaa(closed=False))
        logs = _run_yosari(host)
        self.assertIn(FAIL_MSG, logs)
        self.assertNotIn(SKIP_MSG, logs)
        fail = next(m for m in logs if "没能从过去切换" in m)
        self.assertTrue(_is_fail(fail))

    def test_skip_message_wording_stays_green(self):
        # 话术红线：跳过消息一个词都不许沾翻车词表
        self.assertFalse(_is_fail(SKIP_MSG))
        self.assertTrue(_is_fail(FAIL_MSG))


class YosariClosedConfigMigrationTests(unittest.TestCase):
    def test_old_config_gets_closed_ocr_with_backup(self):
        template = json.loads(EXAMPLE.read_text(encoding="utf-8-sig"))
        old = json.loads(json.dumps(template))
        old["yosari"].pop("closed_ocr")
        old["yosari"]["entry"]["target"] = [1000, 100]  # 用户改过的值不许动
        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp) / "touken_config.json"
            backup_dir = Path(tmp) / "backups"
            target.write_text(json.dumps(old, ensure_ascii=False),
                              encoding="utf-8")
            added = _fill_missing_config_keys(EXAMPLE, target, backup_dir)
            merged = json.loads(target.read_text(encoding="utf-8"))
            self.assertIn("yosari.closed_ocr", added)
            self.assertEqual(merged["yosari"]["closed_ocr"]["expected"],
                             ["暂时无法出阵", "暂时关闭"])
            self.assertEqual(merged["yosari"]["entry"]["target"], [1000, 100])
            self.assertEqual(len(list(backup_dir.glob("*.json"))), 1)


if __name__ == "__main__":
    unittest.main()

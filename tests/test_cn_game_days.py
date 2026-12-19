"""国服换日对照题：与前端 eventTimelineModel.ts 的 gameDaysRemaining
共用 tests/fixtures/cn_game_days.json 的固定北京时间样例，期望值手算。
两边结果若不一致，交最小复现给主线，不自行改算法。
"""
import json
import unittest
from datetime import datetime
from pathlib import Path

from touken import advisor

_FIXTURE = Path(__file__).parent / "fixtures" / "cn_game_days.json"


def _ts(iso: str) -> float:
    """ISO 北京时间转 epoch 秒（后端口径）。"""
    return datetime.fromisoformat(iso).timestamp()


class CnGameDaysFixtureTests(unittest.TestCase):
    def test_fixture_matches_backend(self):
        cases = json.loads(_FIXTURE.read_text(encoding="utf-8"))["cases"]
        self.assertGreaterEqual(len(cases), 10)
        for case in cases:
            with self.subTest(case=case["id"]):
                actual = advisor.game_days_remaining(
                    _ts(case["now"]), _ts(case["end"]))
                self.assertEqual(actual, case["expected"],
                                 f"{case['id']}: {case['why']}")


if __name__ == "__main__":
    unittest.main()

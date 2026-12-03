# -*- coding: utf-8 -*-
"""对大规模作战强化计划：正常循环、令牌收工、选卡、结算、重伤拦截、补键迁移。

话术红线：正常收工必须不命中翻车词表，翻车必须命中（report_judge._is_fail）。
"""
import json
import tempfile
from pathlib import Path
from unittest.mock import Mock

import numpy as np
import pytest

from touken.device_adapter import Point, roi_4to4
from touken.flows import kyouka
from touken.flows.kyouka import KyoukaMixin
from touken.flows.report_judge import _is_fail
from touken.runtime_paths import _fill_missing_config_keys

EXAMPLE = Path(__file__).resolve().parent.parent / "touken_config.example.json"


def _load_config():
    return json.loads(EXAMPLE.read_text(encoding="utf-8-sig"))


def _lit_frame(lit: int, centers, y1=195, y2=240, half=15, frame=None):
    """往帧上涂令牌行：前 lit 个图标涂橙（BGR），其余留黑。"""
    if frame is None:
        frame = np.zeros((720, 1280, 3), dtype=np.uint8)
    for cx in centers[:lit]:
        frame[y1:y2, cx - half:cx + half] = (30, 130, 220)
    return frame


class FakeDevice:
    """按 ROI/文字/模板派发的假设备；ocr_all 响应可排队（先 46 后 69）。"""

    def __init__(self, cfg, lit=4, confirm_lit=None, kills_seq=(46, 69),
                 eval_seq=(2, 3), stamp="特", kills_round=23, sage_exp=575,
                 total_exp=74080, fatigue=(96, 88, 76, 64, 52, 45)):
        self.cfg = cfg
        k = cfg["kyouka"]
        icons = k["token_icons"]
        frame = _lit_frame(lit, icons["centers_x"], *icons["y"],
                           half=icons["half_width"])
        # 确认页令牌行与主页 y 不同，亮数可独立构造（confirm_lit）
        ct = k["confirm_tokens"]
        self.frame = _lit_frame(lit if confirm_lit is None else confirm_lit,
                                ct["centers_x"], *ct["y"],
                                half=ct["half_width"], frame=frame)
        self.clicks = []
        kills_roi = roi_4to4(*k["kills_total_ocr"]["roi"]).to_tuple()
        eval_roi = roi_4to4(*k["eval_total_ocr"]["roi"]).to_tuple()
        score_kills_roi = roi_4to4(*k["score_ocr"]["kills"]).to_tuple()
        stamp_roi = roi_4to4(*k["stamp_ocr"]["roi"]).to_tuple()
        sage_roi = roi_4to4(*k["sage_exp_ocr"]["roi"]).to_tuple()
        total_roi = roi_4to4(*k["total_exp_ocr"]["roi"]).to_tuple()
        fatigue_roi = roi_4to4(*k["fatigue_column_roi"]).to_tuple()
        self._ocr_all = {
            kills_roi: [[(f"{v}个", Point(1061, 169))] for v in kills_seq],
            eval_roi: [[(f"{v} 个", Point(1068, 216))] for v in eval_seq],
            score_kills_roi: [[(str(kills_round), Point(914, 133))]],
            stamp_roi: [[(stamp, Point(950, 620))]] if stamp else [[]],
            sage_roi: [[(str(sage_exp), Point(530, 68))]],
            total_roi: [[(f"+{total_exp:,}", Point(495, 98))]],
            fatigue_roi: [[token for i, v in enumerate(fatigue)
                           for token in (("疲劳", Point(322, 198 + i * 95)),
                                         (f"{v}/100", Point(382, 198 + i * 95)))]],
        }
        banner = k["banner_ocr"]["expected"]
        exp_anchor = k["exp_page_ocr"]["expected"]
        self._ocr = {banner: Point(603, 93), exp_anchor: Point(378, 98)}
        result_tpl = k["battle_result_template"]
        self._templates = {result_tpl: [None, Point(637, 24)]}

    # ---- 设备接口 ----
    def screenshot(self, force=False):
        return self.frame

    def save_screenshot(self, path, force=True):
        return True

    def click(self, target):
        self.clicks.append((target.x, target.y))
        return True

    def ocr(self, expected, roi, match_mode="contains"):
        return self._ocr.get(expected)

    def ocr_all(self, roi, image=None):
        queue = self._ocr_all.get(roi.to_tuple())
        if not queue:
            return []
        return queue.pop(0) if len(queue) > 1 else queue[0]

    def template_match(self, template, roi=None, threshold=0.7):
        queue = self._templates.get(template)
        if not queue:
            return None
        return queue.pop(0) if len(queue) > 1 else queue[0]


def _make_agent(cfg, device, depart_ok=True, depart_msgs=()):
    agent = KyoukaMixin()
    agent.config = cfg
    agent.device = device
    agent.current_location = "出阵"
    agent.navigate_to_stream = lambda dest: iter(())
    agent.set_progress = Mock()
    agent._expedition_takeover_requested = lambda: False
    agent._click_point = Mock()
    agent._wait_for_team_select = lambda *a, **k: True
    agent._confirm_departure = Mock(return_value=True)
    # 确认页双门闩与关窗按钮的识别在 BattleMixin 上，单测按页在屏上 stub
    agent._match_departure_prompt = lambda c: Point(643, 54)
    agent._match_template_config = (
        lambda item: Point(1254, 25) if item.get("template") else None)
    agent.record_event = Mock()
    depart_calls = []

    def depart(c, team_no, tag, **kwargs):
        depart_calls.append({"team_no": team_no, **kwargs})
        for msg in depart_msgs:
            yield msg
        return depart_ok, None

    agent._safe_depart_stream = depart
    agent.depart_calls = depart_calls

    def recover():
        return False
        yield

    agent.recover_network_stream = recover
    return agent


@pytest.fixture(autouse=True)
def _no_sleep(monkeypatch):
    monkeypatch.setattr(kyouka.time, "sleep", lambda _: None)


def test_normal_round_cycle():
    cfg = _load_config()
    device = FakeDevice(cfg, lit=4)
    agent = _make_agent(cfg, device)
    messages = list(agent.kyouka_stream(difficulty=3, max_rounds=1))

    assert agent.depart_calls, "安全出阵链没被调用"
    assert agent.depart_calls[0]["team_no"] == 1
    assert agent.depart_calls[0]["repair_threshold"] == "heavy"
    # 难度 3 卡面坐标被点
    card = cfg["kyouka"]["difficulty_cards"]["3"]
    agent._click_point.assert_any_call(card)
    # 结算：印章/击破差分/经验全部入账
    agent.record_event.assert_called_once_with(
        "kyouka.round_completed", difficulty=3, sequence=1,
        evaluation="特", kills=23, exp=74080, eval_t=1)
    summary = [m for m in messages if "✓ 第 1 局收工" in m]
    assert summary and "评价特" in summary[0] and "击破 +23" in summary[0]
    assert "经验 +74080" in summary[0] and "评价特累计 3" in summary[0]
    # 全程无一判红
    assert messages[-1] == "[强化训练] 全部 1 局跑完，收工"
    assert not any(_is_fail(m) for m in messages), [
        m for m in messages if _is_fail(m)]


def test_tokens_exhausted_finish_green():
    cfg = _load_config()
    device = FakeDevice(cfg, lit=0)
    agent = _make_agent(cfg, device)
    messages = list(agent.kyouka_stream(max_rounds=3))
    assert not agent.depart_calls, "令牌耗尽不该走出阵链"
    assert any("令牌用完了" in m and "收工" in m for m in messages)
    assert not any(_is_fail(m) for m in messages), [
        m for m in messages if _is_fail(m)]


def test_tokens_exhausted_refill_placeholder_green():
    """auto_refill 开了但补充页配置是占位：宁可收工也不乱点绿+。"""
    cfg = _load_config()
    device = FakeDevice(cfg, lit=0)
    agent = _make_agent(cfg, device)
    messages = list(agent.kyouka_stream(max_rounds=1, auto_refill=True))
    assert not agent.depart_calls
    assert not device.clicks, "补充页未实测前不许点任何坐标"
    assert any("还没实测校准" in m for m in messages)
    assert not any(_is_fail(m) for m in messages), [
        m for m in messages if _is_fail(m)]


def test_difficulty_card_selection():
    cfg = _load_config()
    device = FakeDevice(cfg, lit=4)
    agent = _make_agent(cfg, device)
    list(agent.kyouka_stream(difficulty=2, max_rounds=1))
    card = cfg["kyouka"]["difficulty_cards"]["2"]
    agent._click_point.assert_any_call(card)


def test_difficulty_unconfigured_red():
    cfg = _load_config()
    device = FakeDevice(cfg, lit=4)
    agent = _make_agent(cfg, device)
    messages = list(agent.kyouka_stream(difficulty=9, max_rounds=1))
    assert any("尚未配置" in m and _is_fail(m) for m in messages)
    assert not device.clicks


def test_result_reading_without_stamp():
    """印章认不出：如实说不硬猜，评价不进遥测，其余照记，不判红。"""
    cfg = _load_config()
    device = FakeDevice(cfg, lit=4, stamp=None)
    agent = _make_agent(cfg, device)
    messages = list(agent.kyouka_stream(max_rounds=1))
    assert any("评价印章没认出来" in m for m in messages)
    payload = agent.record_event.call_args.kwargs
    assert "evaluation" not in payload
    assert payload["kills"] == 23
    assert not any(_is_fail(m) for m in messages), [
        m for m in messages if _is_fail(m)]


def test_injury_block_red():
    cfg = _load_config()
    device = FakeDevice(cfg, lit=4)
    agent = _make_agent(
        cfg, device, depart_ok=False,
        depart_msgs=("出阵前检测到重伤，已达到停止条件，本次不出阵",))
    messages = list(agent.kyouka_stream(max_rounds=1))
    assert any("出阵安全检查没通过" in m and _is_fail(m) for m in messages)
    # 出阵链之后不得再点确认/等战斗
    assert not any("出发，进入战斗" in m for m in messages)


def test_confirm_page_zero_tokens_close_and_finish_green():
    """确认页复查令牌为 0（主页读数与页内不一致时信页内）：
    不点决定，点 ✕ 关窗收工，不判红。"""
    cfg = _load_config()
    device = FakeDevice(cfg, lit=4, confirm_lit=0)
    agent = _make_agent(cfg, device)
    messages = list(agent.kyouka_stream(max_rounds=1))
    agent._confirm_departure.assert_not_called()
    assert any("确认页令牌已空" in m and "已关窗" in m for m in messages)
    assert not any("出发，进入战斗" in m for m in messages)
    assert (1254, 25) in device.clicks, "关窗没点在 ✕ 上"
    assert not any(_is_fail(m) for m in messages), [
        m for m in messages if _is_fail(m)]


def test_confirm_page_zero_tokens_close_missing_still_green():
    """确认页令牌 0 且关窗按钮认不出：不点决定，如实请用户手动关，不判红。"""
    cfg = _load_config()
    device = FakeDevice(cfg, lit=4, confirm_lit=0)
    agent = _make_agent(cfg, device)
    agent._match_template_config = lambda item: None
    messages = list(agent.kyouka_stream(max_rounds=1))
    agent._confirm_departure.assert_not_called()
    assert any("确认页令牌已空" in m and "请手动关一下" in m
               for m in messages)
    assert not any(_is_fail(m) for m in messages), [
        m for m in messages if _is_fail(m)]


def test_confirm_page_tokens_reported_before_decide():
    """确认页令牌读数随出阵播报（2026-12-03 运行帧定标的页内复查）。"""
    cfg = _load_config()
    device = FakeDevice(cfg, lit=4, confirm_lit=5)
    agent = _make_agent(cfg, device)
    messages = list(agent.kyouka_stream(max_rounds=1))
    agent._confirm_departure.assert_called_once()
    assert any("确认页令牌 5 张，点决定" in m for m in messages)
    assert not any(_is_fail(m) for m in messages), [
        m for m in messages if _is_fail(m)]


def test_confirm_missing_but_battle_opens():
    """确认页认不到但战斗已开打（无二次确认兜底）：继续盯战斗跑完全程。"""
    cfg = _load_config()
    device = FakeDevice(cfg, lit=4)
    agent = _make_agent(cfg, device)
    agent._match_departure_prompt = lambda c: None
    messages = list(agent.kyouka_stream(max_rounds=1))
    agent._confirm_departure.assert_not_called()
    assert any("战斗已开打" in m for m in messages)
    assert messages[-1] == "[强化训练] 全部 1 局跑完，收工"
    assert not any(_is_fail(m) for m in messages), [
        m for m in messages if _is_fail(m)]


def test_fatigue_gate_stops_green():
    cfg = _load_config()
    device = FakeDevice(cfg, lit=4, fatigue=(96, 12, 76, 64, 52, 45))
    agent = _make_agent(cfg, device)
    messages = list(agent.kyouka_stream(max_rounds=1))
    assert not agent.depart_calls, "疲劳到线不该出阵"
    stop = [m for m in messages if "已达到停止条件" in m]
    assert stop and not _is_fail(stop[0])


@pytest.mark.parametrize("completed", [0, 1, 3])
def test_expedition_takeover_reports_remaining(completed):
    """远征接管：把剩余局数存进 _expedition_takeover_remaining 供排班续跑
    （sortie/raid 同款契约，panel.workflow 靠它按剩余次数接续）。"""
    cfg = _load_config()
    device = FakeDevice(cfg, lit=6)
    agent = _make_agent(cfg, device)
    agent._expedition_takeover_requested = (
        lambda: len(agent.depart_calls) >= completed)
    messages = list(agent.kyouka_stream(max_rounds=3))
    assert len(agent.depart_calls) == completed
    if completed < 3:
        assert agent._expedition_takeover_remaining == 3 - completed
        assert any("请求接管" in m for m in messages)
    else:
        # 跑满没被接管：字段保持未设置（workflow 节点起手会自行清零）
        assert getattr(agent, "_expedition_takeover_remaining", None) is None
        assert messages[-1] == "[强化训练] 全部 3 局跑完，收工"


def test_old_install_gets_kyouka_keys_with_backup():
    template = _load_config()
    old = json.loads(json.dumps(template))
    old.pop("kyouka")
    with tempfile.TemporaryDirectory() as tmp:
        target = Path(tmp) / "touken_config.json"
        backup_dir = Path(tmp) / "backups"
        target.write_text(json.dumps(old, ensure_ascii=False), encoding="utf-8")
        added = _fill_missing_config_keys(EXAMPLE, target, backup_dir)
        merged = json.loads(target.read_text(encoding="utf-8"))
        assert "kyouka" in added
        assert merged["kyouka"] == template["kyouka"]
        assert len(list(backup_dir.glob("*.json"))) == 1


def test_existing_kyouka_config_keeps_user_values():
    template = _load_config()
    old = json.loads(json.dumps(template))
    old["kyouka"].pop("stamp_ocr")
    old["kyouka"].pop("refill_dialog")
    old["kyouka"]["fatigue_stop_threshold"] = 35
    old["kyouka"]["difficulty_cards"]["3"] = [826, 361]
    with tempfile.TemporaryDirectory() as tmp:
        target = Path(tmp) / "touken_config.json"
        backup_dir = Path(tmp) / "backups"
        target.write_text(json.dumps(old, ensure_ascii=False), encoding="utf-8")
        added = _fill_missing_config_keys(EXAMPLE, target, backup_dir)
        merged = json.loads(target.read_text(encoding="utf-8"))
        assert "kyouka.stamp_ocr" in added
        assert "kyouka.refill_dialog" in added
        assert merged["kyouka"]["fatigue_stop_threshold"] == 35
        assert merged["kyouka"]["difficulty_cards"]["3"] == [826, 361]
        assert len(list(backup_dir.glob("*.json"))) == 1

"""国服「对百鬼夜行迎击作战」的迎击选择与刷局流程。"""

import time

from ..device_adapter import roi_4to4
from ..flow_control import FlowAborted
from .kyouka import KyoukaMixin
from .raid import _ocr_int

_TAG = "[百鬼夜行]"
_CHOICE_HEADER = (925, 273, 1272, 313)
_ROUTE_CARDS = {"高": (1066, 383), "中": (1066, 509), "低": (1066, 635)}
_ENEMY_CARDS = {"甲": (1066, 635), "乙": (1066, 509), "丙": (1066, 383)}
_KILLS_ROI = (145, 202, 265, 234)
_RESERVE_ROI = (315, 112, 352, 152)
_CONFIRM_RESERVE_ROI = (568, 104, 605, 143)
_TICKET_PRICE = 300


class HyakkiMixin(KyoukaMixin):
    def _hyakki_route_page(self):
        return self.device.ocr("出阵的防卫线", roi_4to4(*_CHOICE_HEADER))

    def _hyakki_enemy_page(self):
        return self.device.ocr("迎击的敌人部队", roi_4to4(*_CHOICE_HEADER))

    def _hyakki_eye_page(self):
        return bool(self.device.ocr("迎击目标", roi_4to4(925, 426, 1274, 472))
                    and self.device.ocr("巨大之眼", roi_4to4(933, 480, 1266, 554)))

    @staticmethod
    def _hyakki_dialogue(frame):
        # 国服 2026-12-14 MuMu 运行帧。管狐的浅色气泡有红边，剧情框有暗底和右下翻页箭头。
        if frame is None:
            return None
        if (frame[265:393, 540:890].mean() > 165
                and frame[239:264, 600:760, 2].mean() - frame[239:264, 600:760, 0].mean() > 85):
            return (670, 353)
        if (6 < frame[570:678, 540:800].mean() < 85
                and frame[500:540, 39:300].mean() < 95
                and frame[646:654, 1197:1204].mean() > frame[646:654, 1174:1181].mean() + 25):
            return (688, 625)
        return None

    def _hyakki_eye_ready(self):
        """只在明确选择巨大之眼时推进开场、战场刷新和最终决战通知。"""
        for _ in range(80):
            frame = self.device.screenshot(force=True)
            if frame is not None and self._hyakki_eye_page():
                point = self._hyakki_dialogue(frame)
                if point:
                    self._click_point(point)
                elif frame[434:463, 936:991].mean() > 110:
                    percent = _ocr_int(self.device, (1090, 585, 1265, 658))
                    if percent is not None and 1 <= percent <= 100:
                        return percent
                else:
                    for message, label in (("重新加载战场", "关闭"), ("最终决战", "确定")):
                        if self.device.ocr(message, roi_4to4(400, 240, 881, 390)):
                            button = self.device.ocr(label, roi_4to4(530, 472, 751, 550))
                            if button:
                                self.device.click(button)
                            break
            time.sleep(0.8)
        raise FlowAborted("没确认巨大之眼的耐久值，请查看战场")

    def _hyakki_finish_final(self, cfg, before):
        # 最终决战直接开打，无道具确认页，也不经过普通的战果、经验两页。
        def in_battle():
            return self.device.ocr("白刃战", roi_4to4(563, 0, 725, 52)) or self._kyouka_battle_visible(cfg)

        if not self._confirm_departure(cfg, verify_direct=lambda: self._hyakki_wait_page(in_battle, 40)):
            raise FlowAborted("未确认进入战鬼最终决战")
        yield f"{_TAG} 已进入最终决战，等待战斗与剧情结束"
        for _ in range(360):
            frame = self.device.screenshot(force=True)
            if frame is not None:
                point = self._hyakki_dialogue(frame)
                if point:
                    self._click_point(point)
                elif self._hyakki_route_page():
                    after = _ocr_int(self.device, _KILLS_ROI)
                    if before is not None and after == before + 1:
                        self.record_event("hyakki.round_completed", route="巨大之眼",
                                          enemy="最终决战", sequence=1, kills=1)
                        yield f"{_TAG} ✓ 战鬼最终决战完成，击破 +1，已回到防卫线"
                        return
                    if after is not None and before is not None and after != before:
                        break
            time.sleep(0.8)
        self._save_kyouka_failure_frame("final_unconfirmed", activity_id="hyakki")
        raise FlowAborted("未确认战鬼最终决战结果，已留图")

    def _hyakki_wait_page(self, check, attempts=10):
        for _ in range(attempts):
            if self.device.screenshot(force=True) is not None and check():
                return True
            time.sleep(0.5)
        return False

    def _hyakki_tokens(self, cfg, *, confirm=False):
        """优先识别令牌，再读取右侧已补充的库存。"""
        key = "confirm_tokens" if confirm else "token_icons"
        free = self._kyouka_count_lit_tokens(cfg, key)
        if free is None:
            return None
        reserve = _ocr_int(self.device, _CONFIRM_RESERVE_ROI if confirm else _RESERVE_ROI)
        return free + reserve if reserve is not None else free or None

    def _hyakki_verify_purchase(self):
        """只确认实机核对过的一张令牌、300 小判的补充页。"""
        if not self.device.ocr("确认", roi_4to4(555, 582, 724, 637)):
            return False
        if _ocr_int(self.device, (699, 446, 770, 476)) != 1:
            return False
        before = _ocr_int(self.device, (476, 361, 600, 399))
        after = _ocr_int(self.device, (671, 361, 788, 399))
        return before is not None and after is not None and before - after == _TICKET_PRICE

    def _hyakki_config(self):
        shared = self.config.get("kyouka", {})
        if not shared.get("confirm_ui") or not shared.get("confirm_button"):
            raise FlowAborted("百鬼夜行缺少安全出阵配置")
        return {
            **shared,
            "activity_id": "hyakki",
            "log_tag": _TAG,
            "banner_ocr": {"expected": "对百鬼夜行迎击作战", "roi": [413, 63, 805, 126]},
            # 疑似平安京的令牌行，取自 2026-12-11 MuMu 运行帧。
            "token_icons": {
                "centers_x": [145, 190, 235, 280, 325, 370],
                "y": [63, 99],
                "half_width": 15,
                "orange_min": 45,
            },
            "ticket_price": _TICKET_PRICE,
            "refill_button": (377, 132),
            "refill_dialog": {
                "anchor": {"expected": "消费小判来补充通行令牌", "roi": [445, 163, 840, 202]},
                "confirm_target": (638, 614),
                "done": {"expected": "请选择出阵的防卫线", "roi": _CHOICE_HEADER,
                         "match_mode": "exact"},
            },
        }

    def _open_hyakki_route(self, cfg, *, eye=False):
        def battlefield():
            return self._hyakki_route_page() or self._hyakki_eye_page()

        if self.device.screenshot(force=True) is None:
            raise FlowAborted("获取百鬼夜行画面失败")
        if self._hyakki_enemy_page():
            self._click_point((35, 25))
            if not self._hyakki_wait_page(self._hyakki_route_page):
                raise FlowAborted("百鬼夜行返回迎击路线失败")
        elif not battlefield():
            if not self._kyouka_on_home(cfg):
                yield from self.navigate_to_stream("出阵")
                if self.current_location != "出阵" or not self._wait_for_activity_home(cfg):
                    raise FlowAborted("没找到百鬼夜行活动首页")
            if not self.device.ocr("作战参加", roi_4to4(1132, 593, 1270, 688)):
                raise FlowAborted("没找到「作战参加」")
            self._click_point((1200, 638))
            if not self._hyakki_wait_page(battlefield):
                self._save_kyouka_failure_frame("route_missing", activity_id="hyakki")
                raise FlowAborted("没打开迎击路线，已留图")

        if self._hyakki_route_page():
            if eye:
                raise FlowAborted("当前是普通防卫线，巨大之眼未开放或已完成")
        elif not eye:
            raise FlowAborted("当前是巨大之眼，请单独选择该路线，原防卫线暂停")

    def hyakki_available_tokens_stream(self):
        cfg = self._hyakki_config()
        yield from self._open_hyakki_route(cfg)
        return self._hyakki_tokens(cfg)

    def hyakki_stream(self, route="低", enemy="丙", max_rounds=1, stop_on_fatigue=True,
                      rotate_captain=False, rotate_captain_margin=10, auto_refill=False, auto_equip=False):
        eye = route == "巨大之眼"
        if not eye and (route not in _ROUTE_CARDS or enemy not in _ENEMY_CARDS):
            raise FlowAborted("百鬼夜行的迎击路线或敌人档位无效")
        cfg = self._hyakki_config()
        yield from self._open_hyakki_route(cfg, eye=eye)
        if eye:
            max_rounds = min(max_rounds, 1)
            auto_refill = rotate_captain = False

        def selected_route():
            return self._hyakki_enemy_page() and self.device.ocr(
                f"{route}难度", roi_4to4(510, 198, 735, 238))

        def on_result():
            return self.device.template_match(
                cfg.get("battle_result_template", "battle/ui战斗结果.png"))

        self.set_progress("hyakki")
        for index in range(max_rounds):
            if self._expedition_takeover_requested():
                self._expedition_takeover_remaining = max_rounds - index
                yield f"{_TAG} 远征排班请求接管，不开新局，收工"
                return
            percent = self._hyakki_eye_ready() if eye else None
            tokens = self._hyakki_tokens(cfg)
            if tokens is None:
                raise FlowAborted("没读到通行令牌")
            if not eye and not self._hyakki_route_page():
                raise FlowAborted("迎击路线页面已变化")
            if tokens == 0:
                if not auto_refill:
                    yield f"{_TAG} 通行令牌用完了，本次打了 {index} 局，收工"
                    return
                if not (yield from self._kyouka_refill_stream(
                    cfg, verify_purchase=self._hyakki_verify_purchase,
                    read_tokens=lambda: self._hyakki_tokens(cfg)
                )):
                    self._save_kyouka_failure_frame("refill_unconfirmed", activity_id="hyakki")
                    raise FlowAborted("补票结果未确认，已留图")
                self._record_ticket_refill(cfg, _TAG)
                tokens = self._hyakki_tokens(cfg)
                if not tokens or not self._hyakki_route_page():
                    raise FlowAborted("补票后没确认到迎击路线和可用令牌")
            before = _ocr_int(self.device, _KILLS_ROI)
            if eye:
                if before is None:
                    raise FlowAborted("未读清本丸击破数")
                enemy = "最终决战" if percent == 1 else "迎击"
                yield f"{_TAG} 巨大之眼 · {enemy}，耐久值 {percent}%，只打一局，不补票"
                self._click_point((1080, 530))
                team_open = self._wait_for_team_select(cfg)
            else:
                yield f"{_TAG} 第 {index + 1}/{max_rounds} 局，{route}难度 · {enemy}，剩 {tokens} 张令牌"
                self._click_point(_ROUTE_CARDS[route])
                if not self._hyakki_wait_page(selected_route):
                    self._save_kyouka_failure_frame("enemy_missing", activity_id="hyakki")
                    raise FlowAborted("没找到指定路线的敌人选择页，已留图")
                # 实测普通与强敌均从上到下排列为丙、乙、甲。
                # 标题先出现，敌人卡片随后才可点击。
                time.sleep(0.8)
                self._click_point(_ENEMY_CARDS[enemy])
                team_open = self._wait_for_team_select(cfg, attempts=5)
                if not team_open and selected_route():
                    self._click_point(_ENEMY_CARDS[enemy])
                    team_open = self._wait_for_team_select(cfg)
            if not team_open:
                self._save_kyouka_failure_frame("team_missing", activity_id="hyakki")
                raise FlowAborted("没打开部队选择，已留图")
            if percent == 1 and not self.device.ocr("生存", roi_4to4(291, 633, 420, 670)):
                raise FlowAborted("最终决战需要第一部队六振，请核对第六位")
            if stop_on_fatigue and not (yield from self._kyouka_fatigue_gate(
                cfg, int(cfg.get("fatigue_stop_threshold", 20))
            )):
                yield f"{_TAG} 疲劳到线，本次打了 {index} 局，收工"
                return
            ok, _ = yield from self._safe_depart_stream(
                cfg, 1, _TAG, repair_threshold="heavy",
                auto_equip=auto_equip, inventory_only=True,
                rotate_captain=rotate_captain, rotate_captain_margin=rotate_captain_margin)
            if not ok:
                raise FlowAborted("出阵安全检查没通过")
            if percent == 1:
                yield from self._hyakki_finish_final(cfg, before)
                return
            if not self._hyakki_wait_page(lambda: self._match_departure_prompt(cfg)):
                self._save_kyouka_failure_frame("confirm_missing", activity_id="hyakki")
                raise FlowAborted("没认到出阵确认页，已留图")
            remaining = self._hyakki_tokens(cfg, confirm=True)
            if remaining is None:
                raise FlowAborted("出阵确认页的令牌数量没读清")
            if remaining == 0:
                close = self._match_template_config(cfg.get("confirm_close", {}))
                if not close or not self.device.click(close):
                    raise FlowAborted("令牌用完了，关闭出阵确认页失败")
                yield f"{_TAG} 通行令牌用完了，本次打了 {index} 局，收工"
                return
            if not self._confirm_departure(cfg):
                raise FlowAborted("出阵确认失败")
            if not (yield from self._kyouka_wait_battle_result(cfg)):
                raise FlowAborted("战斗未能结算")

            # 战果页「击破敌人」对应得分。实际击破数用回到路线页后的差分。
            _, stamp = self._kyouka_read_result(cfg)
            if not self._kyouka_tap_until(
                cfg, lambda: self._kyouka_on_exp_page(cfg), can_tap=on_result
            ):
                self._save_kyouka_failure_frame("exp_missing", activity_id="hyakki")
                raise FlowAborted("没等到经验结算，已留图")
            exp_roi = cfg.get("total_exp_ocr", {}).get("roi")
            exp = _ocr_int(self.device, exp_roi) if exp_roi else None
            returned = self._hyakki_eye_page if eye else self._hyakki_route_page
            if not self._kyouka_tap_until(cfg, returned, can_tap=on_result):
                self._save_kyouka_failure_frame("return_missing", activity_id="hyakki")
                raise FlowAborted("结算后没回到迎击路线，已留图")
            after = _ocr_int(self.device, _KILLS_ROI)
            payload = {"route": route, "enemy": enemy, "sequence": index + 1}
            parts = []
            if stamp:
                payload["evaluation"] = stamp
                parts.append(f"评价{stamp}")
            if before is not None and after is not None and 0 <= after - before <= 60:
                payload["kills"] = after - before
                parts.append(f"击破 +{after - before}")
            if exp is not None and 0 <= exp <= 10_000_000:
                payload["exp"] = exp
                parts.append(f"经验 +{exp}")
            self.record_event("hyakki.round_completed", **payload)
            detail = f"（{'，'.join(parts)}）" if parts else ""
            yield f"{_TAG} ✓ 第 {index + 1} 局收工{detail}"
        yield f"{_TAG} 全部 {max_rounds} 局跑完，收工"

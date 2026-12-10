# -*- coding: utf-8 -*-
"""
上层业务：对大规模作战强化计划（限时活动，专用流程，别抄去别的地方）

流程（2026-11-26 实机录屏 .tmp/kyouka_capture 26 帧校准）：
  本丸 → 出阵 → 左栏「活动」tab → 活动主页（横幅「对大规模战强化计划」）
  → 点难度卡（一初级/二中级/三上级/四特级）→ 部队选择页（标准页，仅第一部队）
  →（可选）疲劳闸 → 统一安全出阵链 → 出阵确认
  → 连续自动战斗（最多 10 回合，无地图走位、无阵形选择，全程不点屏）
  → 战斗结果·战果页（逐项计分 + 评价印章）→ 战斗结果·经验页
  → 黑屏樱花转场 → 回活动主页，差分敌击破数/评价特记账

安全说明：
  - 虚拟伤害活动：受的伤和丢的刀装回本丸复原，不碎刀；但重伤/疲劳拦截
    照常（出阵链复用 BattleMixin._safe_depart_stream + _confirm_departure，
    与联队战同一套伤损印章识别，不手搓）
  - 令牌（出阵手形）上限 6 张、每日 5:00/17:00 各回 3 张：默认不自动小判
    补充，令牌耗尽 = 正常收工（不判红）；auto_refill 的补充确认页坐标
    未实测，配置占位不齐时宁可收工也不乱点
  - 出阵确认是活动专属页（标题「出阵」+ 决定，2026-12-03 运行帧定标）：
    点决定前复查页内令牌，读到 0 就关窗收工，绝不带着 0 票点决定
  - 评价印章只认单字（特/优/良/可），认不出就如实说，不硬猜
  - 战斗中（剩余回合数倒数）原则上不点屏，只等「战斗结果」横幅；
    唯一例外是教学气泡暂停战斗：画面连续静止约 24s 点一次安全区
    唤醒（2026-12-03 实测「支援攻击发动了」气泡冻住战斗 294s）
"""

import re
import time
from datetime import datetime

from ..device_adapter import roi_4to4
from ..runtime_paths import DEBUG_DIR
from .raid import _ocr_int

_TAG = "[强化训练]"


def _fatigue_values(tokens) -> list:
    """部队选择页疲劳列 OCR 词元 → [疲劳值, ...]。

    「疲劳」标签与「NN/100」值按 y 配对（同一行 ±14px），分母必须是 100，
    防止把上一行「生存 NN/NN」误当疲劳（两行行距约 21px）。
    """
    rows = [(str(text), pt.y) for text, pt in tokens]
    labels = [y for text, y in rows if "疲劳" in text]
    values = []
    for text, y in rows:
        match = re.search(r"(\d{1,3})\D{0,2}/\D{0,2}(\d{1,3})", text)
        if not match or match.group(2) != "100":
            continue
        if any(abs(y - label_y) <= 14 for label_y in labels):
            values.append(int(match.group(1)))
    return values


class KyoukaMixin:
    """对大规模作战强化计划。依赖宿主类的 navigate_to_stream、
    _click_point、_safe_depart_stream、_confirm_departure、
    recover_network_stream。"""

    def _save_kyouka_failure_frame(self, reason: str, *, activity_id="kyouka"):
        """停在未知界面时留下运行帧，供事后定位。"""
        try:
            DEBUG_DIR.mkdir(parents=True, exist_ok=True)
            path = DEBUG_DIR / f"{activity_id}_{reason}_{datetime.now():%Y%m%d_%H%M%S}.png"
            if self.device.save_screenshot(str(path), force=True):
                return path
        except Exception:
            pass
        return None

    # ---------- 活动主页读数 ----------

    def _kyouka_count_lit_tokens(self, cfg: dict, icons_key: str = "token_icons"):
        """数令牌行的亮图标数（亮的=可用）。读不出返回 None。

        亮图标是橙色（R 明显大于 B），灰图标接近底色；按配置的中心点
        逐个小块数橙色像素。像素判别基于 ADB 帧校准，运行帧待验——
        判 0 宁可偏严（顶多少打一局），不误放。
        icons_key：活动主页读 token_icons，出阵确认页读 confirm_tokens
        （两处令牌行 y 坐标不同，2026-12-03 运行帧定标）。
        """
        icons = cfg.get(icons_key, {})
        centers = icons.get("centers_x") or []
        if not centers:
            return None
        y1, y2 = icons.get("y", [195, 240])
        half = int(icons.get("half_width", 18))
        need = int(icons.get("orange_min", 50))
        frame = self.device.screenshot(force=True)
        if frame is None:
            return None
        lit = 0
        for cx in centers:
            patch = frame[y1:y2, max(0, int(cx) - half):int(cx) + half]
            if patch.size == 0:
                continue
            red = patch[:, :, 2].astype(int)
            blue = patch[:, :, 0].astype(int)
            if int(((red - blue) > 40).sum()) >= need:
                lit += 1
        return lit

    def _kyouka_read_counters(self, cfg: dict):
        """读活动主页的敌击破数/评价特累计；读不出为 None（记账旁路）。"""
        kills_cfg = cfg.get("kills_total_ocr", {})
        eval_cfg = cfg.get("eval_total_ocr", {})
        kills = _ocr_int(self.device, kills_cfg["roi"]) if kills_cfg.get("roi") else None
        evals = _ocr_int(self.device, eval_cfg["roi"]) if eval_cfg.get("roi") else None
        return kills, evals

    # ---------- 令牌补充（占位待实测） ----------

    def _kyouka_refill_stream(self, cfg: dict, *, verify_purchase=None, read_tokens=None):
        """打开补充页、确认一次，返回活动页后验票。"""
        tag = cfg.get("log_tag", _TAG)
        dialog = cfg.get("refill_dialog", {})
        anchor = dialog.get("anchor", {})
        done = dialog.get("done", {})
        button = cfg.get("refill_button")
        ready = (button and anchor.get("expected") and anchor.get("roi")
                 and dialog.get("confirm_target")
                 and done.get("expected") and done.get("roi"))
        if not ready:
            yield (f"{tag} 令牌用完了，自动补充页还没实测校准，"
                   "本次不补票，收工")
            return False
        self._click_point(button)
        time.sleep(1.5)
        opened = False
        for _ in range(8):
            frame = self.device.screenshot(force=True)
            if ((verify_purchase is None or frame is not None)
                and self.device.ocr(anchor["expected"], roi_4to4(*anchor["roi"]))):
                opened = True
                break
            time.sleep(0.6)
        if not opened:
            yield (f"{tag} 令牌补充页没打开，不乱点，停止；"
                   "请手动看一眼游戏画面")
            return False
        if verify_purchase is not None and not verify_purchase():
            yield f"{tag} 补充数量、价格或确认按钮未核实，停止付款"
            return False
        self._click_point(dialog["confirm_target"])
        time.sleep(1.5)
        for _ in range(8):
            self.device.screenshot(force=True)
            if self.device.ocr(done["expected"], roi_4to4(*done["roi"]),
                               match_mode=done.get("match_mode", "contains")):
                break
            time.sleep(0.6)
        else:
            yield (f"{tag} 令牌补充结果没确认，停止点击，"
                   "防止重复消费小判")
            return False
        lit = read_tokens() if read_tokens is not None else self._kyouka_count_lit_tokens(cfg)
        if lit:
            yield f"{tag} 🎫 令牌补充完成，现有 {lit} 张可用"
            return True
        yield f"{tag} 补充后令牌数没读清，停止，请手动看一眼"
        return False

    # ---------- 疲劳闸 ----------

    def _kyouka_fatigue_gate(self, cfg: dict, threshold: int):
        """部队选择页读全队疲劳，最低值到线就收工（yield from 接返回值）。

        Returns: True=放行；False=已到停止线（消息已 yield）。
        一个值都读不出来时不拦路（疲劳只影响发挥，重伤另有出阵链兜底），
        如实记一句继续。
        """
        column = cfg.get("fatigue_column_roi", [285, 100, 435, 710])
        tag = cfg.get("log_tag", _TAG)
        tokens = self.device.ocr_all(roi_4to4(*column))
        values = _fatigue_values(tokens)
        if not values:
            yield f"{tag} 全队疲劳没读清，本局不拦，继续出阵"
            return True
        lowest = min(values)
        if lowest < threshold:
            yield (f"{tag} 部队疲劳最低 {lowest}/100，到停止线 "
                   f"{threshold} 了，已达到停止条件，收工")
            return False
        yield f"{tag} 全队疲劳最低 {lowest}/100，在线内，放行"
        return True

    # ---------- 战斗等待与结算 ----------

    def _kyouka_battle_visible(self, cfg: dict) -> bool:
        """战斗已开打的信号：剩余回合数倒数 / 远战白刃战标题 / 战斗结果。"""
        start_cfg = cfg.get("battle_start_ocr", {})
        roi_raw = start_cfg.get("roi")
        if roi_raw and self.device.ocr(start_cfg.get("expected", "剩余回合数"),
                                       roi_4to4(*roi_raw)):
            return True
        return bool(self.device.template_match(
            cfg.get("battle_result_template", "battle/ui战斗结果.png")))

    def _kyouka_wait_battle_result(self, cfg: dict):
        """出阵后等「战斗结果」横幅：本活动全程自动战斗，只观察不点屏。
        例外：首次触发教学气泡（支援攻击/阵太鼓）会暂停战斗等点击才继续
        （2026-12-03 实测冻住 294s），画面连续静止约 24s 就点一次安全区
        唤醒，最多唤醒 6 次，再冻就认栽留图安全停。"""
        template = cfg.get("battle_result_template", "battle/ui战斗结果.png")
        tag = cfg.get("log_tag", _TAG)
        timeout = int(cfg.get("battle_timeout_sec", 900))
        start = time.time()
        prev = None
        frozen = 0
        wakeups = 0
        for i in range(timeout):
            if i % 15 == 0:
                yield f"{tag} 战斗进行中（已等 {int(time.time() - start)}s）..."
                peek = getattr(self, "quick_peek", None)
                if callable(peek):
                    peek(tag=cfg.get("activity_id", "kyouka"))
            frame = self.device.screenshot(force=True)
            net = yield from self.recover_network_stream()
            if net is None:
                yield f"{tag} ⚠️ 断网恢复失败，战斗等待安全停止"
                return False
            if net == "home":
                yield (f"{tag} ⚠️ 断网恢复后落在本丸，这局打到哪不明，"
                       "安全停止")
                return False
            if self.device.template_match(template):
                return True
            if frame is not None:
                import numpy as np
                small = frame[::16, ::16].astype(np.int16)
                if prev is not None and prev.shape == small.shape:
                    frozen = frozen + 1 if float(np.abs(small - prev).mean()) < 3.0 else 0
                else:
                    frozen = 0
                prev = small
                if frozen >= 24:
                    if wakeups >= 6:
                        yield (f"{tag} ⚠️ 战斗画面长时间静止，唤醒多次无效，"
                               "强制停，你去看看卡哪了")
                        self._save_kyouka_failure_frame(
                            "battle_frozen", activity_id=cfg.get("activity_id", "kyouka"))
                        return False
                    self._click_point(cfg.get("skip_tap", [640, 360]))
                    wakeups += 1
                    frozen = 0
                    yield (f"{tag} 战斗画面静止，点一下唤醒教学气泡"
                           f"（第 {wakeups} 次）")
            time.sleep(1.0)
        yield f"{tag} ⚠️ 等战斗结果超时，强制停，你去看看卡哪了"
        self._save_kyouka_failure_frame(
            "battle_timeout", activity_id=cfg.get("activity_id", "kyouka"))
        return False

    def _kyouka_read_result(self, cfg: dict):
        """战果页读数：本次记录计数会滚动上涨，等稳定再采；评价印章同窗口
        蹲守。Returns: (击破敌人 or None, 评价单字 or None)——读不到就如实
        返回 None，不硬猜。"""
        score = cfg.get("score_ocr", {})
        kills_roi = score.get("kills")
        stamp_cfg = cfg.get("stamp_ocr", {})
        grades = stamp_cfg.get("grades", ["特", "优", "良", "可"])
        stamp_roi = stamp_cfg.get("roi")
        kills = None
        stamp = None
        last = None
        stable = 0
        start = time.time()
        while time.time() - start < 12:
            self.device.screenshot(force=True)
            if kills_roi:
                value = _ocr_int(self.device, kills_roi)
                if value is not None:
                    stable = stable + 1 if value == last else 0
                    last = value
                    kills = value
            if stamp is None and stamp_roi:
                for text, _pt in self.device.ocr_all(roi_4to4(*stamp_roi)):
                    if str(text).strip() in grades:
                        stamp = str(text).strip()
                        break
            # 计数两连读稳定、且印章已到手（或蹲了 8 秒还没来）才收
            if stable >= 1 and (stamp or time.time() - start > 8):
                break
            time.sleep(1.0)
        return kills, stamp

    def _kyouka_tap_until(self, cfg: dict, check, tries: int = 12, *, can_tap=None) -> bool:
        """点安全区翻页/跳黑屏转场，直到锚点出现。"""
        for i in range(tries):
            frame = self.device.screenshot(force=True)
            if check():
                return True
            if i % 2 == 1 and (can_tap is None or (frame is not None and can_tap())):
                self._click_point(cfg.get("skip_tap", [640, 360]))
            time.sleep(1.0)
        self.device.screenshot(force=True)
        return bool(check())

    def _kyouka_on_exp_page(self, cfg: dict) -> bool:
        anchor = cfg.get("exp_page_ocr", {})
        if not anchor.get("roi"):
            return False
        return bool(self.device.ocr(anchor.get("expected", "总经验值"),
                                    roi_4to4(*anchor["roi"])))

    def _kyouka_on_home(self, cfg: dict) -> bool:
        banner = cfg.get("banner_ocr", {})
        if not banner.get("roi"):
            return False
        return bool(self.device.ocr(banner.get("expected", "对大规模战强化计划"),
                                    roi_4to4(*banner["roi"])))

    def _wait_for_activity_home(self, cfg: dict) -> bool:
        """找活动横幅，必要时点左栏「活动」；热更下载期间等转花。"""
        tab = cfg.get("activity_tab", {}).get("ocr", {})
        tries = 0
        loading_waits = 0
        while tries < 8:
            self.device.screenshot(force=True)
            if self._kyouka_on_home(cfg):
                return True
            probe = getattr(self.device, "looks_like_loading", None)
            if callable(probe) and probe():
                loading_waits += 1
                if loading_waits > 60:
                    break
                time.sleep(1.5)
                continue
            loading_waits = 0
            tries += 1
            if tab.get("roi") and tab.get("expected"):
                hit = self.device.ocr(tab["expected"], roi_4to4(*tab["roi"]))
                if hit:
                    self.device.click(hit)
                    time.sleep(2.0)
                    continue
            time.sleep(1.0)
        return False

    # ---------- 主流程 ----------

    def kyouka_stream(self, difficulty: int = 3, max_rounds: int = 1,
                      auto_refill: bool = False, stop_on_fatigue: bool = True,
                      max_buys: int = None):
        """
        流式跑对大规模作战强化计划

        Args:
            difficulty: 难度 1初级/2中级/3上级/4特级（默认上级）
            max_rounds: 打几局（一局 = 点难度卡到回到活动主页）
            auto_refill: 令牌耗尽时是否尝试小判补充（补充确认页坐标
                         待实测，配置不齐时宁可收工也不乱点）
            stop_on_fatigue: 部队选择页全队最低疲劳到线就收工
            max_buys: 本次最多小判补几次令牌，不给就读配置
                      kyouka.max_buys_per_run

        Yields:
            str: 执行状态消息
        """
        cfg = self.config.get("kyouka", {})
        if not cfg:
            yield f"{_TAG} 未配置强化训练"
            return
        # 活动限定：只有第一部队能出阵（游戏机制，不是脚本偷懒）
        team_no = 1
        teams = self.config.get("team_select", {}).get("teams", {})
        if str(team_no) not in teams:
            yield f"{_TAG} 配置里没有部队{team_no}的坐标"
            return
        cards = cfg.get("difficulty_cards", {})
        if str(difficulty) not in cards:
            yield f"{_TAG} 难度{difficulty}的卡面坐标尚未配置，本次不出阵"
            return
        max_buys_allowed = (int(max_buys) if max_buys is not None
                            else int(cfg.get("max_buys_per_run", 3)))
        self._ticket_buys = 0

        # ========== 1. 导航到出阵 ==========
        yield f"{_TAG} 正在导航到出阵..."
        for nav_msg in self.navigate_to_stream("出阵"):
            yield nav_msg
        if self.current_location != "出阵":
            yield f"{_TAG} 到达出阵失败"
            return

        if not self._wait_for_activity_home(cfg):
            yield f"{_TAG} 没能进入活动主页（活动结束了？），停止"
            return
        yield f"{_TAG} 到达活动主页"
        self.set_progress("kyouka")

        # ========== 3. 逐局跑 ==========
        done = 0
        for round_no in range(1, max_rounds + 1):
            if self._expedition_takeover_requested():
                # 只在已确认上一局结束的边界交接；当前局尚未出发。
                self._expedition_takeover_remaining = max_rounds - round_no + 1
                yield f"{_TAG} 🚩 远征排班请求接管：不开新局，安全收工"
                return
            yield f"{_TAG} ===== 第 {round_no}/{max_rounds} 局（难度{difficulty}）====="

            # 3.1 家底：敌击破数/评价特本局出发前读一次，回主页再读算差分；
            #     令牌亮图标数决定还打不打得起
            kills_before, eval_before = self._kyouka_read_counters(cfg)
            lit = self._kyouka_count_lit_tokens(cfg)
            if lit == 0:
                if auto_refill:
                    if not (yield from self._kyouka_refill_stream(cfg)):
                        return
                else:
                    yield (f"{_TAG} 令牌用完了，本次打了 {done} 局，收工；"
                           "想加班请开自动补充或等每日 5:00/17:00 回票")
                    return
            elif lit is None:
                yield f"{_TAG} 令牌数没读清，照常尝试出阵（不够游戏会自己弹窗）"
            else:
                yield f"{_TAG} 令牌还剩 {lit} 张"

            # 3.2 点难度卡进部队选择；第一下可能只是选中卡片，没开页再点一次
            self._click_point(cards[str(difficulty)])
            time.sleep(1.2)
            if not self._wait_for_team_select(cfg, attempts=6):
                self._click_point(cards[str(difficulty)])
                time.sleep(1.2)
                if not self._wait_for_team_select(cfg, attempts=6):
                    self._save_kyouka_failure_frame("team_select_missing")
                    yield f"{_TAG} 部队选择界面没打开，已留图并停止"
                    return

            # 3.3 疲劳闸（虚拟伤害不碎刀，但疲劳照攒，到线就收工）
            if stop_on_fatigue:
                threshold = int(cfg.get("fatigue_stop_threshold", 20))
                if not (yield from self._kyouka_fatigue_gate(cfg, threshold)):
                    return

            # 3.4 统一出阵链：选队、伤势、刀装、补票和重伤拦截都在这里
            allow_refill = auto_refill and self._ticket_buys < max_buys_allowed
            refill_state = {"used": False}
            token_out = False
            stream = self._safe_depart_stream(
                cfg, team_no, _TAG, repair_threshold="heavy",
                auto_refill=allow_refill, refill_state=refill_state)
            while True:
                try:
                    msg = next(stream)
                except StopIteration as stop:
                    ok, _ = stop.value
                    break
                if "票用完了" in msg and "已关闭弹窗" in msg:
                    token_out = True
                yield msg
            if refill_state["used"]:
                self._ticket_buys += 1
            if not ok:
                if token_out:
                    yield (f"{_TAG} 令牌用完了，本次打了 {done} 局，收工")
                else:
                    yield f"{_TAG} 出阵安全检查没通过，本次停止"
                return

            # 3.5 专属确认页（标题「出阵」OCR + 决定按钮模板双门闩，
            #     2026-12-03 运行帧定标）。认出后先复查页内令牌再点决定：
            #     票 0 点决定会弹什么没实测过，宁可关窗收工也不乱点；
            #     确认页认不到时保留「无确认直接开打」的战斗信号兜底
            confirm_seen = False
            for _ in range(10):
                self.device.screenshot(force=True)
                if self._match_departure_prompt(cfg):
                    confirm_seen = True
                    break
                time.sleep(0.5)
            if confirm_seen:
                lit_here = self._kyouka_count_lit_tokens(
                    cfg, icons_key="confirm_tokens")
                if lit_here == 0:
                    close = self._match_template_config(
                        cfg.get("confirm_close", {}))
                    if close:
                        self.device.click(close)
                        time.sleep(1.0)
                        yield (f"{_TAG} 确认页令牌已空，没点决定，已关窗，"
                               f"本次打了 {done} 局，收工")
                    else:
                        yield (f"{_TAG} 确认页令牌已空，没点决定；关窗按钮"
                               "没认出，请手动关一下，收工")
                    return
                if lit_here is not None:
                    yield f"{_TAG} 确认页令牌 {lit_here} 张，点决定"
            if confirm_seen and self._confirm_departure(cfg):
                yield f"{_TAG} 出发，进入战斗"
            elif not confirm_seen and self._kyouka_wait_battle_open(cfg):
                yield (f"{_TAG} 确认弹窗没认到，但战斗已开打"
                       "（本活动可能无二次确认，待实测），继续盯战斗")
            else:
                self._save_kyouka_failure_frame("confirm_missing")
                yield f"{_TAG} 找不到出阵确认，已留图并停止"
                return

            # 3.6 战斗等待：全程自动，只观察不点屏
            if not (yield from self._kyouka_wait_battle_result(cfg)):
                return

            # 3.7 战果页：等计数稳定 + 蹲评价印章
            kills_round, stamp = self._kyouka_read_result(cfg)
            stamp_text = f"评价{stamp}" if stamp else "评价印章没认出来，不硬猜"
            yield f"{_TAG} 本局战果：{stamp_text}" + (
                f"，击破敌人 {kills_round}" if kills_round is not None
                else "，击破数没读清")

            # 3.8 翻经验页读经验，再翻回活动主页
            if not self._kyouka_tap_until(cfg, lambda: self._kyouka_on_exp_page(cfg)):
                self._save_kyouka_failure_frame("exp_page_missing")
                yield f"{_TAG} 没等到经验结算页，已留图并停止"
                return
            sage_cfg = cfg.get("sage_exp_ocr", {})
            total_cfg = cfg.get("total_exp_ocr", {})
            sage_exp = (_ocr_int(self.device, sage_cfg["roi"])
                        if sage_cfg.get("roi") else None)
            total_exp = (_ocr_int(self.device, total_cfg["roi"])
                         if total_cfg.get("roi") else None)
            if not self._kyouka_tap_until(cfg, lambda: self._kyouka_on_home(cfg)):
                self._save_kyouka_failure_frame("home_missing")
                yield f"{_TAG} 回活动主页没认到横幅，已留图并停止"
                return

            # 3.9 差分记账
            kills_after, eval_after = self._kyouka_read_counters(cfg)
            kills_delta = (kills_after - kills_before
                           if kills_after is not None and kills_before is not None
                           else None)
            eval_delta = (eval_after - eval_before
                          if eval_after is not None and eval_before is not None
                          else None)
            if hasattr(self, "record_event"):
                payload = {"difficulty": difficulty, "sequence": round_no}
                if stamp:
                    payload["evaluation"] = stamp
                if kills_delta is not None and 0 <= kills_delta <= 100_000:
                    payload["kills"] = kills_delta
                if total_exp is not None and 0 <= total_exp <= 10_000_000:
                    payload["exp"] = total_exp
                if eval_delta is not None and 0 <= eval_delta <= 10:
                    payload["eval_t"] = eval_delta
                self.record_event("kyouka.round_completed", **payload)
            parts = [stamp_text]
            parts.append(f"击破 +{kills_delta}" if kills_delta is not None
                         else "击破差分未读清")
            if total_exp is not None:
                parts.append(f"经验 +{total_exp}")
            if eval_after is not None:
                parts.append(f"评价特累计 {eval_after}")
            yield f"{_TAG} ✓ 第 {round_no} 局收工：" + "，".join(parts)
            done += 1

        yield f"{_TAG} 全部 {max_rounds} 局跑完，收工"
        return

    def _kyouka_wait_battle_open(self, cfg: dict, attempts: int = 10) -> bool:
        """确认弹窗认不到时的兜底：等战斗开打信号，区分开打与卡死。"""
        for _ in range(attempts):
            self.device.screenshot(force=True)
            if self._kyouka_battle_visible(cfg):
                return True
            time.sleep(1.0)
        return False

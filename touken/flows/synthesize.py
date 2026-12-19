# -*- coding: utf-8 -*-
"""
上层业务：合成（日课一次，白名单喂刀）

规矩（用户亲授）：
  1. 本体直接点第一把带"选择"按钮的刀（远征/修行的刀没按钮，天然跳过）
  2. 素材只喂白名单里的不稀有刀（跟刀解同一份名单）
  3. 素材界面先取消勾选"显示保护中的刀剑男士"，锁刀直接不显示
  4. 选中素材 → 合成（灰的不点）→ 二次确认 → 动画不管它自己关

坐标（真机校准）：
  本体列表行心 y [166,268,369,470,572,666]，行距 101
  本体选择按钮 x≈1220；素材选择按钮 x≈1068
  素材名字中心在同行选择按钮下约 35 像素，滚动后按实际位置配对
  保护勾选框 (140,100)，红✓检测区 x[133,151] y[93,112]
  合成按钮模板区 x[1130,1275] y[560,700]；确认弹窗 确认 (785,630)
"""

import time

import cv2

from ..device_adapter import roi_4to4, Point
from .. import cn_ocr, sword_db
from .sugar import selection_filter_checked
from .smith import DISMANTLE_WHITELIST

_ROW_CY = [166, 268, 369, 470, 572, 666]


class SynthesizeMixin:
    """合成。依赖宿主类的 navigate_to_stream、device。"""

    def synthesize_stream(self, dry_run: bool = False):
        """
        流式合成：第一把本体 + 一把白名单素材，做掉日课

        Yields:
            str: 执行状态消息
        """
        yield "[合成] 正在导航到强化..."
        for nav_msg in self.navigate_to_stream("强化"):
            yield nav_msg
        if self.current_location != "强化":
            yield "[合成] 到达强化失败"
            return
        time.sleep(1.5)

        # ---- 选本体：第一把带选择按钮的 ----
        self.device.screenshot(force=True)
        base_pt = None
        for cy in _ROW_CY:
            base_pt = self.device.template_match(
                "选择png.png", roi_4to4(1150, cy - 45, 1275, cy + 45), threshold=0.75)
            if base_pt:
                break
        if not base_pt:
            yield "[合成] 没找到能选的本体，放弃"
            return
        self.device.click(base_pt)
        time.sleep(2.0)

        # ---- 素材界面：取消勾选"显示保护中的刀剑男士" ----
        self.device.screenshot(force=True)
        if not self.device.ocr("一键选择", roi_4to4(1130, 400, 1275, 470)):
            yield "[合成] 没进到素材选择界面，放弃"
            return
        if selection_filter_checked(self.device.screenshot()):
            self.device.click(Point(140, 100))
            time.sleep(1.5)

        hit = yield from self._find_compose_material()
        if not hit:
            return
        name, btn = hit
        if dry_run:
            yield f"[合成] 找到白名单素材 {name}（演习模式，不选素材）"
            return

        self.device.click(btn)
        time.sleep(1.5)

        # ---- 点合成（灰色配不上模板，天然防呆）----
        self.device.screenshot(force=True)
        if not self._compose_count_is(1):
            yield "[合成] 未确认只选中一振素材，停止合成"
            return
        yield f"[合成] 已选白名单素材 {name}"
        go = self.device.template_match(
            "合成.png", roi_4to4(1130, 560, 1275, 700), threshold=0.7)
        if not go:
            yield "[合成] 合成按钮没亮（本体属性可能满了），放弃"
            return
        self.device.click(go)
        time.sleep(2.0)

        # ---- 二次确认 ----
        self.device.screenshot(force=True)
        if not self.device.ocr("是否确认", roi_4to4(350, 100, 930, 160)):
            yield "[合成] 确认弹窗没出现，放弃"
            return
        from ..game_state import begin_operation, confirm_operation
        boundary = begin_operation(self.device)
        self.device.click(Point(785, 630))

        # ---- 等动画自己演完，回到素材界面（认一键选择按钮，跟炼糖同款判据）----
        for _ in range(15):
            time.sleep(2.0)
            self.device.screenshot(force=True)
            if self.device.template_match("一键选择.png", threshold=0.75):
                break
        outcome = confirm_operation(self.device, boundary, "compose")
        if outcome is True:
            if hasattr(self, "record_event"):
                self.record_event("synthesize.completed", confirmed=True)
            yield f"[合成] 合成完成: {name} 已喂"
        elif outcome is False:
            yield "[合成] 游戏拒绝本次合成，本次停止"
        else:
            yield "[合成] 未确认合成结果，本次停止，不再重复消耗刀剑"

    def _compose_count_is(self, count):
        tokens = cn_ocr.read_region(self.device.screenshot(), roi_4to4(1135, 275, 1260, 310))
        text = "".join(t for t, *_ in sorted(tokens, key=lambda r: r[1]))
        return sword_db._normalize(text) == f"{count}/30"

    @staticmethod
    def _compose_untrained(frame, cy):
        # 同名未锁刀也可能已练过。等级、乱舞分行放大，避免把两行连读成一个数。
        for y in (cy - 27, cy - 6):
            cell = cv2.resize(frame[y-10:y+10, 710:797], None, fx=3, fy=3)
            tokens = cn_ocr.read_region(cell, roi_4to4(0, 0, 261, 60))
            if "".join(t for t, *_ in sorted(tokens, key=lambda r: r[1])) != "1级":
                return False
        return True

    def _compose_candidate(self, frame, names):
        rows = cn_ocr.read_region(frame, roi_4to4(430, 125, 650, 685), min_score=0.9)
        for raw, _, y, _ in sorted(rows, key=lambda row: row[2]):
            name = sword_db._normalize(raw)
            if name not in names or not 190 <= y <= 670:
                continue
            cy = y - 35
            btn = self.device.template_match(
                "选择png.png", roi_4to4(1000, cy - 45, 1120, cy + 45), threshold=0.75)
            if btn and abs(btn.y - cy) <= 7 and self._compose_untrained(frame, btn.y):
                return name, btn
        return None

    def _find_compose_material(self):
        allowed = self.config.get("dismantle", {}).get("whitelist", DISMANTLE_WHITELIST)
        names = {sword_db._normalize(n) for n in allowed if n}
        if not names:
            yield "[合成] 素材白名单为空，放弃合成"
            return
        previous = None
        for page in range(1, 201):
            frame = self.device.screenshot(force=True)
            if selection_filter_checked(frame) is not False or not self._compose_count_is(0):
                yield "[合成] 未确认已隐藏保护刀且未选素材，停止合成"
                return
            hit = self._compose_candidate(frame, names)
            if hit:
                time.sleep(0.3)
                frame = self.device.screenshot(force=True)
                if selection_filter_checked(frame) is False and self._compose_count_is(0):
                    second = self._compose_candidate(frame, names)
                    if second and second[0] == hit[0] and abs(second[1].y - hit[1].y) <= 5:
                        return second
                yield "[合成] 素材复核失败，停止合成"
                return
            # 滚动条亮色滑块。没有滚动条时列表只有一屏。
            thumb = (frame[127:683, 1111:1116].mean(axis=(1, 2)) > 205).nonzero()[0]
            if not len(thumb) or thumb[-1] >= 552:
                yield "[合成] 素材列表已到底，没找到可选的白名单素材，放弃合成"
                return
            if previous is not None and thumb[0] <= previous:
                yield "[合成] 素材列表未向下移动，停止合成"
                return
            previous = thumb[0]
            yield f"[合成] 第 {page} 屏没有合适素材，继续往下找"
            if not self.device.swipe(700, 560, 700, 300, 850):
                yield "[合成] 素材翻页失败，停止合成"
                return
            time.sleep(2.0)
        yield "[合成] 素材翻页达到上限，停止合成"

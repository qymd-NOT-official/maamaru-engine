# -*- coding: utf-8 -*-
"""日服演练的画面适配。挑选对手和累计胜场复用公共循环。"""
from __future__ import annotations

import re
import time

from . import jp_browser, jp_game_device, jp_ocr, jp_vision, sword_db
from .device_adapter import Point
from .flow_control import FlowAborted
from .flows.practice_loop import PracticeLoopMixin
from .jp_sally import JpNavigator, NAV_TIMEOUT, SallyStop, SCREENS
from .telemetry import get_jp_telemetry_store

# 2026-12-11 日服实机用 JpGameDevice.screenshot 标定，裁剪同源画面的按钮和标题。
_LIST_Y = (277, 397, 517, 637, 757)
_TEAM_X = (220, 348, 482, 615, 749)
_UNKNOWN_MEMBER = {'name': '未识别成员', 'type': '未知', 'id': None}
_OCR_NAME_VARIANTS = {'大俱利伽羅': '大倶利伽羅'}
_PRACTICE_SCREENS = (
    ('practice_list', ('practice/list',)),
    ('practice_opponent', ('practice/opponent',)),
    ('practice_team', ('practice/team', 'practice/start')),
)
_ROUTE = {
    'home': ('hit', 'home/catalog', '目录按钮'),
    'directory': ('hit', 'directory/practice', '目录演练入口'),
    'practice_opponent': ('hit', 'practice/back', '返回对手列表'),
    'practice_team': ('hit', 'practice/back', '返回对手情报'),
}


def _text(image, box, scale=1):
    crop = image.crop(box)
    if scale != 1:
        crop = crop.resize((crop.width * scale, crop.height * scale))
    return ''.join(value for value, _ in jp_ocr.read(crop, min_score=.65))


def _region(image, box):
    x1, y1, x2, y2 = box
    return (x1 / image.width, y1 / image.height,
            (x2 - x1) / image.width, (y2 - y1) / image.height)


class JpPractice(JpNavigator, PracticeLoopMixin):
    SCREENS = SCREENS[:5] + _PRACTICE_SCREENS + SCREENS[5:]

    def _practice_view_config(self, team_no, formation_mode, formation):
        return {'team_no': team_no or 2}

    def _practice_goto(self):
        yield '[演练] 前往日服演练对手列表'
        self._navigate(_ROUTE, frozenset({'practice_list'}), '前往演练')
        return True

    def _list_frame(self):
        image = self.device.screenshot(force=True)
        if self.classify(image) != 'practice_list':
            raise SallyStop('没确认到演练对手列表，已停止')
        return image

    def _practice_fetch_rows(self):
        return None

    @staticmethod
    def _result(image, row):
        y = _LIST_Y[row]
        result = _text(image, (1349, y - 59, 1427, y + 51), 2)
        if '勝利' in result:
            return 'win'
        if '敗北' in result:
            return 'lose'
        return 'unknown'

    def _scan_existing_results(self):
        image = self._list_frame()
        return {row: result for row in range(len(_LIST_Y))
                if (result := self._result(image, row)) != 'unknown'}

    @staticmethod
    def _offer(image, row):
        y = _LIST_Y[row]
        hit = jp_vision.find(image, 'practice/offer',
                             roi=_region(image, (1349, y - 47, 1425, y + 46)))
        if not hit:
            return None
        # 灰色停用按钮形状相同，用左上无文字的底色区分。
        x, center_y = round(hit.nx * image.width), round(hit.ny * image.height)
        if max(image.getpixel((x - 20, center_y - 30))) > 75:
            return None
        return Point(x, center_y)

    def _scan_list_order(self):
        image = self._list_frame()
        return [row for row in range(len(_LIST_Y)) if self._offer(image, row)]

    def _inspect_opponent(self, row):
        image = self._list_frame()
        point = self._offer(image, row)
        if point is None:
            return None
        y = _LIST_Y[row]
        title = _text(image, (687, y - 49, 950, y - 19)) or f'对手{row + 1}'
        self.device.click(point)
        self._wait(frozenset({'practice_opponent'}), NAV_TIMEOUT,
                           frozenset({'practice_list', 'loading', 'unknown'}), '读取演练对手')
        image = self.device.screenshot(force=True)
        return {'title': title, 'members': self._read_members(image), 'source': 'screen'}

    def _back_to_list(self):
        image = self.device.screenshot(force=True)
        if self.classify(image) != 'practice_opponent':
            raise SallyStop('当前画面不是演练对手情报，已停止')
        self._click_hit('practice/back', '返回对手列表', image=image)
        self._wait(frozenset({'practice_list'}), NAV_TIMEOUT,
                   frozenset({'practice_opponent', 'loading', 'unknown'}), '返回对手列表')

    def _ensure_on_list(self):
        return self.classify(self.device.screenshot(force=True)) == 'practice_list'

    def record_event(self, event_type, **payload):
        return get_jp_telemetry_store().record_event(event_type, {'server': 'jp', **payload})

    def _read_members(self, image):
        stats = jp_vision.find(image, 'practice/mobility')
        if not stats:
            self._click_hit('practice/stats-toggle', '切换对手能力', image=image)
            time.sleep(self.poll)
            image = self.device.screenshot(force=True)
            if self.classify(image) != 'practice_opponent':
                raise SallyStop('切换能力后没认出对手情报，已停止')
            stats = jp_vision.find(image, 'practice/mobility')
        members = []
        for slot in range(6):
            offset = round(slot * 102.5)
            portrait = image.crop((147, 220 + offset, 372, 275 + offset))
            if all(high - low < 10 for low, high in portrait.getextrema()):
                continue
            name = _text(image, (143, 280 + offset, 383, 309 + offset))
            name = _OCR_NAME_VARIANTS.get(name, name)
            found = sword_db.find_by_name(name, fuzzy=False)
            if not found or name not in (found[1]['name'], found[1].get('name_zh')):
                members.append({**_UNKNOWN_MEMBER, 'name': name or _UNKNOWN_MEMBER['name']})
                continue
            sword_id, sword = found
            level = re.search(r'\d+', _text(image, (596, 214 + offset, 666, 241 + offset)))
            mobility = None
            if stats and sword['type'] == '短刀':
                speed = _text(image, (867, 266 + offset, 922, 301 + offset))
                mobility = int(speed) if speed.isascii() and speed.isdecimal() else None
            members.append({'id': sword_id, 'type': sword['type'],
                            'name': sword.get('name_zh') or sword['name'],
                            'level': int(level[0]) if level else None, 'mobility': mobility})
        return members

    def _fight_one(self, cfg, row):
        image = self.device.screenshot(force=True)
        if self.classify(image) != 'practice_opponent':
            raise SallyStop('未确认演练对手，已停止')
        self._click_hit('practice/team-select', '部队选择', image=image)
        self._wait(frozenset({'practice_team'}), NAV_TIMEOUT,
                   frozenset({'practice_opponent', 'loading', 'unknown'}), '等待部队选择')
        number = cfg['team_no']
        self.device.click(Point(_TEAM_X[number - 1], 181))
        time.sleep(self.poll)
        image = self.device.screenshot(force=True)
        if self.classify(image) != 'practice_team' or not self._team_selected(image, number):
            raise SallyStop(f'未确认部队{number}已选中，已停止')
        yield f'[演练] 部队{number}开始演练'
        self._click_hit('practice/start', '演练开始', image=image)
        return self._wait_for_result(row)

    @staticmethod
    def _team_selected(image, number):
        r, g, b = image.getpixel((_TEAM_X[number - 1] - 36, 181))
        return max(r, g, b) - min(r, g, b) < 18 and 95 < r < 235

    def _wait_for_result(self, row):
        deadline = time.monotonic() + 180
        formation_selected = False
        image = None
        while time.monotonic() < deadline:
            image = self.device.screenshot(force=True)
            scene = self.classify(image)
            if scene == 'practice_list':
                result = self._result(image, row)
                if result != 'unknown':
                    return result
            elif scene in ('dialog', 'confirm', 'automarch_dialog'):
                raise SallyStop('演练中出现了确认弹窗，已停止')
            elif scene == 'result':
                # 实机经验值页在中央翻页。回到列表时，该位置也避开右侧的挑战按钮。
                self.device.click(Point(image.width // 2, 470))
            elif not formation_selected and jp_vision.find(image, 'formation/picker-title'):
                # 游戏开着自动选阵时也会闪过标题，阵形按钮未出现就继续等战斗。
                hit = jp_vision.find(image, 'practice/gyakko')
                if hit:
                    self.device.click(Point(int(hit.nx * image.width - 165),
                                            int(hit.ny * image.height)))
                    formation_selected = True
            time.sleep(self.poll)
        if image is not None:
            self._save_debug(image)
        raise SallyStop('未确认演练结算，已停止')


def run_script(config_path=None, params=None):
    params = params or {}
    try:
        team_no = int(params.get('team_no', 2))
        max_wins = int(params.get('max_wins', 3))
    except (TypeError, ValueError) as exc:
        raise FlowAborted('部队和目标胜场必须是数字') from exc
    if team_no not in range(1, 6) or max_wins not in range(1, 6):
        raise FlowAborted('部队和目标胜场应在 1 到 5 之间')
    try:
        with jp_game_device.JpGameDevice(jp_browser.JpBrowser()) as device:
            yield from JpPractice(device).practice_stream(
                dry_run=params.get('dry_run', True), team_no=team_no, max_wins=max_wins)
    except (SallyStop, jp_vision.TemplateNotFound, TimeoutError, jp_browser.BrowserError) as exc:
        raise FlowAborted(str(exc)) from exc

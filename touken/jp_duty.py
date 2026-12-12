# -*- coding: utf-8 -*-
"""日服内番，沿用游戏内已安排的人选。"""
from __future__ import annotations

import re
import time

from . import jp_browser, jp_game_device, jp_ocr, jp_vision
from .device_adapter import Point, Region
from .flow_control import FlowAborted
from .jp_sally import JpNavigator, NAV_TIMEOUT, STORY_TAP_LIMIT, SallyStop, SCREENS
from .telemetry import get_jp_telemetry_store

# 2026-12-12 日服实机 JpGameDevice.screenshot 同源标定。
_SCREENS = (
    ('duty_table', ('duty/table',)),
    ('error_full', ('error/screen-full',)),
)
_ROUTE = {
    'home': ('hit', 'home/catalog', '目録'),
    'formation': ('hit', 'home/catalog', '目録'),
    'directory': ('hit', 'directory/duty', '内番'),
}
_TARGETS = frozenset({'duty_table', 'duty_report', 'duty_end', 'duty_start',
                      'duty_animation', 'story'})


def _text(image, box):
    return ''.join(word for word, _ in jp_ocr.read(image.crop(box), min_score=.7))


def _is_start_prompt(image):
    return '内番を開始しますか' in _text(image, (580, 183, 920, 230))


def _has_no_fertilizer(image):
    return _text(image, (699, 621, 788, 668)) == 'なし'


def skip_result_dialogue(nav, image, screen):
    """Skip only the hand-to-hand duty report, using its heading and skip button."""
    title = _text(image, (100, 95, 265, 375))
    if screen == 'dialog':
        prompt = _text(image, (475, 409, 1015, 486))
        if title not in {'手合せ', '手合世'} or '演出をスキップしますか' not in prompt:
            return False
        yes = nav.device.ocr('はい', Region(790, 590, 220, 85), match_mode='exact')
        if yes is None or not nav.device.click(yes):
            raise SallyStop('未确认内番汇报的跳过按钮')
        nav.log('已确认跳过手合せ内番汇报')
        return True
    if title != '手合せ':
        return False
    x, y = 845, 545
    for label, score, cx, cy in jp_ocr.read_tokens(image.crop((x, y, 1030, 640))):
        if score >= .85 and label in {'スキップ', 'スキッフ'}:
            return nav.device.click(Point(x + round(cx), y + round(cy)))
    return False


class JpDuty(JpNavigator):
    SCREENS = SCREENS[:5] + _SCREENS + SCREENS[5:]

    def classify(self, image):
        screen = super().classify(image)
        if screen == 'confirm' and _is_start_prompt(image):
            return 'duty_start'
        if screen == 'unknown':
            for box in ((480, 78, 1006, 165), (473, 377, 1017, 577)):
                label = _text(image, box)
                if any(title in label for title in ('内番報告', '内番結果')):
                    return 'duty_report'
                if '内番終了' in label:
                    return 'duty_end'
                if '内番開始' in label:
                    return 'duty_animation'
        return screen

    def run(self, restart=True):
        yield '[内番] 打开日服内番'
        image = self.device.screenshot(force=True)
        screen = self.classify(image)
        if screen == 'story':
            raise SallyStop('游戏正在播放对话，请等回到本丸或内番表后再运行')
        if screen == 'error_full':
            yield '[内番] 游戏会话已失效，刷新页面'
            self.device.reload()
            self._boot_to_home()
            screen = 'home'
        if screen not in _TARGETS:
            if screen == 'unknown' and jp_vision.find(image, 'home/catalog'):
                self._click_hit('home/catalog', '目録', image=image)
                self._wait(frozenset({'directory'}), NAV_TIMEOUT,
                           frozenset({'unknown', 'loading'}), '打开目録')
            screen = self._navigate(_ROUTE, _TARGETS, '打开内番')

        if screen == 'duty_start' and not restart:
            self._click_hit('dialog/decline', '返回内番表')
        if screen != 'duty_start' or not restart:
            result = yield from self._settle(after_start=False)
            if result == 'running':
                yield '[内番] 已经在内番中，收工'
                return
            if not restart:
                yield '[内番] 已检查内番结果，收工'
                return
            image = self.device.screenshot(force=True)
            if self.classify(image) != 'duty_table':
                raise SallyStop('未确认今日内番表，已停止')
            if not self._can_start(image):
                raise SallyStop('内番还没排好，请先在游戏里选人')
            self._click_hit('duty/start', '内番開始', image=image)
            self._wait(frozenset({'duty_start'}), NAV_TIMEOUT,
                       frozenset({'duty_table', 'loading', 'unknown'}), '确认开始内番')

        image = self.device.screenshot(force=True)
        if self.classify(image) != 'duty_start':
            raise SallyStop('未确认内番开始弹窗，已停止')
        if not _has_no_fertilizer(image):
            self._click_hit('dialog/decline', '取消内番开始', image=image)
            raise SallyStop('未确认肥料为「なし」，已取消开始，请核对游戏里的肥料设置')
        self._click_hit('dialog/accept', '开始内番', image=image)
        yield '[内番] 已确认沿用当前安排，等待开工'
        yield from self._settle(after_start=True)
        self.record_event('naihanka.started')
        yield '[内番] 内番开始成功'

    @staticmethod
    def _can_start(image):
        if not jp_vision.find(image, 'duty/start', threshold=.92):
            return False
        r, g, b = image.getpixel((1297, 730))
        return b - r >= 55 and b - g >= 35

    @staticmethod
    def _seconds_left(image):
        label = _text(image, (1026, 162, 1295, 208))
        match = re.search(r'(\d{2}):(\d{2}):(\d{2})', label)
        if match is None:
            return None
        hours, minutes, seconds = map(int, match.groups())
        if minutes >= 60 or seconds >= 60:
            return None
        return hours * 3600 + minutes * 60 + seconds

    def _settle(self, after_start):
        deadline = time.monotonic() + 100
        earliest = time.monotonic() + (10 if after_start else 0)
        saw_animation = False
        result_seen = False
        reopened = False
        taps = 0
        image = None
        while time.monotonic() < deadline:
            image = self.device.screenshot(force=True)
            screen = self.classify(image)
            if screen == 'duty_table':
                seconds_left = self._seconds_left(image)
                running = seconds_left is not None and seconds_left > 0
                if after_start:
                    if running and (saw_animation or time.monotonic() >= earliest):
                        return 'running'
                elif seconds_left is not None or self._can_start(image):
                    if result_seen:
                        self.record_event('naihanka.completed')
                        yield '[内番] 已收上轮内番结果'
                    return 'running' if running else 'idle'
            elif screen == 'home' and not reopened:
                # 日服确认开工后播完对话会直接回本丸。回内番表核对倒计时。
                self._navigate(_ROUTE, _TARGETS, '重新确认内番表')
                reopened = True
            elif screen == 'duty_report':
                result_seen = True
                self.device.click(Point(image.width // 2, 470))
            elif screen in ('duty_end', 'duty_animation'):
                saw_animation = True
            elif screen == 'story':
                saw_animation = True
                taps += 1
                if taps > STORY_TAP_LIMIT:
                    break
                self._tap_story(taps)
            elif screen in ('dialog', 'confirm', 'automarch_dialog', 'error_full'):
                self._save_debug(image)
                raise SallyStop('内番遇到未确认的弹窗，已停止')
            time.sleep(self.poll)
        if image is not None:
            self._save_debug(image)
        raise SallyStop('未确认内番结果或开工状态，已停止')

    @staticmethod
    def record_event(event_type):
        get_jp_telemetry_store().record_event(event_type, {'server': 'jp'})


def run_script(config_path=None, params=None):
    try:
        with jp_game_device.JpGameDevice(jp_browser.JpBrowser()) as device:
            yield from JpDuty(device).run(restart=(params or {}).get('restart', True))
    except (SallyStop, jp_vision.TemplateNotFound, TimeoutError, jp_browser.BrowserError) as exc:
        raise FlowAborted(str(exc)) from exc

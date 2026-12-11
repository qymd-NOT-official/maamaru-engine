# -*- coding: utf-8 -*-
"""日服任务奖励的画面适配，领取编排复用共用循环。"""
from __future__ import annotations

import time

from . import jp_browser, jp_game_device, jp_ocr, jp_vision
from .device_adapter import Point
from .flow_control import FlowAborted
from .flows.task_rewards_loop import TaskRewardsLoopMixin
from .jp_sally import JpNavigator, NAV_TIMEOUT, SallyStop, SCREENS
from .telemetry import get_jp_telemetry_store

# 2026-12-11 日服浏览器同源运行帧。主要任务没有入口，活动页按标签文案复核。
_TABS = {'日常': ('日課', 301), '月常': ('月課', 448), '活动': ('催物', 745)}
_MISSION_SCREENS = (
    ('mission_receipt', ('mission/receipt',)),
    ('mission_list', ('mission/list',)),
)
_CATALOG_ROUTE = {
    'directory': ('hit', 'directory/mission', '任務'),
    **{screen: ('hit', 'home/catalog', '目録')
       for screen in ('home', 'formation', 'shiki_menu', 'era', 'map', 'team')},
}
_CLAIM_BOX = (1236, 685, 1402, 823)
_RECEIPT_CLOSE_BOX = (1148, 99, 1215, 164)
_LIST_CLOSE_BOX = (1378, 77, 1443, 137)


def _read_text(image, box):
    return ''.join(text for text, _ in jp_ocr.read(image.crop(box), min_score=.7))


def _find_button(image, template, box):
    x1, y1, x2, y2 = box
    roi = (x1 / image.width, y1 / image.height,
           (x2 - x1) / image.width, (y2 - y1) / image.height)
    if hit := jp_vision.find(image, template, roi=roi, threshold=.92):
        return Point(round(hit.nx * image.width), round(hit.ny * image.height))
    return None


class JpTaskRewards(JpNavigator, TaskRewardsLoopMixin):
    SCREENS = SCREENS[:5] + _MISSION_SCREENS + SCREENS[5:]

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self._selected_tab = None
        self._receipt_seen = False
        self.unconfirmed = False

    def _task_reward_config(self):
        return {'tabs': _TABS, 'popup_close': True}

    def _task_reward_goto(self):
        yield '[TASK] 打开日服任務'
        image = self.device.screenshot(force=True)
        screen = self.classify(image)
        if screen == 'mission_receipt':
            self._close_receipt(image)
        else:
            # 远征/演练等画面也可能有目録入口，先确认有按钮再点。
            if screen == 'unknown' and jp_vision.find(image, 'home/catalog'):
                self._click_hit('home/catalog', '目録', image=image)
                self._wait(frozenset({'directory'}), NAV_TIMEOUT,
                           frozenset({'unknown', 'loading'}), '打开目録')
        self._navigate(_CATALOG_ROUTE, frozenset({'mission_list'}), '打开任務')
        return True

    def _task_reward_claimable(self):
        return None

    def _task_reward_tab_present(self, tab_name, tab):
        image = self.device.screenshot(force=True)
        if self.classify(image) != 'mission_list':
            raise SallyStop('未确认任務列表，已停止')
        if self._tab_label(image, tab) == tab[0]:
            return True
        if tab_name == '活动':
            return False
        raise SallyStop(f'未认出{tab_name}任务标签，已停止')

    @staticmethod
    def _tab_label(image, tab):
        _, y = tab
        return _read_text(image, (86, y - 34, 123, y + 34))

    @staticmethod
    def _tab_selected(image, tab):
        _, y = tab
        r, g, b = image.getpixel((83, y - 24))
        return min(r, g, b) >= 105 and max(r, g, b) - min(r, g, b) <= 12

    def _task_reward_click_tab(self, tab):
        image = self.device.screenshot(force=True)
        if self.classify(image) != 'mission_list' or self._tab_label(image, tab) != tab[0]:
            raise SallyStop('任務标签发生变化，已停止')
        if not self._tab_selected(image, tab):
            self.device.click(Point(102, tab[1]))
            time.sleep(self.poll)
        self._selected_tab = tab

    def _task_reward_claim_button_state(self, task_config):
        return self._claim_state(self.device.screenshot(force=True))

    def _claim_state(self, image):
        if self.classify(image) != 'mission_list' or self._selected_tab is None:
            return None, None
        if (self._tab_label(image, self._selected_tab) != self._selected_tab[0]
                or not self._tab_selected(image, self._selected_tab)):
            return None, None
        point = _find_button(image, 'mission/claim', _CLAIM_BOX)
        if point is None:
            return None, None
        r, g, b = image.getpixel((point.x - 56, point.y - 46))
        if r >= 160 and r - g >= 45 and g - b >= 45:
            return 'active', point
        if min(r, g, b) >= 130 and max(r, g, b) - min(r, g, b) <= 12:
            return 'inactive', None
        return None, None

    def _task_reward_click_claim(self, task_config, point):
        state, current_point = self._task_reward_claim_button_state(task_config)
        if state != 'active' or current_point != point:
            raise SallyStop('一括受取按钮状态发生变化，已停止')
        self._receipt_seen = False
        self.device.click(point)
        time.sleep(self.poll)

    def _task_reward_confirm(self, boundary):
        return None

    def _read_popup_guarded(self, tab_name):
        if self._receipt_seen:
            return True, []
        image = self.device.screenshot(force=True)
        if self._is_receipt(image):
            return True, []
        return None, []

    def _is_receipt(self, image):
        # 游戏按奖励格数调整说明行的高度：日课多行格、活动单格位置不同。
        return (self.classify(image) == 'mission_receipt'
                and '受け取りました' in _read_text(image, (570, 201, 920, 306)))

    def _close_receipt(self, image):
        if not self._is_receipt(image):
            raise SallyStop('未确认是领取成功的报酬窗口，已停止')
        point = _find_button(image, 'mission/close', _RECEIPT_CLOSE_BOX)
        if point is None:
            raise SallyStop('未认出报酬窗口的关闭按钮，已停止')
        self._receipt_seen = True
        self.device.click(point)
        self._wait(frozenset({'mission_list'}), NAV_TIMEOUT,
                   frozenset({'loading', 'mission_receipt'}), '关闭任務報酬')

    def _close_reward_popup(self, close_config):
        image = self.device.screenshot(force=True)
        if self.classify(image) != 'mission_receipt':
            return False, []
        self._close_receipt(image)
        return True, []

    def _task_reward_dismiss_stale(self):
        return False

    def _task_reward_wait_confirmation(self, task_config, popup_seen):
        if self._receipt_seen and not popup_seen:
            return False, True
        deadline = time.monotonic() + 8
        while time.monotonic() < deadline:
            image = self.device.screenshot(force=True)
            if self._is_receipt(image):
                return False, True
            if self._claim_state(image)[0] == 'inactive':
                return True, False
            time.sleep(self.poll)
        return False, False

    def _task_reward_record_claimed(self, tab_name, outcome, popup, boundary):
        self.record_event('task_rewards.claimed', tab=tab_name,
                          evidence='reward_popup' if popup else 'claim_button_inactive')

    def _task_reward_close_list(self, task_config):
        image = self.device.screenshot(force=True)
        if self.classify(image) != 'mission_list':
            raise SallyStop('任务领取后没有回到任務列表，已停止')
        point = _find_button(image, 'mission/close', _LIST_CLOSE_BOX)
        if point is None:
            raise SallyStop('未认出任務列表的关闭按钮，已停止')
        self.device.click(point)
        self._wait(frozenset({'directory', 'home', 'formation', 'unknown', 'era', 'map', 'team'}),
                   NAV_TIMEOUT, frozenset({'mission_list', 'loading'}), '关闭任務列表')
        return ['[TASK] 已关闭任务列表']

    def record_event(self, event_type, **payload):
        if event_type == 'task_rewards.unconfirmed':
            self.unconfirmed = True
        return get_jp_telemetry_store().record_event(event_type, {'server': 'jp', **payload})


def run_script(config_path=None, params=None):
    try:
        with jp_game_device.JpGameDevice(jp_browser.JpBrowser()) as device:
            rewards = JpTaskRewards(device)
            yield from rewards.claim_task_rewards_stream()
            if rewards.unconfirmed:
                raise SallyStop('有任务的领取结果未确认，请查看运行记录')
    except (SallyStop, jp_vision.TemplateNotFound, TimeoutError, jp_browser.BrowserError) as exc:
        raise FlowAborted(str(exc)) from exc

# -*- coding: utf-8 -*-
"""日服收件箱体检：只打开列表、设置查看筛选和滚动。"""
from __future__ import annotations

import re
import time
from datetime import datetime, timedelta, timezone
from itertools import groupby

from . import jp_browser, jp_game_device, jp_ocr, jp_vision
from .device_adapter import Point
from .flow_control import FlowAborted
from .jp_sally import JpNavigator, NAV_TIMEOUT, SallyStop, SCREENS
from .telemetry import get_jp_telemetry_store

# 2026-12-12 日服实机 JpGameDevice.screenshot 同源标定。
_TOP, _BOTTOM = 241, 814
_ROW_HEIGHT, _FIRST_DEADLINE = 137.2, 344
_DEADLINE = re.compile(r'(\d{4})年(\d{1,2})月(\d{1,2})日(?:[（(].{1,3}[）)])?(\d{1,2})[:：](\d{2})')
_JST = timezone(timedelta(hours=9))
_CN = timezone(timedelta(hours=8))
_INBOX_SCREENS = (
    ('inbox_filter', ('inbox/filter-title', 'inbox/apply')),
    ('inbox_list', ('inbox/list', 'inbox/filter')),
    ('error_full', ('error/screen-full',)),
)
_CATALOG_ROUTE = {
    screen: ('hit', 'home/catalog', '目録')
    for screen in ('home', 'formation', 'shiki_menu', 'era', 'map', 'team')
}


def _read(image, box, *, enlarge=False):
    crop = image.crop(box)
    if enlarge:
        crop = crop.resize((crop.width * 2, crop.height * 2))
    return ''.join(word for word, _ in jp_ocr.read(crop, min_score=.7))


def _deadline(text):
    match = _DEADLINE.search(text)
    if not match:
        return None
    try:
        return int(datetime(*map(int, match.groups()), tzinfo=_JST).timestamp())
    except ValueError:
        return None


def _green(pixel):
    r, g, b = pixel
    return g > 95 and g - r > 20 and g - b > 45


def _spans(image, x, predicate):
    for match, ys in groupby(range(_TOP, _BOTTOM), lambda y: predicate(image.getpixel((x, y)))):
        rows = list(ys)
        if match and len(rows) >= 12:
            yield rows[0], rows[-1]


def _thumb(image):
    return next(_spans(image, 1209, lambda pixel: min(pixel) > 205), None)


def _require_no_selection(image):
    if _read(image, (1255, 343, 1380, 381)).replace(' ', '') != '0/100':
        raise SallyStop('未确认受取箱选择数量为零，请取消选中的邮件后再检查')


def _rows(image, total, thumb):
    # 用滚动条位置和实际行距恢复行号，保留物品与时间完全相同的多封邮件。
    travel = 568 - (thumb[1] - thumb[0]) if thumb else 0
    offset = ((thumb[0] - 243) * max(0, total * _ROW_HEIGHT - (_BOTTOM - _TOP)) / travel
              if travel > 0 else 0)
    stamps = _spans(image, 331, lambda pixel: pixel[0] > 175 and pixel[0] - pixel[1] > 65)
    for top, bottom in stamps:
        y = (top + bottom) // 2
        if y - 103 < _TOP or y + 18 >= _BOTTOM:
            continue
        position = (y + offset - _FIRST_DEADLINE) / _ROW_HEIGHT
        index = round(position)
        if abs(position - index) > .27 or not 0 <= index < total:
            continue
        expires_at = _deadline(_read(image, (450, y - 18, 900, y + 18)))
        label = _read(image, (322, y - 102, 1050, y - 65)).strip()
        if expires_at and label:
            yield index, {'label': label, 'expires_at': expires_at}


class JpInbox(JpNavigator):
    SCREENS = SCREENS[:5] + _INBOX_SCREENS + SCREENS[5:]

    def _close_overlay(self, image, box):
        x1, y1, x2, y2 = box
        roi = (x1 / image.width, y1 / image.height,
               (x2 - x1) / image.width, (y2 - y1) / image.height)
        hit = jp_vision.find(image, 'mission/close', roi=roi, threshold=.92)
        if not hit:
            raise SallyStop('没认出收件箱关闭按钮，已停止')
        self.device.click(Point(round(hit.nx * image.width), round(hit.ny * image.height)))

    def _open_inbox(self):
        image = self.device.screenshot(force=True)
        screen = self.classify(image)
        if screen == 'error_full':
            self.device.reload()
            self._boot_to_home()
        elif screen == 'inbox_filter':
            self._close_overlay(image, (1265, 94, 1335, 160))
            self._wait(frozenset({'inbox_list'}), NAV_TIMEOUT,
                       frozenset({'inbox_filter', 'loading', 'unknown'}), '关闭筛选')
            image = self.device.screenshot(force=True)
            screen = self.classify(image)
        if screen == 'inbox_list':
            _require_no_selection(image)
            self._close_overlay(image, (1378, 77, 1443, 137))
            time.sleep(self.poll)
        elif screen == 'unknown' and jp_vision.find(image, 'home/catalog'):
            self._click_hit('home/catalog', '目録', image=image)
            time.sleep(self.poll)
        self._navigate(_CATALOG_ROUTE, frozenset({'directory'}), '打开目録')
        image = self.device.screenshot(force=True)
        if self.classify(image) != 'directory' or not jp_vision.find(image, 'directory/inbox'):
            raise SallyStop('未确认目录的受取箱入口')
        count = 0
        if _green(image.getpixel((1111, 455))):
            label = _read(image, (1092, 452, 1135, 493), enlarge=True)
            if not label.isascii() or not label.isdecimal() or int(label) < 1:
                raise SallyStop('未能确认目录里的待领数量')
            count = int(label)
        self._click_hit('directory/inbox', '受取箱', image=image)
        self._wait(frozenset({'inbox_list'}), NAV_TIMEOUT,
                   frozenset({'directory', 'loading', 'unknown'}), '打开受取箱')
        return count

    def _show_all(self):
        self._click_hit('inbox/filter', '絞込／並び')
        self._wait(frozenset({'inbox_filter'}), NAV_TIMEOUT,
                   frozenset({'inbox_list', 'loading', 'unknown'}), '打开筛选')
        for y in (490, 653):
            image = self.device.screenshot(force=True)
            if self.classify(image) != 'inbox_filter' or _read(image, (874, y - 22, 961, y + 22)) != '全て':
                raise SallyStop('未确认受取箱的「全て」筛选，已停止')
            if not _green(image.getpixel((849, y))):
                self.device.click(Point(916, y))
                time.sleep(self.poll)
                image = self.device.screenshot(force=True)
                if self.classify(image) != 'inbox_filter' or not _green(image.getpixel((849, y))):
                    raise SallyStop('没能切换到全部物品，已停止')
        self._click_hit('inbox/apply', '确定筛选', image=image)
        self._wait(frozenset({'inbox_list'}), NAV_TIMEOUT,
                   frozenset({'inbox_filter', 'loading', 'unknown'}), '显示完整收件箱')

    def _scan(self, count):
        rows = {}
        previous_thumb = None
        unchanged = 0
        for _ in range(max(3, count * 2 + 1)):
            image = self.device.screenshot(force=True)
            if self.classify(image) != 'inbox_list':
                raise SallyStop('收件箱列表已离开，检查停止')
            _require_no_selection(image)
            thumb = _thumb(image)
            visible = dict(_rows(image, count, thumb))
            for index, mail in visible.items():
                if index in rows and rows[index]['expires_at'] != mail['expires_at']:
                    raise SallyStop('滚动前后同一行的到期时间不一致，检查停止')
            rows.update(visible)
            if len(rows) == count:
                if count != 0 or not any(_spans(image, 331, lambda p: p[0] > 175 and p[0] - p[1] > 65)):
                    return rows, image
                break
            unchanged = unchanged + 1 if thumb == previous_thumb else 0
            if thumb is None or unchanged >= 3 or thumb[1] >= _BOTTOM - 6:
                break
            previous_thumb = thumb
            for _ in range(3):
                self.device.scroll(Point(735, 680), 120)
                time.sleep(.35)
            time.sleep(self.poll)
        self._save_debug(image)
        raise SallyStop(f'目录有 {count} 封，确认到期日的有 {len(rows)} 封，暂不能判断最早到期项')

    def run(self):
        yield '[收件箱体检] 打开日服受取箱'
        count = self._open_inbox()
        self._show_all()
        rows, image = self._scan(count)
        nearest = min(rows.values(), key=lambda row: row['expires_at'], default=None)
        self._close_overlay(image, (1378, 77, 1443, 137))
        summary = {'server': 'jp', 'pending_count': count, 'nearest': nearest}
        get_jp_telemetry_store().record_event('inbox.scan_completed', summary)
        yield f'[收件箱体检] 待领 {count} 封'
        if nearest:
            expires = datetime.fromtimestamp(nearest['expires_at'], _CN)
            yield f"[收件箱体检] 最早到期：{nearest['label']}，{expires:%m月%d日 %H:%M}（北京时间）"


def run_script(config_path=None, params=None):
    try:
        with jp_game_device.JpGameDevice(jp_browser.JpBrowser()) as device:
            yield from JpInbox(device).run()
    except (SallyStop, jp_vision.TemplateNotFound, TimeoutError, jp_browser.BrowserError) as exc:
        raise FlowAborted(str(exc)) from exc

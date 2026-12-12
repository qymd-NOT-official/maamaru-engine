# -*- coding: utf-8 -*-
"""日服受取箱的只读检查与杂物领取。"""
from __future__ import annotations

import re
import time
import unicodedata
from collections import Counter
from datetime import datetime, timedelta, timezone
from itertools import groupby

from . import jp_browser, jp_game_device, jp_ocr, jp_vision, sword_db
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
    ('inbox_receipt', ('inbox/receipt',)),
    ('inbox_list', ('inbox/list', 'inbox/filter')),
    ('error_full', ('error/screen-full',)),
    ('error_full', ('error/session-expired',)),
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
    if _selection_count(image) != 0:
        raise SallyStop('未确认受取箱选择数量为零，请取消选中的邮件后再检查')


def _selection_count(image):
    text = _read(image, (1255, 343, 1380, 381)).replace(' ', '')
    match = re.fullmatch(r'([0-9]{1,3})/100', text)
    return int(match[1]) if match else None


def _match_box(image, template, box, threshold=.92):
    x1, y1, x2, y2 = box
    return jp_vision.find(image, template, roi=(x1 / image.width, y1 / image.height,
                          (x2 - x1) / image.width, (y2 - y1) / image.height), threshold=threshold)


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
        hit = _match_box(image, 'mission/close', box)
        if not hit:
            raise SallyStop('没认出收件箱关闭按钮，已停止')
        self.device.click(Point(round(hit.nx * image.width), round(hit.ny * image.height)))

    def _close_list(self, image):
        self._close_overlay(image, (1378, 77, 1443, 137))
        self._wait(frozenset({'directory', 'home'}), NAV_TIMEOUT,
                   frozenset({'inbox_list', 'loading', 'unknown'}), '关闭受取箱')

    def _open_inbox(self):
        image = self.device.screenshot(force=True)
        screen = self.classify(image)
        if screen == 'error_full':
            self.device.reload()
            self._boot_to_home()
        elif screen in ('inbox_filter', 'inbox_receipt'):
            self._close_overlay(image, (1265, 94, 1335, 160))
            self._wait(frozenset({'inbox_list'}), NAV_TIMEOUT,
                       frozenset({screen, 'loading', 'unknown'}), '关闭受取箱弹窗')
            image = self.device.screenshot(force=True)
            screen = self.classify(image)
        if screen == 'inbox_list':
            _require_no_selection(image)
            self._close_list(image)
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
        self._close_list(image)
        summary = {'server': 'jp', 'pending_count': count, 'nearest': nearest}
        get_jp_telemetry_store().record_event('inbox.scan_completed', summary)
        yield f'[收件箱体检] 待领 {count} 封'
        if nearest:
            expires = datetime.fromtimestamp(nearest['expires_at'], _CN)
            yield f"[收件箱体检] 最早到期：{nearest['label']}，{expires:%m月%d日 %H:%M}（北京时间）"


_SUPPLIES = {(348, 572): '資源', (729, 572): '小判', (916, 572): '便利道具'}
_FILTER_POINTS = {
    *((x, y) for x in (348, 539, 729, 916) for y in (328, 410, 572)),
    (916, 490), (348, 654), (539, 654), (916, 654),
}


def _active_filters(image):
    return {point for point in _FILTER_POINTS if _green(image.getpixel((point[0]-69, point[1]-14)))}


def _clean_label(label):
    return ''.join(unicodedata.normalize('NFKC', label).split())


class JpInboxSupplies(JpInbox):
    @staticmethod
    def _empty_supplies(image):
        # 实机无匹配项时是一整块灰色空列表，右侧「受取」按钮也呈禁用态。
        background = image.crop((165, 243, 1065, 812)).getcolors(maxcolors=1)
        return (background is not None and background[0][1] == (221, 220, 214)
                and _read(image, (1264, 577, 1381, 628)) == '受取'
                and not _green(image.getpixel((1260, 583))))

    def _filter_supplies(self):
        self._click_hit('inbox/filter', '絞込／並び')
        self._wait(frozenset({'inbox_filter'}), NAV_TIMEOUT,
                   frozenset({'inbox_list', 'loading', 'unknown'}), '打开筛选')
        image = self.device.screenshot(force=True)
        if _read(image, (850, 225, 996, 267)) != '全選択解除':
            raise SallyStop('未确认筛选重置按钮')
        self.device.click(Point(919, 247))
        time.sleep(self.poll)
        for (x, y), label in _SUPPLIES.items():
            image = self.device.screenshot(force=True)
            if self.classify(image) != 'inbox_filter' or _read(image, (x-75, y-22, x+75, y+21)) != label:
                raise SallyStop(f'未认出受取箱的{label}筛选')
            if (x, y) not in _active_filters(image):
                self.device.click(Point(x, y))
                time.sleep(self.poll)
        image = self.device.screenshot(force=True)
        if self.classify(image) == 'inbox_filter' and (916, 490) in _active_filters(image):
            if _read(image, (874, 468, 961, 512)) != '全て':
                raise SallyStop('未认出刀剑的「全て」筛选')
            self.device.click(Point(916, 490))
            time.sleep(self.poll)
            image = self.device.screenshot(force=True)
        if self.classify(image) != 'inbox_filter' or _active_filters(image) != set(_SUPPLIES):
            raise SallyStop('未确认只筛选了资源、小判和便利道具，停止领取')
        self._click_hit('inbox/apply', '确定杂物筛选', image=image)
        self._wait(frozenset({'inbox_list'}), NAV_TIMEOUT,
                   frozenset({'inbox_filter', 'loading', 'unknown'}), '显示杂物邮件')

    @staticmethod
    def _visible_items(image):
        items = []
        names = {entry[key] for entry in sword_db.all_swords().values()
                 for key in ('name', 'name_zh') if entry.get(key)}
        for y in (344, 481, 618):
            if not (image.getpixel((331, y))[0] - image.getpixel((331, y))[1] > 65):
                break
            label = _clean_label(_read(image, (322, y-102, 1050, y-65)))
            if not label:
                raise SallyStop('未读清收件箱物品名，停止领取')
            name = label.partition('×')[0]
            if name in names or _match_box(image, 'inbox/sword-icon', (192, y-99, 303, y+18), threshold=.92):
                raise SallyStop('杂物列表出现了刀剑，停止领取')
            if _read(image, (1097, y-56, 1159, y+9)) != '選択':
                raise SallyStop(f'未确认可选中「{label}」，停止领取')
            items.append((label, y))
        return items

    def _checked_list(self, count):
        deadline = time.monotonic() + NAV_TIMEOUT
        while time.monotonic() < deadline:
            image = self.device.screenshot(force=True)
            if self.classify(image) != 'inbox_list':
                raise SallyStop('受取箱列表已离开，停止领取')
            if _selection_count(image) == count:
                return image
            time.sleep(self.poll)
        raise SallyStop(f'未确认选中 {count} 封邮件，停止领取')

    def _receive(self, items):
        for count, (label, y) in enumerate(items, 1):
            image = self._checked_list(count-1)
            if (_clean_label(_read(image, (322, y-102, 1050, y-65))) != label
                    or _read(image, (1097, y-56, 1159, y+9)) != '選択'):
                raise SallyStop('选择中的邮件顺序发生变化，停止领取')
            self.device.click(Point(1128, y-22))
        image = self._checked_list(len(items))
        if (_read(image, (1264, 577, 1381, 628)) != '受取'
                or not _green(image.getpixel((1260, 583)))):
            raise SallyStop('未确认选中邮件的受取按钮，停止领取')
        self.device.click(Point(1318, 603))
        self._wait(frozenset({'inbox_receipt'}), NAV_TIMEOUT,
                   frozenset({'inbox_list', 'loading', 'unknown'}), '等待杂物受取确认')
        receipt = self.device.screenshot(force=True)
        received = []
        for row in range(len(items)):
            offset = round(row * _ROW_HEIGHT)
            if not _match_box(receipt, 'inbox/received', (1104, 202+offset, 1233, 328+offset)):
                break
            received.append(_clean_label(_read(receipt, (385, 201+offset, 1070, 237+offset))))
        if Counter(received) != Counter(label for label, _ in items):
            self._save_debug(receipt)
            raise SallyStop('回执未确认所选杂物都已入手，停止领取')
        self._close_overlay(receipt, (1265, 94, 1335, 160))
        self._wait(frozenset({'inbox_list'}), NAV_TIMEOUT,
                   frozenset({'inbox_receipt', 'loading', 'unknown'}), '关闭受取确认')
        return received

    def run(self):
        yield '[收杂物] 打开日服受取箱'
        total = self._open_inbox()
        self._filter_supplies()
        claimed = 0
        while claimed <= total:
            image = self._checked_list(0)
            items = self._visible_items(image)
            if not items:
                if not self._empty_supplies(image):
                    self._save_debug(image)
                    raise SallyStop('没确认杂物列表已清空，停止领取')
                self._show_all()
                image = self._checked_list(0)
                self._close_list(image)
                yield f'[收杂物] 已确认收取 {claimed} 封杂物'
                return
            if claimed + len(items) > total:
                raise SallyStop('待领数量已发生变化，停止领取')
            received = self._receive(items)
            claimed += len(received)
            get_jp_telemetry_store().record_event('inbox.supplies_claimed', {
                'server': 'jp', 'count': len(received), 'items': received,
            })
            yield '[收杂物] 已确认入手 ' + '、'.join(received)


def run_supplies_script(config_path=None, params=None):
    try:
        with jp_game_device.JpGameDevice(jp_browser.JpBrowser()) as device:
            yield from JpInboxSupplies(device).run()
    except (SallyStop, jp_vision.TemplateNotFound, TimeoutError, jp_browser.BrowserError) as exc:
        raise FlowAborted(str(exc)) from exc


def run_script(config_path=None, params=None):
    try:
        with jp_game_device.JpGameDevice(jp_browser.JpBrowser()) as device:
            yield from JpInbox(device).run()
    except (SallyStop, jp_vision.TemplateNotFound, TimeoutError, jp_browser.BrowserError) as exc:
        raise FlowAborted(str(exc)) from exc

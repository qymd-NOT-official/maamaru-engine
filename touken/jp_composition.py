"""日服强化。每次只选一振，重新进结成核对后才允许下一轮。"""
from dataclasses import dataclass
from datetime import datetime, timedelta
import re
import sqlite3
import time
import unicodedata

from . import jp_browser, jp_dismantle as guard, jp_formation_preset, jp_game_device
from . import jp_inbox, jp_ocr, jp_party, jp_vision, sword_db
from .device_adapter import Point
from .flow_control import FlowAborted
from .jp_sally import SallyStop
from .jp_sortie import JpSortie
from .telemetry import get_jp_telemetry_store

TITLES = {'compose': '錬結', 'union': '習合'}
LABELS = {'compose': '合成', 'union': '习合', 'sugar': '炼糖'}
HEADER = (218, 150, 630, 209)
COUNT = (1280, 345, 1430, 395)


@dataclass(frozen=True)
class Member:
    name: str
    zh: str
    serial: str
    level: int
    ranbu: int
    hp: str
    locked: bool


@dataclass(frozen=True)
class Plan:
    base: Member
    material: Member
    # 同名同面板时只有全部符合素材规则才放行，完成后核对实际减少的一振。
    pool: frozenset[str]


def plans(data, kind, config_path):
    groups = guard.checked_groups(data)
    assigned = set(jp_formation_preset._teams(data).values())
    allowed = guard.whitelist(config_path) if kind == 'compose' else None
    bases, materials = [], {}
    for name, group in groups.items():
        if len({entry[2] for entry in group}) != 1:
            continue
        members = []
        for serial, row, catalog, info, form in group:
            if any(type(row.get(k)) is not int or row[k] < 1
                   for k in ('level', 'ranbu_level', 'hp', 'hp_max')):
                break
            members.append(Member(name, info.get('name_zh') or name, serial,
                                  row['level'], row['ranbu_level'],
                                  f"{row['hp']}/{row['hp_max']}", bool(row['protect'])))
        if len(members) != len(group):
            continue
        locked = [m for m in members if m.locked]
        # 优先保留锁定本体；无锁时须有唯一可区分、已培养且未达七级的本体。
        targets = locked or [m for m in members if m.level > 1 or m.ranbu > 1]
        if len(targets) != 1:
            continue
        target = targets[0]
        if kind == 'union' and not target.locked and target.ranbu >= 7:
            continue
        if kind == 'compose' and not locked:
            continue
        bases.append(target)
        if allowed is not None and catalog not in allowed:
            continue
        others = [m for m in members if m != target and not m.locked]
        if not others or len({m.hp for m in others}) != 1:
            continue
        if any(serial in assigned or form != 'normal' or not guard.safe_material(row)
               for serial, row, _, _, form in group if serial != target.serial):
            continue
        materials[name] = (others[0], frozenset(m.serial for m in others))
    return [Plan(base, material, pool) for base in bases for material, pool in materials.values()
            if (base.name == material.name) == (kind == 'union')]


def verify(before, after, plan, kind):
    guard.checked_groups(after)
    old, fresh = map(jp_party._sword_map, (before, after))
    lost = set(old) - set(fresh)
    if len(lost) != 1 or not lost <= plan.pool:
        raise SallyStop('强化后减少的刀剑与预期不符，停止且不补点')
    guard.verify(before, after, next(iter(lost)))
    sid = plan.base.serial
    a, b = old[sid], fresh[sid]
    if a.get('protect') != b.get('protect') or a.get('level') != b.get('level'):
        raise SallyStop('强化本体状态变化，请核对刀帐')
    keys = ('ranbu_level', 'ranbu_exp') if kind == 'union' else ('atk', 'def', 'mobile', 'back')
    if any(type(row.get(k)) is not int for row in (a, b) for k in keys):
        raise SallyStop('未读齐强化前后的属性')
    if kind == 'union':
        improved = tuple(b[k] for k in keys) > tuple(a[k] for k in keys)
    else:
        improved = all(b[k] >= a[k] for k in keys) and any(b[k] > a[k] for k in keys)
    if not improved:
        raise SallyStop('未确认本体属性或乱舞经验增长，停止且不补点')


def done_today():
    start = datetime.now().replace(hour=0, minute=0, second=0, microsecond=0)
    store = get_jp_telemetry_store()

    def seen(status):
        return store.recent_events(event_type='compose.' + status, limit=1,
                                   from_ts=start.timestamp(), to_ts=(start + timedelta(days=1)).timestamp())

    if seen('completed') or seen('verified'):
        return True
    if seen('pending') or seen('unconfirmed'):
        raise SallyStop('今天的合成结果未确认，停止自动合成')
    return False


def matches(image, box, expected, threshold=.94, enlarge=False):
    crop = image.crop(box)
    if enlarge:
        crop = crop.resize((crop.width * 3, crop.height * 3))
    return any(unicodedata.normalize('NFKC', ''.join(t.split())) == expected and c >= threshold
               for t, c in jp_ocr.read(crop))


def screen(nav):
    image = nav.device.screenshot(force=True)
    if image.size != (1508, 1003):
        raise SallyStop('日服强化画面尺寸变化，已停止')
    return image


def header(kind, material):
    return TITLES[kind] + ('相手' if material else '') + '可能な刀剣男士のみ表示'


def wait(nav, box, text, seconds=22):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        time.sleep(.6)
        im = screen(nav)
        if matches(im, box, text):
            return im
    raise SallyStop(f'未确认「{text}」，已停止')


def directory(nav):
    nav._go_home()
    nav._click_hit('home/catalog', '目録')
    nav._wait(frozenset({'directory'}), 12, frozenset({'home', 'unknown', 'loading'}), '打开目录')


def leave(nav):
    for _ in range(16):
        time.sleep(.5)
        im = screen(nav)
        if jp_vision.find(im, 'home/catalog'):
            break
    else:
        raise SallyStop('未确认目录按钮')
    nav._click_hit('home/catalog', '目録', image=im)
    nav._wait(frozenset({'directory'}), 12, frozenset({'unknown', 'loading'}), '打开目录')
    nav._go_home()


def enter(nav, kind):
    directory(nav)
    wait(nav, (520, 364, 685, 430), '強化')
    nav.device.click(Point(578, 398))
    wait(nav, HEADER, header('compose', False))
    if kind == 'union':
        wait(nav, (50, 379, 104, 525), '習合')
        nav.device.click(Point(74, 450))
        wait(nav, HEADER, header(kind, False))


# 日服 JpGameDevice 1508×1003，2026-12-13。用刀名中心定位同行的等级和生存。
def row_matches(im, kind, member, y, material, selected=False):
    union = kind == 'union'
    if not material:
        x, left, right, hp = 1340, 240, 475, 689
        level_boxes = [(679, y-82, 760, y-56), (679, y-56, 760, y-34)]
        hp_right = 761
        gold = sum(r > 170 and 120 < g < 215 and b < 90
                   for r, g, b in im.crop((145, y-75, 185, y-51)).getdata())
        if (member.locked and gold < 750) or (not member.locked and gold > 20):
            return False
    else:
        x, left, right = 1178, (800 if union else 520), (1040 if union else 770)
        hp, hp_right = (1114, 1182) if union else (826, 903)
        l, r = (1104, 1179) if union else (820, 906)
        level_boxes = [(l, y-82, r, y-56), (l, y-56, r, y-34)]
    if not matches(im, (left, y-19, right, y+19), member.name, .96):
        return False
    if not matches(im, (hp, y-35, hp_right, y-10), member.hp):
        return False
    for box, value in zip(level_boxes, (member.level, member.ranbu)):
        if not matches(im, box, f'Lv.{value}', .87, not material):
            return False
    if selected:
        return sum(g > 210 and r < 175 and b < 120 for r, g, b in
                   im.crop((1190, y-33, 1250, y+17)).getdata()) > 300
    return matches(im, (x, y-78, x+69, y+15), '選択')


def base_matches(im, kind, base):
    if kind == 'union':
        name, level, ranbu = (293, 333, 580, 375), (477, 373, 568, 406), (477, 405, 568, 433)
    else:
        name, level, ranbu = (180, 332, 440, 374), (357, 366, 444, 393), (357, 392, 444, 417)
    return (matches(im, name, base.name, .96)
            and matches(im, level, f'Lv.{base.level}', .89, True)
            and matches(im, ranbu, f'Lv.{base.ranbu}', .89, True))


def check_list(im, kind, base=None, count=0):
    if not matches(im, HEADER, header(kind, base is not None)):
        raise SallyStop('强化列表发生变化')
    if base and not (matches(im, COUNT, f'{count}/30', .85) and base_matches(im, kind, base)):
        raise SallyStop('本体或勾选数量不符，已停止')


def locate(im, kind, candidates, base=None):
    check_list(im, kind, base)
    left = (800 if kind == 'union' else 520) if base else 240
    by_name = {m.name: m for m in candidates}
    for name, score, _, cy in jp_ocr.read_tokens(im.crop((left, 210, left+235, 818))):
        member = by_name.get(name)
        y = round(cy + 210)
        if not member or score < .96 or not 291 <= y <= 806:
            continue
        for dy in (0, -1, 1, -2, 2):
            if row_matches(im, kind, member, y+dy, base is not None):
                return member, y+dy
    return None


def scan(nav, kind, candidates, base=None):
    time.sleep(.8)  # 列表标题会先于行内容出现
    previous = None
    for _ in range(40):
        im = screen(nav)
        hit = locate(im, kind, candidates, base)
        if hit:
            member, y = hit
            current = screen(nav)
            check_list(current, kind, base)
            if not row_matches(current, kind, member, y, base is not None):
                raise SallyStop('强化候选行变化，已停止')
            return hit
        fingerprint = im.crop((820, 220, 1140, 815)).tobytes()
        if previous == fingerprint or (base and kind == 'union'):
            break
        previous = fingerprint
        for _ in range(6):
            nav.device.scroll(Point(951, 645), 1200)
            time.sleep(.12)
        time.sleep(.8)
    return None


def prompt(kind):
    title = TITLES[kind]
    return f'選択している刀剣を{title}相手として{title}してもよろしいですか?'


QUESTION = (250, 203, 1220, 281)


def confirm_matches(im, kind, plan):
    return (matches(im, QUESTION, prompt(kind))
            and matches(im, (1229, 222, 1387, 271), '1/30', .82)
            and matches(im, (150, 386, 396, 418), plan.material.name, .97)
            and all(matches(im, (450, y, 531, y+24), 'Lv.1', .89) for y in (322, 345))
            and matches(im, (790, 729, 1012, 798), 'はい', .97))


def selected_matches(im, kind, plan, y):
    check_list(im, kind, plan.base, 1)
    r, g, b = im.getpixel((1300, 720))
    return (b > 125 and b > r + 80 and b > g
            and matches(im, (1294, 723, 1419, 792), TITLES[kind], .8)
            and row_matches(im, kind, plan.material, y, True, selected=True))


def submit(nav, kind, data, plan, y, config_path, *, before_confirm=None):
    im = screen(nav)
    check_list(im, kind, plan.base)
    if not row_matches(im, kind, plan.material, y, True):
        raise SallyStop('素材行发生变化')
    nav.device.click(Point(1210, y-34))
    time.sleep(1)
    if not selected_matches(screen(nav), kind, plan, y):
        raise SallyStop('未确认选中的唯一素材，未继续')
    nav.device.click(Point(1354, 768))
    wait(nav, QUESTION, prompt(kind))
    for _ in range(2):
        time.sleep(.4)
        if not confirm_matches(screen(nav), kind, plan):
            raise SallyStop('未确认弹窗内唯一素材，未点确认')
    if plan not in plans(data, kind, config_path) or (kind == 'compose' and done_today()):
        raise SallyStop('白名单或今日合成状态已变化，未点确认')
    if before_confirm is not None:
        before_confirm()
    event = dict(base=plan.base.serial, material=plan.material.name)
    if not get_jp_telemetry_store().record_event(kind + '.pending', event):
        raise SallyStop('未能记录强化进度，未点确认')
    nav.device.click(Point(904, 763))
    # 弹窗退场时旧列表会短暂露出，等选中状态清空再离开。最后一振用完时显示横线。
    end = time.monotonic() + 45
    while time.monotonic() < end:
        time.sleep(.8)
        im = screen(nav)
        if (matches(im, HEADER, header(kind, True))
                and not matches(im, COUNT, '1/30', .8)
                and max(im.getpixel((1300, 720))) - min(im.getpixel((1300, 720))) < 20
                and jp_vision.find(im, 'home/catalog')):
            break
    else:
        raise SallyStop('未确认强化结束，停止且不补点')
    leave(nav)


def strengthen(nav, watch, data, kind, config_path, preview, *, allowed=None, before_confirm=None):
    options = plans(data, kind, config_path)
    if allowed is not None:
        options = [p for p in options if p.pool <= allowed and p.base.serial in allowed]
    if not options:
        nav._go_home()
        return None
    enter(nav, kind)
    hit = scan(nav, kind, [p.base for p in options])
    if not hit:
        leave(nav)
        raise SallyStop('刀帐中有候选，但列表未找到可确认的本体')
    base, y = hit
    nav.device.click(Point(1373, y-34))
    wait(nav, HEADER, header(kind, True))
    options = [p for p in options if p.base == base]
    hit = scan(nav, kind, [p.material for p in options], base)
    if not hit:
        leave(nav)
        raise SallyStop('未找到可确认的素材，未执行强化')
    material, y = hit
    plan = next(p for p in options if p.material == material)
    detail = f'{base.zh}（等级 {base.level}、乱舞 {base.ranbu}）使用 {material.zh} 1 振'
    if preview:
        leave(nav)
        return data, detail + '，仅预览，未勾选'
    submit(nav, kind, data, plan, y, config_path, before_confirm=before_confirm)
    fresh = jp_formation_preset._refresh(nav, watch)
    verify(data, fresh, plan, kind)
    lost = set(jp_party._sword_map(data)) - set(jp_party._sword_map(fresh))
    if not get_jp_telemetry_store().record_event(kind + '.verified', {
            'base': base.serial, 'material': lost.pop()}):
        raise SallyStop('强化已核对，但未记入账本，停止后续操作')
    nav._go_home()
    return fresh, detail + '，已核对刀帐、编队和本体成长'


def slots(nav, data):
    directory(nav)
    wait(nav, (830, 364, 990, 430), '鍛刀')
    nav.device.click(Point(900, 398))
    wait(nav, (1028, 140, 1153, 187), '所持刀剣')
    count = len(jp_party._sword_map(data))
    previous = None
    for _ in range(8):
        time.sleep(.6)
        im = screen(nav)
        if not matches(im, (1028, 140, 1153, 187), '所持刀剣'):
            raise SallyStop('已离开刀位画面')
        values = [unicodedata.normalize('NFKC', ''.join(t.split())) for t, c in
                  jp_ocr.read(im.crop((1155, 139, 1320, 188))) if c >= .94]
        match = re.fullmatch(r'(\d+)/(\d+)', values[0]) if len(values) == 1 else None
        if match and int(match[1]) == count and previous == values:
            leave(nav)
            return max(0, int(match[2]) - count)
        previous = values
    leave(nav)
    raise SallyStop('所持数量与刀帐不符，未领取')


class SwordInbox(jp_inbox.JpInboxSupplies):
    def filter_swords(self):
        self._click_hit('inbox/filter', '絞込／並び')
        self._wait(frozenset({'inbox_filter'}), 12, frozenset({'inbox_list', 'loading', 'unknown'}), '筛选刀剑')
        im = screen(self)
        if jp_inbox._read(im, (850, 225, 996, 267)) != '全選択解除':
            raise SallyStop('未确认筛选重置按钮')
        self.device.click(Point(919, 247))
        time.sleep(self.poll)
        im = screen(self)
        if (self.classify(im) != 'inbox_filter'
                or jp_inbox._active_filters(im) != {(916, 490), (916, 654)}
                or jp_inbox._read(im, (874, 632, 961, 676)) != '全て'):
            raise SallyStop('受取箱筛选状态不明确')
        self.device.click(Point(916, 654))
        time.sleep(self.poll)
        im = screen(self)
        if self.classify(im) != 'inbox_filter' or jp_inbox._active_filters(im) != {(916, 490)}:
            raise SallyStop('未能单独筛选刀剑')
        self._click_hit('inbox/apply', '确认刀剑筛选', image=im)
        self._wait(frozenset({'inbox_list'}), 12, frozenset({'inbox_filter', 'loading', 'unknown'}), '显示刀剑邮件')

    def swords(self, limit, preview):
        total = self._open_inbox()
        self.filter_swords()
        time.sleep(1)
        im = self._checked_list(0)
        items = []
        for y in (344, 481, 618)[:min(limit, 3)]:
            if not jp_inbox._match_box(im, 'inbox/sword-icon', (192, y-99, 303, y+18), threshold=.92):
                break
            label = jp_inbox._clean_label(jp_inbox._read(im, (322, y-102, 1050, y-65)))
            if not label.endswith('×1') or not sword_db.find_by_name(label[:-2], fuzzy=False):
                raise SallyStop('刀剑邮件名称或数量不明确，未领取')
            items.append((label, y))
        if len(items) > total or (not items and not self._empty_supplies(im)):
            raise SallyStop('刀剑邮件与待领状态不符')
        if items and not preview:
            self._receive(items)
        self._show_all()
        time.sleep(1)  # 等待筛选弹窗退场，再点列表关闭按钮
        self._close_list(self._checked_list(0))
        return [label[:-2] for label, _ in items]


def verify_mail(data, fresh, names):
    guard.checked_groups(fresh)
    old, new = map(jp_party._sword_map, (data, fresh))
    added = new.keys() - old.keys()
    if (not old.keys() <= new.keys() or len(added) != len(names)
            or jp_formation_preset._teams(data) != jp_formation_preset._teams(fresh)):
        raise SallyStop('领取后刀帐或编队变化与预期不符')
    found = [sword_db.find_game_sword(new[sid]['sword_id']) for sid in added]
    if not all(found) or sorted(s[1]['name'] for s in found) != sorted(names):
        raise SallyStop('领取后的刀剑与邮件不符')


def sugar(nav, watch, data, preview, config_path):
    guard.checked_groups(data)
    free = slots(nav, data)
    box = SwordInbox(nav.device)
    claimed = fed = 0
    while True:
        was_full = free == 0
        names = box.swords(free, preview) if free else []
        nav._go_home()
        if names:
            if preview:
                yield f'[日服炼糖] 空位 {free}，可领「{"、".join(names)}」，未领取'
            else:
                fresh = jp_formation_preset._refresh(nav, watch)
                verify_mail(data, fresh, names)
                data = fresh
                claimed += len(names)
                free -= len(names)
                yield f'[日服炼糖] 已核对领取 {len(names)} 振'
        while True:
            result = strengthen(nav, watch, data, 'union', config_path, preview)
            if not result:
                break
            data, detail = result
            yield '[日服炼糖] ' + detail
            if preview:
                return
            fed += 1
            free += 1
        if preview:
            yield '[日服炼糖] 现有刀帐中没有可安全习合的重刀，未领取、未习合'
            return
        if not free or (not was_full and not names):
            break
    reason = '已满仓，没有能安全习合的重刀' if not free else '没有可继续领取的刀剑邮件'
    yield f'[日服炼糖] 已领 {claimed} 振，习合 {fed} 振。{reason}'


def run_script(kind, config_path=None, params=None):
    action = (params or {}).get('action', 'preview')
    if kind not in LABELS or action not in ('preview', 'loop' if kind == 'sugar' else 'one'):
        raise FlowAborted('请选择有效的日服强化方式')
    preview = action == 'preview'
    label = LABELS[kind]
    try:
        if kind == 'compose' and not preview and done_today():
            yield '[日服合成] 今天已经合成过，跳过'
            return
        yield f'[日服{label}] 核对刀帐与编队'
        with jp_game_device.JpGameDevice(jp_browser.JpBrowser()) as device:
            with jp_party.PartyWatch(formation_only=True) as watch:
                nav = JpSortie(device)
                data = jp_formation_preset._refresh(nav, watch)
                if kind == 'sugar':
                    yield from sugar(nav, watch, data, preview, config_path)
                    return
                result = strengthen(nav, watch, data, kind, config_path, preview)
                if not result and not preview:
                    raise SallyStop('没有可安全使用的重刀')
                yield f'[日服{label}] ' + (result[1] if result else '没有可安全使用的重刀，未操作')
    except (jp_party.PartyWatchError, jp_vision.TemplateNotFound, SallyStop, TimeoutError,
            jp_browser.BrowserError, OSError, sqlite3.Error, ValueError) as exc:
        raise FlowAborted(f'日服{label}未完成：{exc}') from exc

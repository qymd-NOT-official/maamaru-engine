"""日服刀解：以本次结成名单为准，核对可刀解列表。"""
from collections import defaultdict
from datetime import datetime, timedelta
import json
import sqlite3
from pathlib import Path
import time

from . import jp_browser, jp_game_device, jp_formation, jp_formation_preset, jp_ocr
from . import jp_party, jp_vision, sword_db
from .device_adapter import Point
from .flow_control import FlowAborted
from .flows.smith import DISMANTLE_WHITELIST
from .jp_sally import SallyStop
from .jp_sortie import JpSortie
from .runtime_paths import JP_DATA_DIR
from .telemetry import get_jp_telemetry_store

STATE = JP_DATA_DIR / "state" / "dismantle.json"


def whitelist(config_path):
    config = json.loads(Path(config_path).read_text('utf-8-sig'))
    names = config.get('dismantle', {}).get('whitelist', DISMANTLE_WHITELIST)
    if not isinstance(names, list) or not names:
        raise SallyStop('刀解白名单为空，未选刀')
    result = set()
    for name in names:
        if isinstance(name, str) and name.strip():
            matches = [key for key, info in sword_db.all_swords().items()
                       if name.strip() in (info['name'], info.get('name_zh'))]
            if len(matches) == 1:
                result.add(matches[0])
    return result


def checked_groups(data):
    assigned = set(jp_formation_preset._teams(data).values())
    roster = jp_party._sword_map(data)
    raw = data.get('sword') or {}
    if (not roster or len(roster) != len(raw.get('sword', raw))
            or not assigned.issubset(roster)):
        raise SallyStop('部队与刀帐不完整，未选刀')
    grouped = defaultdict(list)
    for serial, row in roster.items():
        found = sword_db.find_game_sword(row['sword_id'])
        if (not found or str(row.get('serial_id')) != serial
                or type(row.get('protect')) is not int or row['protect'] not in (0, 1)):
            raise SallyStop('有成员身份不明，无法排除重名')
        catalog, info, form = found
        grouped[info['name']].append((serial, row, catalog, info, form))
    return grouped


def safe_material(row):
    equipment = ('horse_serial_id', 'item_id', 'artifact_serial_id1', 'artifact_serial_id2',
                 'equip_serial_id1', 'equip_serial_id2', 'equip_serial_id3', 'equip_serial_id4')
    required = dict(protect=0, status=0, level=1, ranbu_level=1, exp=0, ranbu_exp=0,
                    role_id=0, evol_num=0)
    return (all(type(row.get(k)) is int and row[k] == v for k, v in required.items())
            and all(row.get(k, 'unknown') is None for k in equipment)
            and type(row.get('hp')) is int and row['hp'] > 0 and row['hp'] == row.get('hp_max'))


def candidates(data, allowed):
    assigned = set(jp_formation_preset._teams(data).values())
    choices = {}
    for name, group in checked_groups(data).items():
        unlocked = [entry for entry in group if entry[1].get('protect') != 1]
        if len(unlocked) != 1:
            continue
        serial, row, catalog, info, form = unlocked[0]
        if catalog not in allowed or serial in assigned or form != 'normal':
            continue
        if not any(other[2] == catalog and other[1].get('protect') == 1 for other in group):
            continue
        if not safe_material(row):
            continue
        choices[name] = (serial, info.get('name_zh') or name, row['hp'], row['hp_max'])
    return choices


def label(image, roi, text, score=.94):
    return any(''.join(t.split()) == text and c >= score for t, c in jp_ocr.read(image.crop(roi)))


def wait_label(nav, roi, text):
    deadline = time.monotonic() + 18
    while time.monotonic() < deadline:
        time.sleep(.6)
        image = nav.device.screenshot(force=True)
        if image.size != (1508, 1003):
            raise SallyStop('游戏画面尺寸变化，未继续刀解')
        if label(image, roi, text):
            return image
    raise SallyStop(f'未确认「{text}」，请检查游戏画面')


TITLE = (650, 138, 850, 195)
COUNT = (1287, 409, 1428, 454)


def enter(nav):
    nav._go_home()
    nav._click_hit('home/catalog', '目録')
    image = wait_label(nav, (830, 364, 990, 430), '鍛刀')
    if nav.classify(image) != 'directory':
        raise SallyStop('目录未确认')
    nav.device.click(Point(900, 398))
    wait_label(nav, (49, 380, 105, 526), '刀解')
    nav.device.click(Point(76, 452))
    wait_label(nav, TITLE, '刀解選択')


def leave(nav):
    image = nav.device.screenshot(force=True)
    if not label(image, TITLE, '刀解選択') or not label(image, COUNT, '0/30', .8):
        raise SallyStop('未确认刀解列表没有勾选，已停止')
    nav._click_hit('home/catalog', '目录', image=image)
    nav._wait(frozenset({'directory'}), 12, frozenset({'unknown', 'loading'}), '打开目录')
    nav._go_home()


def visible(image, choices):
    if (image.size != (1508, 1003) or not label(image, TITLE, '刀解選択')
            or not label(image, COUNT, '0/30', .8)):
        raise SallyStop('未确认刀解页或已有勾选，已停止')
    tokens = jp_ocr.read_tokens(image.crop((192, 248, 574, 792)))
    for name, score, x, cy in tokens:
        y = round(cy + 248)
        if name not in choices or score < .96 or x > 212 or not 329 <= y <= 776:
            continue
        _, _, hp, maximum = choices[name]
        if not any(t == f'{hp}/{maximum}' and c >= .95 and tx > 300 and abs(ty-cy+22) < 5
                   for t, c, tx, ty in tokens):
            continue
        for top, bottom in ((-79, -54), (-56, -34)):
            strip = image.crop((498, y+top, 572, y+bottom))
            if not any(''.join(t.split()) == 'Lv.1' and c >= .88 for t, c in
                       jp_ocr.read(strip.resize((222, strip.height*3)))):
                break
        else:
            if label(image, (1163, y-74, 1229, y+9), '選択'):
                return name, y
    return None


def scan(nav, choices):
    previous = None
    for _ in range(36):
        image = nav.device.screenshot(force=True)
        hit = visible(image, choices)
        if hit:
            if visible(nav.device.screenshot(force=True), choices) != hit:
                raise SallyStop('刀解候选行发生变化，未继续')
            return hit
        fingerprint = image.crop((451, 250, 1126, 790)).tobytes()
        if fingerprint == previous:
            break
        previous = fingerprint
        for _ in range(6):
            jp_formation._wheel(nav.device._browser, jp_formation.PICKER_WHEEL_DY)
            time.sleep(.12)
        time.sleep(.8)
    raise SallyStop('未能在刀解列表确认候选，未选刀')


def open_confirmation(nav, name, y):
    image = nav.device.screenshot(force=True)
    if not (image.size == (1508, 1003) and label(image, TITLE, '刀解選択')
            and label(image, COUNT, '1/30', .90)
            and label(image, (192, y-19, 433, y+11), name, .97)
            and label(image, (1287, 702, 1429, 818), '刀解')):
        raise SallyStop('未确认仅选中目标，停止刀解')
    # 当前行绿色选中边框。列表移动或原位置显示其他成员都不能继续。
    pixels = image.crop((201, y-82, 421, y+22)).convert('RGB')
    if sum(g > 210 and r < 170 and b < 110 for r, g, b in pixels.getdata()) < 300:
        raise SallyStop('目标行未确认选中，停止刀解')
    nav.device.click(Point(1355, 762))


def confirm_one(nav, name, *, forge_check=None):
    # 2026-12-13 日服运行帧 1508×1003。复核弹窗内唯一一张卡，不沿用列表坐标。
    for _ in range(2):
        time.sleep(.5)
        image = nav.device.screenshot(force=True)
        if not (image.size == (1508, 1003)
                and label(image, (380, 193, 1124, 264), '選択している刀剣を刀解してもよろしいですか？')
                and label(image, (1228, 211, 1386, 260), '1/30', .89)
                and label(image, (151, 371, 397, 413), name, .97)
                and label(image, (445, 322, 529, 346), 'Lv.1', .89)
                and label(image, (443, 345, 529, 369), 'Lv.1', .89)
                and label(image, (790, 729, 1012, 798), 'はい', .97)):
            raise SallyStop('刀解弹窗未确认唯一目标，未点确认')
    if forge_check is not None:
        forge_check()
    elif done_today():
        raise SallyStop('今天已经刀解过，未点确认')
    remember('pending', name)
    nav.device.click(Point(904, 763))


def remember(status, name):
    STATE.parent.mkdir(exist_ok=True, parents=True)
    temp = STATE.with_suffix('.tmp')
    temp.write_text(json.dumps(dict(date=time.strftime('%Y-%m-%d'), status=status, name=name),
                               ensure_ascii=False), encoding='utf-8')
    temp.replace(STATE)


def check_forge_progress():
    # 锻刀按缺口逐振清理，不受日课一振的数量限制。上一振不确定时仍然禁止重试。
    if not STATE.exists():
        return
    state = json.loads(STATE.read_text('utf-8'))
    if state.get('status') != 'done':
        day = datetime.strptime(state['date'], '%Y-%m-%d').date() if state.get('date') else None
        if not day or day >= datetime.now().date():
            raise SallyStop('上一振刀解结果未确认，停止腾刀位')


def done_today():
    now = datetime.now()
    start = now.replace(hour=0, minute=0, second=0, microsecond=0)
    window = dict(limit=1, from_ts=start.timestamp(), to_ts=(start + timedelta(days=1)).timestamp())
    store = get_jp_telemetry_store()
    if store.recent_events(event_type='dismantle.completed', **window):
        return True
    state = json.loads(STATE.read_text('utf-8')) if STATE.exists() else {}
    today = state.get('date') == now.date().isoformat()
    if today and state.get('status') == 'done':
        return True
    if today or store.recent_events(event_type='dismantle.unconfirmed', **window):
        raise SallyStop('今天的刀解结果未确认，请核对刀帐，今天不再自动刀解')
    return False


def verify(before, after, serial):
    old = jp_party._sword_map(before)
    fresh = jp_party._sword_map(after)
    if (serial not in old or set(old) - {serial} != set(fresh)
            or jp_formation_preset._teams(before) != jp_formation_preset._teams(after)
            or any(old[k]['sword_id'] != fresh[k]['sword_id'] for k in fresh)):
        raise SallyStop('操作后名单变化与预期不符，停止且不补点')


def execute(nav, watch, config_path, preview):
    data = jp_formation_preset._refresh(nav, watch)
    choices = candidates(data, whitelist(config_path))
    if not choices:
        nav._go_home()
        if not preview:
            raise SallyStop('没有符合条件的白名单重刀，未刀解')
        return '没有符合条件的白名单重刀'
    return dismantle_one(nav, watch, config_path, preview, data, choices)


def dismantle_one(nav, watch, config_path, preview, data, choices, *, forge_check=None):
    enter(nav)
    try:
        name, y = scan(nav, choices)
        serial, zh, hp, maximum = choices[name]
        if preview:
            return f'{zh} 等级 1，乱舞 1，生存 {hp}/{maximum}，另有锁定留存。未勾选、未刀解'
        if name not in candidates(data, whitelist(config_path)) or (forge_check is None and done_today()):
            raise SallyStop('白名单或今日刀解状态变化，未继续')
    finally:
        if preview:
            leave(nav)
    if visible(nav.device.screenshot(force=True), choices) != (name, y):
        raise SallyStop('选刀前候选行已变化')
    nav.device.click(Point(1197, y-34))
    time.sleep(1.5)
    open_confirmation(nav, name, y)
    time.sleep(1.5)
    if forge_check is None:
        confirm_one(nav, name)
    else:
        def check():
            check_forge_progress()
            if candidates(data, whitelist(config_path)).get(name) != choices[name]:
                raise SallyStop('刀解白名单变化，未点确认')
            forge_check()
        confirm_one(nav, name, forge_check=check)
    time.sleep(2)
    wait_label(nav, TITLE, '刀解選択')
    leave(nav)
    fresh = jp_formation_preset._refresh(nav, watch)
    verify(data, fresh, serial)
    remember('done', name)
    nav._go_home()
    return f'已刀解 {zh} 1 振，已核对刀帐和全部编队'


def run_script(config_path=None, params=None):
    action = (params or {}).get('action', 'preview')
    if action not in ('preview', 'one'):
        raise FlowAborted('请选择刀解预览或刀解一振')
    try:
        if action == 'one' and done_today():
            yield '[日服刀解] 今天已经刀解过，跳过'
            return
        with jp_game_device.JpGameDevice(jp_browser.JpBrowser()) as device:
            with jp_party.PartyWatch(formation_only=True) as watch:
                result = execute(JpSortie(device), watch, config_path, action == 'preview')
        yield f'[日服刀解] {result}'
    except (jp_party.PartyWatchError, jp_vision.TemplateNotFound, SallyStop,
            jp_browser.BrowserError, OSError, sqlite3.Error, ValueError) as exc:
        raise FlowAborted(f'刀解流程未完成：{exc}') from exc

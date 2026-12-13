"""日服普通锻刀。2026-12-13 JpGameDevice 原帧 1508×1003。"""
from dataclasses import dataclass
from datetime import datetime, timedelta
import re
import sqlite3
import time
import unicodedata

from . import jp_composition, jp_dismantle, jp_formation_preset, jp_party
from . import jp_browser, jp_game_device, jp_listener, jp_ocr, jp_vision, sword_db
from .device_adapter import Point
from .flow_control import FlowAborted
from .jp_composition import directory, leave, matches, screen, wait
from .jp_ledger import FORGE_RECIPE_KEYS
from .jp_sally import SallyStop
from .jp_sortie import JpSortie
from .telemetry import get_jp_telemetry_store

HELD = (1028, 140, 1153, 187)
TITLE = (597, 136, 908, 194)
ROW = 147
RESOURCES = ((0, 0), (204, 0), (0, 289), (204, 289))
FIELDS = ('recipe_charcoal', 'recipe_steel', 'recipe_coolant', 'recipe_whetstone')


@dataclass(frozen=True)
class Order:
    action: str
    times: int
    recipe: tuple[int, ...]
    speed: bool
    ten: bool
    daily: bool
    targets: tuple[str, ...] = ()
    stop_on_hit: bool = True
    capacity_action: str = 'stop'

    @property
    def watching(self):
        return bool(self.targets) and self.stop_on_hit

    @property
    def count(self):
        return 10 if self.ten else 1

    @property
    def bills(self):
        return 9 if self.ten else 1

    @property
    def title(self):
        return '十連鍛刀資源投入' if self.ten else '鍛刀資源投入'


def _targets(raw):
    if isinstance(raw, str):
        raw = re.split(r'[,，、;；\r\n]+', raw)
    if not isinstance(raw, list) or any(not isinstance(name, str) for name in raw):
        raise FlowAborted('请填写目标刀剑的中日文全名')
    targets = []
    for value in raw:
        name = unicodedata.normalize('NFKC', value.strip())
        if not name:
            continue
        # 计划会影响实际资源消耗，不能按简称或相近字猜刀。
        matches = [key for key, info in sword_db.all_swords().items()
                   if name in (info['name'], info.get('name_zh'))]
        if len(matches) != 1:
            raise FlowAborted(f'未能唯一确认目标「{name}」，请填中日文全名，未点火')
        if matches[0] not in targets:
            targets.append(matches[0])
    return tuple(targets)


def _name(key):
    info = sword_db.all_swords()[key]
    return info.get('name_zh') or info['name']


def order(params, daily=False):
    mode = params.get('mode', 'single')
    action = params.get('action', 'preview')
    if mode not in ('single', 'ten') or action not in ('preview', 'start', 'collect'):
        raise FlowAborted('请选择有效的日服锻刀方式')
    ten = mode == 'ten'
    times = params.get('ten_batches' if ten else 'times', 1 if ten else 3)
    speed = params.get('ten_speedup' if ten else 'single_speedup', False)
    recipe = tuple(params.get(k, 50) for k in FIELDS)
    if (type(times) is not int or not 1 <= times <= (20 if ten else 200)
            or type(speed) is not bool or (daily and ten)
            or any(type(v) is not int or not 50 <= v <= 999 for v in recipe)):
        raise FlowAborted('请检查炉数、加速符和配方，日服普通配方每项 50～999')
    targets = _targets(params.get('watch_names', ''))
    stop = params.get('stop_on_hit', True)
    if type(stop) is not bool:
        raise FlowAborted('请检查锻出目标就收手的设置')
    if targets and ten and action == 'start':
        raise FlowAborted('日服十连尚不能核对全部结果，请改用单锻或清空目标名单，未点火')
    cleanup = params.get('capacity_action', 'stop')
    if cleanup not in ('stop', 'dismantle', 'sugar'):
        raise FlowAborted('刀位不足时的处理方式无效，未操作')
    return Order(action, times, recipe, speed, ten, daily, targets, stop, cleanup)


def _daily_hit(store, job):
    if not job.daily or not job.watching or job.action == 'collect':
        return None
    start = datetime.now().replace(hour=0, minute=0, second=0, microsecond=0)
    rows = store.recent_events(event_type='forge.collected', script='jp_listener',
                               from_ts=start.timestamp(), to_ts=(start+timedelta(days=1)).timestamp(),
                               limit=1000)
    for row in rows:
        for sword in row['payload'].get('swords', []):
            sid = sword.get('sword_id')
            found = sword_db.find_game_sword(sid) if type(sid) is int else None
            if found and found[0] in job.targets:
                return found[0]
    return None


def remaining(store, job):
    if not job.daily:
        return job.times
    start = datetime.now().replace(hour=0, minute=0, second=0, microsecond=0)
    rows = store.recent_events(event_type='forge.started', from_ts=start.timestamp(),
                               to_ts=(start+timedelta(days=1)).timestamp(), limit=job.times)
    return max(0, job.times - sum(row['payload'].get('count', 1) for row in rows))


def number(im, box, score=.92):
    crop = im.crop(box)
    for scale in (1, 3):
        hits = jp_ocr.read(crop if scale == 1 else crop.resize((crop.width*scale, crop.height*scale)))
        if len(hits) == 1:
            raw, confidence = hits[0]
            text = unicodedata.normalize('NFKC', raw).strip()
            if confidence >= score and re.fullmatch(r'[0-9]+(?:,[0-9]{3})*', text):
                return int(text.replace(',', ''))
    raise SallyStop('未能读清锻刀数字，已停止')


def check_box(im, y):
    pixels = list(im.crop((1046, y-17, 1079, y+17)).getdata())
    red = sum(r > 120 and r-g > 70 for r, g, b in pixels)
    if red >= 100:
        return True
    if red == 0 and sum(max(p) < 170 for p in pixels) >= 45:
        return False
    raise SallyStop('御札或手伝い札的勾选状态不明确')


def recipe_page(im, job):
    if not (matches(im, TITLE, job.title)
            and matches(im, (1045, 679, 1143, 716), '手伝い札')
            and matches(im, (1156, 679, 1268, 716), '依頼札')):
        raise SallyStop('未确认普通锻刀配方页，已停止')
    if any(check_box(im, y) for y in (326, 409, 493, 576)):
        raise SallyStop('已选中御札，请先取消，未点火')


def amounts(im):
    return tuple(number(im, (622+x, 320+y, 803+x, 416+y), .96) for x, y in RESOURCES)


def set_recipe(nav, job):
    im = screen(nav)
    recipe_page(im, job)
    values = amounts(im)
    for index, ((x, y), want) in enumerate(zip(RESOURCES, job.recipe)):
        for _ in range(28):
            have = values[index]
            if have == want:
                break
            if not 50 <= have <= 999:
                raise SallyStop('当前配方数值异常，未点火')
            # 先加后减，避免从 100 调到 050 时先越过最低用量。
            changes = [(column, int(b)-int(a)) for column, (a, b) in
                       enumerate(zip(f'{have:03}', f'{want:03}')) if a != b]
            column, delta = max(changes, key=lambda pair: pair[1])
            units = (100, 10, 1)[column]
            im = screen(nav)
            recipe_page(im, job)
            if amounts(im) != values:
                raise SallyStop('调整过程中配方发生变化')
            for _ in range(abs(delta)):
                nav.device.click(Point(653+x+60*column, (305 if delta > 0 else 430)+y))
                time.sleep(.18)
            time.sleep(.4)
            expected = list(values)
            expected[index] += units*delta
            values = amounts(screen(nav))
            if values != tuple(expected):
                raise SallyStop('配方调整后数字不符，未点火')
    im = screen(nav)
    recipe_page(im, job)
    if check_box(im, 657) != job.speed:
        nav.device.click(Point(1062, 657))
        time.sleep(.7)


def cost_check(im, job, resource):
    recipe_page(im, job)
    if amounts(im) != job.recipe or check_box(im, 657) != job.speed:
        raise SallyStop('配方或加速符设置不符，未点火')
    for (x, y), key, amount in zip(RESOURCES, FORGE_RECIPE_KEYS, job.recipe):
        before = number(im, (694+x, 435+y, 809+x, 475+y))
        after = number(im, (694+x, 489+y, 809+x, 527+y))
        if before != resource.get(key) or before-after != amount*job.count:
            raise SallyStop('资源余额或预计消耗不符，未点火')
    bills = number(im, (1158, 741, 1241, 786))
    if bills != resource.get('bill') or bills-number(im, (1158, 793, 1241, 831)) != job.bills:
        raise SallyStop('委托符数量不符，未点火')
    speed = number(im, (1047, 741, 1129, 786))
    if job.speed and speed-number(im, (1047, 793, 1129, 831)) != job.count:
        raise SallyStop('加速符数量不符，未点火')
    if not matches(im, (1282, 704, 1420, 815), '鍛刀'):
        raise SallyStop('未确认锻刀按钮')
    return speed


def capacity(im, room):
    if not matches(im, HELD, '所持刀剣'):
        raise SallyStop('未确认锻刀页')
    for raw, score in jp_ocr.read(im.crop((1155, 139, 1320, 188))):
        match = re.fullmatch(r'(\d+)/(\d+)', unicodedata.normalize('NFKC', ''.join(raw.split())))
        if not match or int(match[1]) != room.get('held'):
            continue
        held, limit = map(int, match.groups())
        if limit < held:
            raise SallyStop('所持数量超过读到的刀位上限，未清理、未点火')
        if score >= .94:
            return limit - held
        # 150 / 150 的空白和斜杠会拖低整行置信度。单独读两侧，要求和整行一致。
        if (im.size == (1508, 1003) and number(im, (1155, 139, 1215, 188), .94) == held
                and number(im, (1241, 139, 1312, 188), .94) == limit):
            return limit - held
    raise SallyStop('刀位与本次刀帐未对上，未点火')


def reserved(room):
    return sum(10 if slot['multiple'] else 1 for slot in room['slots'].values())


def space(im, room):
    return max(0, capacity(im, room) - reserved(room))


def available(im, room, job):
    slots = []
    for slot in range(1, 5):
        offset = ROW*(slot-1)
        if str(slot) in room['slots'] or not matches(im, (250, 270+offset, 470, 342+offset), '待機中'):
            continue
        box = ((1052, 256+offset, 1176, 351+offset) if job.ten
               else (890, 259+offset, 1042, 351+offset))
        if matches(im, box, '鍛刀') and (not job.ten or matches(im, box, '十連')):
            slots.append(slot)
    return slots


def latest(store, kind):
    rows = store.recent_events(event_type=kind, script='jp_listener', limit=1)
    return rows[0] if rows else {'id': 0}


def receipt(store, kind, after):
    deadline = time.monotonic() + 35
    while time.monotonic() < deadline:
        event = latest(store, kind)
        if event['id'] > after:
            return event
        time.sleep(.4)
    raise SallyStop('没有收到本次锻刀数据，请检查日服数据同步，未重复点击')


def enter(nav, store):
    directory(nav)
    wait(nav, (830, 364, 990, 430), '鍛刀')
    cursor = latest(store, 'forge.room')['id']
    nav.device.click(Point(900, 398))
    wait(nav, HELD, '所持刀剣')
    event = receipt(store, 'forge.room', cursor)
    room = event['payload']
    if (type(room.get('held')) is not int or room['held'] < 1
            or not isinstance(room.get('slots'), dict)
            or any(k not in ('1', '2', '3', '4') or not isinstance(s, dict)
                   or s.get('slot_no') != int(k) or not isinstance(s.get('multiple'), list)
                   for k, s in room['slots'].items())
            or not isinstance(room.get('resource'), dict)
            or any(type(room['resource'].get(k)) is not int for k in (*FORGE_RECIPE_KEYS, 'bill'))):
        raise SallyStop('本次锻刀数据不完整，未继续')
    time.sleep(1)
    return room


def ready(im, room):
    return [int(k) for k, row in room['slots'].items()
            if not row['multiple'] and matches(im, (250, 270+ROW*(int(k)-1),
                                                   470, 342+ROW*(int(k)-1)), '完成')]


def finish(nav, sword_id):
    found = sword_db.find_game_sword(sword_id)
    if not found:
        raise SallyStop('收刀结果未知，请查看游戏')
    info = found[1]
    end = time.monotonic()+45
    while time.monotonic() < end:
        time.sleep(.7)
        im = screen(nav)
        if (matches(im, (190, 614, 444, 660), info['name'], .95)
                and matches(im, (940, 608, 1079, 659), 'スキップ')):
            nav.device.click(Point(740, 733))
            wait(nav, HELD, '所持刀剣')
            return found[0]
    raise SallyStop('未认出收刀画面，请确认结果，未继续开炉')


def collect(nav, store, room, slot):
    cursor = latest(store, 'forge.collected')['id']
    im = screen(nav)
    if not capacity(im, room):
        raise SallyStop('没有空刀位，未收刀')
    if slot not in ready(im, room):
        raise SallyStop('炉位状态变化，未继续收刀')
    nav.device.click(Point(360, 305+ROW*(slot-1)))
    result = receipt(store, 'forge.collected', cursor)['payload']
    if result.get('slot_no') not in (None, slot) or result.get('count') != 1:
        raise SallyStop('收刀回执与炉位不符')
    swords = result.get('swords')
    if (not isinstance(swords, list) or len(swords) != 1 or not isinstance(swords[0], dict)
            or type(swords[0].get('sword_id')) is not int):
        raise SallyStop('收刀结果不完整，未继续开炉')
    return finish(nav, swords[0]['sword_id'])


def verify_start(job, room, slot, speed, result):
    if result.get('slot_no') != slot or result.get('count') != job.count:
        raise SallyStop('开炉回执与本次炉位或数量不符，请核对游戏')
    after = result.get('resource') or {}
    if (after.get('bill') != room['resource']['bill'] - job.bills
            or result.get('assist_item_num') != speed - (job.count if job.speed else 0)
            or any(after.get(k) != room['resource'][k] - amount*job.count
                   for k, amount in zip(FORGE_RECIPE_KEYS, job.recipe))):
        raise SallyStop('开炉后资源或符数变化与预计不符，不再点火')
    if job.speed and (type(result.get('sword_id')) is not int or not result.get('serial_id')):
        raise SallyStop('加速后未确认锻刀结果，停止且不补点')


def start(nav, store, room, job, slot):
    im = screen(nav)
    if slot not in available(im, room, job) or space(im, room) < job.count:
        raise SallyStop('空炉或刀位变化，未点火')
    nav.device.click(Point(1117 if job.ten else 968, 305+ROW*(slot-1)))
    wait(nav, TITLE, job.title)
    time.sleep(.8)
    set_recipe(nav, job)
    cursor = latest(store, 'forge.started')['id']
    for _ in range(2):
        time.sleep(.35)
        speed = cost_check(screen(nav), job, room['resource'])
    # 数字识别耗时较长，落指前再确认页面和御札没有变化。
    current = screen(nav)
    recipe_page(current, job)
    if amounts(current) != job.recipe or check_box(current, 657) != job.speed:
        raise SallyStop('配方或加速符状态已变化，未点火')
    if _daily_hit(store, job):
        raise SallyStop('今日目标已入手，未继续点火')
    if latest(store, 'forge.started')['id'] != cursor or not remaining(store, job):
        raise SallyStop('锻刀记录发生变化，未点火')
    if not store.record_event('forge.requested', {'slot_no': slot, 'count': job.count,
                                                  'recipe': list(job.recipe)}):
        raise SallyStop('未能保存本次锻刀计划，未点火')
    nav.device.click(Point(1354, 764))
    event = receipt(store, 'forge.started', cursor)
    result = event['payload']
    verify_start(job, room, slot, speed, result)
    if job.speed:
        return finish(nav, result['sword_id'])
    wait(nav, HELD, '所持刀剣', seconds=45)
    return f"已开炉，预计日本时间 {result['finished_at']} 完成"


def affordable(job, room, free):
    resource = room['resource']
    if free < job.count:
        return '刀位不足，未自动刀解或习合'
    if resource['bill'] < job.bills:
        return '委托符不足'
    if any(resource[k] < amount*job.count for k, amount in zip(FORGE_RECIPE_KEYS, job.recipe)):
        return '锻刀资源不足'
    return ''


def original_members(data, targets):
    # 本次收取或锻出的刀、目标名单内的刀都不能用来腾位置。
    return frozenset(serial for group in jp_dismantle.checked_groups(data).values()
                     for serial, _, key, _, _ in group if key not in targets)


def shortage(im, room, job, done, empty, left):
    # 已完成的一振本身就在预留数量里，收刀只看实际空位。
    if done:
        return int(capacity(im, room) == 0)
    if (job.action == 'collect' or not left or not empty or affordable(job, room, job.count)
            or (job.watching and not job.speed and any(not s['multiple'] for s in room['slots'].values()))):
        return 0
    free = capacity(im, room) - reserved(room)
    if free < 0:
        raise SallyStop('现有炉位已超过空刀位，先等成品收取，未额外清刀')
    return max(0, job.count - free)


def _progress(store, kind):
    # 跨日后按新刀帐重新选刀，不重试昨天的候选。同日结果不明仍拦截。
    since = datetime.now().replace(hour=0, minute=0, second=0, microsecond=0).timestamp()

    def cursor(event):
        events = store.recent_events(event_type=event, limit=1, from_ts=since)
        return events[0]['id'] if events else 0

    completed = cursor(kind + '.completed')
    verified = cursor(kind + '.verified')
    if (cursor(kind + '.unconfirmed') > max(completed, verified)
            or (kind == 'union' and cursor('union.pending') > verified)):
        raise SallyStop('上次操作结果未确认，停止腾刀位')
    if kind == 'dismantle':
        jp_dismantle.check_forge_progress()
    return completed, verified, cursor('forge.started'), cursor('forge.collected')


def _clear_one(nav, watch, store, job, config_path, allowed, held, needed):
    preview = job.action == 'preview'
    kind = 'dismantle' if job.capacity_action == 'dismantle' else 'union'
    data = jp_formation_preset._refresh(nav, watch)
    if len(jp_party._sword_map(data)) != held:
        raise SallyStop('锻刀页与刀帐数量不符，未清理')

    cursor = _progress(store, kind)

    def check():
        if _progress(store, kind) != cursor or _daily_hit(store, job):
            raise SallyStop('锻刀或清理记录已变化，未点确认')

    if kind == 'dismantle':
        choices = jp_dismantle.candidates(data, jp_dismantle.whitelist(config_path))
        choices = {name: row for name, row in choices.items() if row[0] in allowed}
        if len(choices) < needed:
            raise SallyStop(f'还需 {needed} 个刀位，符合白名单保护条件的重刀只有 {len(choices)} 振，停止刀解')
        return jp_dismantle.dismantle_one(nav, watch, config_path, preview, data, choices,
                                          forge_check=check)
    plans = jp_composition.plans(data, 'union', config_path)
    pool = {sid for plan in plans if plan.pool <= allowed and plan.base.serial in allowed
            for sid in plan.pool}
    if len(pool) < needed:
        raise SallyStop(f'还需 {needed} 个刀位，可习合的现有重刀只有 {len(pool)} 振，停止习合')
    result = jp_composition.strengthen(nav, watch, data, 'union', config_path, preview,
                                       allowed=allowed, before_confirm=check)
    if not result:
        raise SallyStop('没有可安全习合的已有重刀，停止锻刀')
    return result[1]


def make_space(nav, store, room, job, config_path, allowed, need, collecting):
    method = '白名单刀解' if job.capacity_action == 'dismantle' else '习合现有重刀'
    preview = job.action == 'preview'
    yield f'[日服锻刀] {"只预览，" if preview else ""}{"收刀" if collecting else "开炉"}还需 {need} 个刀位，{method}'
    for remaining_need in range(need, 0, -1):
        image = screen(nav)
        free = capacity(image, room)
        done = ready(image, room)
        if (bool(done) != collecting or _daily_hit(store, job)
                or shortage(image, room, job, done, available(image, room, job), remaining(store, job))
                != remaining_need):
            raise SallyStop('清理前刀位或炉位发生变化，未继续')
        leave(nav)
        with jp_party.PartyWatch(formation_only=True) as watch:
            detail = _clear_one(nav, watch, store, job, config_path, allowed,
                                room['held'], remaining_need)
        yield f'[日服锻刀] {detail}'
        if preview:
            return
        fresh = enter(nav, store)
        if (fresh['slots'] != room['slots'] or fresh['held'] != room['held'] - 1
                or capacity(screen(nav), fresh) != free + 1):
            raise SallyStop('处理后未确认单独腾出一个刀位，停止且不补点')
        room = fresh
    return room


def execute(nav, store, job, config_path=None):
    if job.targets:
        mode = '命中即停' if job.stop_on_hit else '命中只报喜'
        yield f'[日服锻刀] 目标：{"、".join(map(_name, job.targets))}，{mode}'
        if job.ten and job.action == 'preview':
            yield '[日服锻刀] 十连尚不能核对全部结果，带目标名单时不会点火'
            return
        hit = _daily_hit(store, job)
        if hit:
            yield f'[日服锻刀] 今天已锻出目标【{_name(hit)}】，不再开炉'
            return
    todo = remaining(store, job)
    opened = collected = 0
    if job.daily and job.action != 'collect':
        yield f'[日服锻刀] 今日目标 {job.times} 振，还需 {todo} 振'
    allowed = None
    if job.capacity_action != 'stop':
        with jp_party.PartyWatch(formation_only=True) as watch:
            initial = jp_formation_preset._refresh(nav, watch)
            allowed = original_members(initial, job.targets)
    room = enter(nav, store)
    while True:
        im = screen(nav)
        free = space(im, room)
        empty = available(im, room, job)
        done = ready(im, room)
        left = min(todo-opened, remaining(store, job))
        reason = affordable(job, room, free)
        if allowed is not None:
            need = shortage(im, room, job, done, empty, left)
            if need:
                room = yield from make_space(nav, store, room, job, config_path, allowed, need, bool(done))
                if job.action == 'preview':
                    return
                continue
        if job.action == 'preview':
            yield (f'[日服锻刀] 只预览：空炉 {len(empty)}，已完成单锻 {len(done)}，'
                   f'预留在炉刀剑后可用刀位 {free}，委托符 {room["resource"]["bill"]} 张')
            if not left:
                yield '[日服锻刀] 今日目标已达到'
            elif reason:
                yield '[日服锻刀] ' + reason
            else:
                amounts_text = ' / '.join(str(v*job.count) for v in job.recipe)
                yield (f'[日服锻刀] 每炉 {job.count} 振，资源 {amounts_text}，'
                       f'委托符 {job.bills} 张，加速符 {job.count if job.speed else 0} 张，未收刀、未点火')
            break
        previous = room
        acquired = None
        if done:
            slot = done[0]
            acquired = collect(nav, store, room, slot)
            collected += 1
            yield f'[日服锻刀] 从第 {slot} 炉收取{_name(acquired)}'
            gained = 1
        elif job.action == 'collect' or left <= 0:
            break
        elif job.watching and not job.speed and any(not s['multiple'] for s in room['slots'].values()):
            yield '[日服锻刀] 还有单锻未收，待下次确认结果再开炉'
            break
        elif reason or not empty:
            detail = reason or '暂无空炉，不等待、不加速已有炉位'
            if reason and not opened:
                leave(nav)
                raise SallyStop(detail)
            yield f'[日服锻刀] {detail}'
            break
        else:
            slot = empty[0]
            result = start(nav, store, room, job, slot)
            opened += 1
            gained = job.count if job.speed else 0
            collected += gained
            if job.speed:
                acquired = result
                result = '已收取' + _name(acquired)
            yield f'[日服锻刀] 第 {slot} 炉{result}'
        leave(nav)
        room = enter(nav, store)
        if (room['held'] != previous['held'] + gained
                or (str(slot) in room['slots']) != (gained == 0)):
            raise SallyStop('刀帐数量或炉位变化与预计不符，停止且不补点')
        if acquired in job.targets:
            name = _name(acquired)
            yield f'[日服锻刀] 🎉 第 {slot} 炉出了目标【{name}】！'
            try:
                from .notify import notify
                notify(f'日服锻刀出了【{name}】！', title='JP Forge Hit!', tags='tada,sword')
            except Exception:
                yield '[日服锻刀] 报喜通知未发出'
            if job.stop_on_hit:
                yield '[日服锻刀] 目标到手，按设定收手'
                break
    leave(nav)
    if job.action != 'preview':
        yield f'[日服锻刀] 本次开炉 {opened} 次，收刀 {collected} 振'


def run_script(config_path=None, params=None, *, daily=False):
    job = order(params or {}, daily)
    try:
        store = get_jp_telemetry_store()
        with jp_game_device.JpGameDevice(jp_browser.JpBrowser()) as device:
            jp_listener.start_listener(launch_browser_if_needed=False)
            for _ in range(40):
                if jp_listener.listener_status()['state'] == 'listening':
                    break
                time.sleep(.25)
            else:
                raise SallyStop('未连接日服数据同步')
            yield '[日服锻刀] 核对刀位、炉位和资源'
            yield from execute(JpSortie(device), store, job, config_path)
    except (jp_party.PartyWatchError, jp_vision.TemplateNotFound, SallyStop, TimeoutError, jp_browser.BrowserError,
            OSError, sqlite3.Error, ValueError) as exc:
        raise FlowAborted(f'日服锻刀未完成：{exc}') from exc

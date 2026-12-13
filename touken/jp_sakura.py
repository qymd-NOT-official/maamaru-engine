"""日服刷花。以新鲜结成名单选人，出阵沿用日服普通合战场。"""
from dataclasses import dataclass
import re
import time

from . import jp_browser, jp_formation as formation, jp_formation_preset as presets
from . import jp_game_device, jp_ocr, jp_party, jp_sally, jp_vision, sword_db, team_state, youzu_log
from .device_adapter import Point
from .flow_control import FlowAborted
from .jp_sally import SallyStop
from .jp_sortie import JpSortie

MAX_ROUNDS = 40


@dataclass(frozen=True)
class Target:
    serial: str
    name: str
    zh: str
    level: int
    fatigue: int
    capacity: int
    catalog: str
    form: str

    def preset(self, team):
        return {'target_team': team, 'slots': {'1': {
            'observation_id': 'jp:' + self.serial, 'sword_catalog_id': self.catalog,
            'form_status': self.form}}}


def eligible(row, threshold):
    if any(type(row.get(k)) is not int for k in (
            'protect', 'level', 'fatigue', 'status', 'sword_id', 'hp', 'hp_max')):
        return False
    if (row['protect'] != 1 or row['level'] <= 1 or row['status'] != 0
            or not 0 <= row['fatigue'] <= 100 or not 0 < row['hp'] <= row['hp_max']
            or row.get('burnout_status') != 0):
        return False
    injury = youzu_log.injury_tier(row['hp'], row['hp_max'])
    return not injury or not team_state.injury_reaches_threshold(injury, threshold)


def target_for(serial, row, threshold):
    if str(row.get('serial_id')) != serial or not eligible(row, threshold):
        return None
    found = sword_db.find_game_sword(row['sword_id'])
    if not found:
        return None
    catalog, info, form = found
    capacity = info.get('slots')
    if type(capacity) is not int or not 1 <= capacity <= 3:
        return None
    return Target(serial, info['name'], info.get('name_zh') or info['name'],
                  row['level'], row['fatigue'], capacity, catalog, form)


def members(data, team):
    if jp_party.party_status(data, team) != 1:
        raise SallyStop(f'第{team}部队未待命，不能刷花')
    slots = data['party'][str(team)].get('slot')
    if not isinstance(slots, dict) or set(slots) != set('123456'):
        raise SallyStop('部队位置不完整，停止刷花')
    return {slot: serial for (t, slot), serial in presets._teams(data).items() if t == team}


def candidates(data, team, threshold, completed):
    members(data, team)
    assigned = set(presets._teams(data).values())
    roster = jp_party._sword_map(data)
    if not roster or not assigned.issubset(roster):
        raise SallyStop('未读齐刀帐与编队，无法选择刷花成员')
    result = []
    for serial, row in roster.items():
        if serial in assigned or serial in completed:
            continue
        target = target_for(serial, row, threshold)
        if target and target.fatigue <= 49:
            result.append(target)
    return sorted(result, key=lambda m: (m.fatigue, m.serial))


def equipment(row, target):
    keys = [f'equip_serial_id{i+1}' for i in range(target.capacity)]
    if any(k not in row or (row[k] is not None and
                            (type(row[k]) is not int or row[k] <= 0)) for k in keys):
        raise SallyStop('未读齐刀装槽，停止刷花')
    return tuple(row[k] for k in keys)


def solo(data, team, target, threshold, *, equipped=False):
    if members(data, team) != {1: target.serial}:
        raise SallyStop('队长已更换或队员不止一振，停止刷花')
    row = jp_party._sword_map(data).get(target.serial, {})
    current = target_for(target.serial, row, threshold)
    if (not current or current.catalog != target.catalog or current.form != target.form
            or current.level < target.level or current.capacity != target.capacity):
        raise SallyStop('队长身份、锁定或伤势未通过复核，停止刷花')
    if equipped and not all(equipment(row, target)):
        raise SallyStop('刷花队长刀装未齐，停止出阵')
    return row


class SakuraWatch(jp_party.PartyWatch):
    def __init__(self, team, threshold):
        super().__init__()
        self.team, self.threshold = team, threshold

    def latest(self):
        latest = super().latest()
        if latest and jp_party.party_status(latest[1], self.team) == 3:
            snapshot = jp_party.build_team_snapshot(latest[1], self.team, now=latest[0])
            if not snapshot or not snapshot.injury_known:
                raise SallyStop('未能确认刷花队长伤势，停止行军')
            for m in snapshot.members:
                if m.injury and team_state.injury_reaches_threshold(m.injury, self.threshold):
                    raise SallyStop(f'刷花队长{m.injury}，停止行军')
        return latest


class SakuraSortie(JpSortie):
    """选队和最终出阵检查都要核对单骑身份，复用合战场原有的验伤和出阵保护。"""

    def _check_party(self, watch, team_no, latest):
        super()._check_party(watch, team_no, latest)
        row = solo(latest[1], team_no, self.target, self.threshold, equipped=True)
        if row['fatigue'] >= 100:
            raise SallyStop('出发前气力已满，未继续出阵')

    def one_round(self, team, target, threshold):
        self.target, self.threshold = target, threshold
        self._go_home()
        with SakuraWatch(team, threshold) as watch:
            self.run(chapter=1, map_no=1, team_no=team, rounds=1, party_watch=watch,
                     stop_on_fatigue=False, injury_threshold=threshold,
                     repair_on_injury='stop', auto_march=False)


def energy(nav, team, target, row):
    formation._ensure_team_tab(nav, team)
    for _ in range(3):
        im = nav.device.screenshot(force=True)
        if (im.size == (1508, 1003) and formation._label_hit(nav, im)
                and any(t == target.name and c >= .95
                        for t, c in jp_ocr.read(im.crop((125, 274, 378, 318))))):
            for text, score in jp_ocr.read(im.crop((405, 278, 506, 309))):
                match = re.fullmatch(r'(\d{1,3})/100', ''.join(text.split()))
                if score >= .95 and match:
                    value = int(match[1])
                    # 画面会补上自然恢复，名单可能仍停在上次结算值。
                    if value == row['fatigue'] or row['fatigue'] < value <= 49:
                        return value
        time.sleep(.6)
    raise SallyStop('未确认队长姓名与最新气力，停止刷花')


def _remove(nav, image, x, y):
    # 日服结成和装備页共用的白叉黑底按钮，按 1508×1003 运行帧核对。
    if image.size == (1508, 1003):
        gray = image.crop((x-10, y-10, x+11, y+11)).convert('L')
        for cy in range(8, 13):
            if (all(gray.getpixel((10+i, cy+j)) > 200
                    for i, j in ((0, 0), (-6, -6), (-6, 6), (6, -6), (6, 6)))
                    and all(gray.getpixel((10+i, cy+j)) < 80
                            for i, j in ((0, -8), (0, 8), (-8, 0), (8, 0)))):
                nav.device.click(Point(x, y+cy-10))
                time.sleep(1.3)
                return
    raise SallyStop('未确认移除按钮，已停止')


def _check_teams(data, expected):
    if presets._teams(data) != expected:
        raise SallyStop('编队发生了变化，停止刷花，请核对部队')


def without_members(data, team, *, keep_leader=False):
    party = data['party'][str(team)]
    slots = {key: entry if keep_leader and key == '1' else {'serial_id': None}
             for key, entry in party['slot'].items()}
    return dict(data, party={**data['party'], str(team): dict(party, slot=slots)})


def prepare(nav, watch, data, team, target, threshold, clear):
    preset = target.preset(team)
    expected = presets._teams(data)
    # 远征补花可能选中当前队员，先模拟撤掉队员后的名单，再核对能否选中。
    presets._plan(preset, without_members(data, team, keep_leader=True))
    equipment(jp_party._sword_map(data)[target.serial], target)
    extras = sorted(set(members(data, team)) - {1}, reverse=True)
    if extras and not clear:
        raise SallyStop('所选部队有队员，请换空队或选择允许撤下队员')
    for slot in extras:
        serial = expected[team, slot]
        row = jp_party._sword_map(data).get(serial, {})
        sid = row.get('sword_id')
        found = sword_db.find_game_sword(sid) if type(sid) is int else None
        formation._ensure_team_tab(nav, team)
        image = nav.device.screenshot(force=True)
        dy = (slot-1)*formation.FORMATION_ROW_DY
        if (not found or not formation._label_hit(nav, image)
                or not any(t == found[1]['name'] and c >= .95
                           for t, c in jp_ocr.read(image.crop((125, 274+dy, 378, 318+dy))))):
            raise SallyStop(f'未确认第{slot}位队员，已停止')
        _remove(nav, image, 1235, 230+dy)
        del expected[team, slot]
        data = presets._refresh(nav, watch)
        _check_teams(data, expected)
        members(data, team)
    presets.apply_preset(nav, watch, preset)
    expected[team, 1] = target.serial
    data = presets._refresh(nav, watch)
    _check_teams(data, expected)
    row = solo(data, team, target, threshold)
    value = energy(nav, team, target, row)
    if value > 49:
        raise SallyStop('队长气力已经超过 49，停止刷花')
    original = equipment(row, target)
    if not all(original):
        snapshot = jp_party.build_team_snapshot(data, team, now=time.time())
        if (not snapshot or len(snapshot.members) != 1
                or formation._equip_capacity(snapshot.members[0]) != target.capacity):
            raise SallyStop('未确认刀装槽数，已停止')
        formation._fill_member_equipment(nav, snapshot.members[0])
        data = presets._refresh(nav, watch)
        _check_teams(data, expected)
        row = solo(data, team, target, threshold, equipped=True)
    loaded = equipment(row, target)
    if any(a and a != b for a, b in zip(original, loaded)):
        raise SallyStop('原有刀装发生变化，停止刷花')
    return original, loaded, value


def restore(nav, watch, data, team, target, threshold, original, loaded):
    row = solo(data, team, target, threshold, equipped=True)
    if equipment(row, target) != loaded or any(a and a != b for a, b in zip(original, loaded)):
        raise SallyStop('刀装发生变化，未卸装')
    if original == loaded:
        return data
    expected = presets._teams(data)
    if energy(nav, team, target, row) != 100:
        raise SallyStop('未确认气力已满，未卸装')
    formation._open_equip_panel(nav, 1)
    for i in reversed(range(target.capacity)):
        if original[i]:
            continue
        y = formation.EQUIP_SLOT_Y0 + i*formation.EQUIP_SLOT_DY
        image = nav.device.screenshot(force=True)
        if not jp_vision.find(image, 'equip/panel') or formation._empty_slot(image, y):
            raise SallyStop('未确认待卸刀装，停止卸装')
        _remove(nav, image, 629, y-29)
        image = nav.device.screenshot(force=True)
        if not jp_vision.find(image, 'equip/panel') or not formation._empty_slot(image, y):
            raise SallyStop('未确认刀装已卸下，停止刷花')
    nav._click_near('formation/label', jp_sally.BACK_ARROW_OFFSET, '返回')
    time.sleep(1.5)
    data = presets._refresh(nav, watch)
    _check_teams(data, expected)
    if equipment(solo(data, team, target, threshold), target) != original:
        raise SallyStop('未确认原有刀装已保留，请核对装备')
    return data


def train_one(nav, watch, data, team, target, threshold, clear):
    original, loaded, value = prepare(nav, watch, data, team, target, threshold, clear)
    for lap in range(1, MAX_ROUNDS+1):
        yield f'[日服刷花] {target.zh}气力 {value}/100，第 {lap} 圈'
        nav.one_round(team, target, threshold)
        data = presets._refresh(nav, watch)
        row = solo(data, team, target, threshold, equipped=True)
        if equipment(row, target) != loaded:
            raise SallyStop('刷花途中刀装发生变化，停止出阵')
        previous, value = value, energy(nav, team, target, row)
        if value == 100:
            break
        if value <= previous:
            raise SallyStop(f'{target.zh}回城后气力没有增加，停止刷花')
    else:
        raise SallyStop(f'已达 {MAX_ROUNDS} 圈，气力仍未满，停止刷花')
    data = restore(nav, watch, data, team, target, threshold, original, loaded)
    return data


def train(nav, watch, team, count, threshold, action):
    completed = set()
    data = presets._refresh(nav, watch)
    if action != 'preview':
        from .jp_expedition_sakura import guard_team
        guard_team(data, team)
    while len(completed) < count:
        pool = candidates(data, team, threshold, completed)
        if not pool:
            yield f'[日服刷花] 没有更多符合条件的刀剑，已刷满 {len(completed)} 振'
            return
        if action == 'preview':
            names = '、'.join(f'{t.zh}（等级 {t.level}，气力 {t.fatigue}）'
                             for t in pool[:min(count, 10)])
            yield (f'[日服刷花] 第{team}部队当前 {len(members(data, team))} 振，'
                   f'可选 {len(pool)} 振。名单前 {min(count, 10, len(pool))} 振：{names}。'
                   '气力以编队画面为准，未换人、未出阵')
            return
        target = pool[0]
        yield f'[日服刷花] 第{team}部队准备换入{target.zh}（等级 {target.level}）'
        data = yield from train_one(nav, watch, data, team, target, threshold, action == 'clear')
        completed.add(target.serial)
        yield f'[日服刷花] {target.zh}气力 100/100，已核对刀装，完成 {len(completed)}/{count} 振'


def run_script(config_path=None, params=None):
    params = params or {}
    action = params.get('action', 'preview')
    threshold = params.get('repair_threshold', 'light')
    team = str(params.get('team_no', '3'))
    count = str(params.get('sword_count', 1))
    if (action not in ('preview', 'run', 'clear') or threshold not in ('light', 'medium', 'heavy')
            or not re.fullmatch('[1-5]', team) or not re.fullmatch('[1-9][0-9]{0,2}|1000', count)):
        raise FlowAborted('日服刷花参数无效，请核对方式、部队、伤势条件和振数')
    try:
        yield '[日服刷花] 核对刀帐与编队'
        with jp_game_device.JpGameDevice(jp_browser.JpBrowser()) as device:
            nav = SakuraSortie(device, params={'auto_march': False, 'auto_equip': True})
            if action != 'preview' and nav._preflight():
                raise SallyStop('缺少日服刷花所需的画面素材，未换人')
            with jp_party.PartyWatch(formation_only=True) as watch:
                yield from train(nav, watch, int(team), int(count), threshold, action)
    except (jp_party.PartyWatchError, jp_vision.TemplateNotFound, SallyStop,
            jp_browser.BrowserError, OSError, ValueError) as exc:
        raise FlowAborted(f'日服刷花未完成：{exc}') from exc

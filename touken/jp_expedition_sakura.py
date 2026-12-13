"""日服派遣前单骑补花。按原队实例逐位还原，不占游戏的部队记录。"""
from dataclasses import replace
import json
import time

from . import jp_party, jp_sakura as sakura, jp_formation_preset as presets, jp_vision, sword_db
from .jp_sally import SallyStop
from .runtime_paths import JP_DATA_DIR


GEAR = ('equip_serial_id1', 'equip_serial_id2', 'equip_serial_id3', 'equip_serial_id4',
        'horse_serial_id', 'item_id', 'artifact_serial_id1', 'artifact_serial_id2')


def _path(team):
    return JP_DATA_DIR / 'state' / f'expedition_sakura_{team}.json'


def _save(team, record):
    path = _path(team)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix('.tmp')
    tmp.write_text(json.dumps(record), encoding='utf8')
    tmp.replace(path)


def pending(team):
    path = _path(team)
    try:
        record = json.loads(path.read_text(encoding='utf8'))
    except FileNotFoundError:
        return {}
    except (OSError, ValueError) as exc:
        raise SallyStop('日服远征补花记录读取失败，请核对原队') from exc
    if not isinstance(record, dict) or (record and (
            '1' not in record or any(k not in tuple('123456') or not isinstance(v, dict)
            or not isinstance(v.get('id'), str) or not isinstance(v.get('gear'), list)
            or len(v['gear']) != len(GEAR) for k, v in record.items()))):
        raise SallyStop('日服远征补花记录不完整，请核对原队')
    return record


def _lineup(record):
    return {int(k): v['id'] for k, v in record.items()}


def partial(record, current):
    """只认逆序撤员、单骑、顺序还原这几种中间状态。"""
    original = _lineup(record)
    if current == original or not current:
        return False
    if len(current) == 1:
        return current.get(1) in original.values()
    return current == dict(sorted(original.items())[:len(current)])


def guard_team(data, team):
    record = pending(team)
    if not record:
        return
    if partial(record, sakura.members(data, team)):
        raise SallyStop('远征补花队伍尚未恢复，请先在日服远征开启派遣前补花或手动恢复')
    try:
        _save(team, {})
    except OSError as exc:
        raise SallyStop('无法更新远征补花记录') from exc


def _gear(row):
    if any(k not in row for k in GEAR):
        raise SallyStop('远征队装备资料未读齐，停止补花')
    return [row[k] for k in GEAR]


def snapshot(data, team):
    roster = jp_party._sword_map(data)
    slots = sakura.members(data, team)
    if 1 not in slots:
        raise SallyStop('远征队缺少队长，未派遣')
    return {str(slot): {'id': serial, 'gear': _gear(roster.get(serial, {}))}
            for slot, serial in slots.items()}


def _preset(data, team, record):
    roster = jp_party._sword_map(data)
    slots = {}
    for key, member in record.items():
        serial = member['id']
        row = roster.get(serial, {})
        sid = row.get('sword_id')
        identity = sword_db.find_game_sword(sid) if type(sid) is int else None
        if not identity or str(row.get('serial_id')) != serial:
            raise SallyStop('未能确认原队成员，停止远征补花')
        slots[key] = dict(observation_id='jp:' + serial,
                          sword_catalog_id=identity[0], form_status=identity[2])
    return dict(target_team=team, slots=slots)


def _targets(data, team):
    snapshot = jp_party.build_team_snapshot(data, team)
    if not snapshot or not snapshot.injury_known or any(m.injury == '重伤' for m in snapshot.members):
        raise SallyStop('远征队有重伤或伤势不明，未补花、未派遣')
    roster = jp_party._sword_map(data)
    targets = []
    for serial in sakura.members(data, team).values():
        row = roster[serial]
        if type(row.get('fatigue')) is not int or not 0 <= row['fatigue'] <= 100:
            raise SallyStop('远征队气力不明，未派遣')
        target = sakura.target_for(serial, row, 'light')
        if target and target.fatigue <= 49:
            targets.append(target)
    return sorted(targets, key=lambda t: t.fatigue)


def _restore(nav, watch, data, team, record):
    current = sakura.members(data, team)
    if current != _lineup(record):
        if not partial(record, current):
            raise SallyStop('远征队编制已变化，未覆盖当前编队，停止派遣')
        presets.apply_preset(nav, watch, _preset(data, team, record))
        data = presets._refresh(nav, watch)
    if snapshot(data, team) != record:
        raise SallyStop('远征队成员或装备未恢复，请核对后再派遣')
    _save(team, {})
    return data


def prepare(nav, watch, team, enabled):
    data = presets._refresh(nav, watch)
    saved = pending(team)
    if saved:
        current = sakura.members(data, team)
        if partial(saved, current):
            if not enabled:
                raise SallyStop('远征补花中断，队伍尚未还原。请开启派遣前补花或手动恢复')
            yield f'[远征补花] 先恢复第{team}部队'
            data = _restore(nav, watch, data, team, saved)
        else:
            yield '[远征补花] 队伍已恢复或已重新编成，以当前编队为准'
            _save(team, {})
    record = snapshot(data, team)
    targets = _targets(data, team) if enabled else []
    if not targets:
        yield f'[远征补花] 第{team}部队无需补花'
        return record
    if nav._preflight():
        raise SallyStop('刷花画面素材不全，未更改原队')
    # 模拟空队，提前确认所有原队员都能从名单中独立辨认。
    presets._plan(_preset(data, team, record), sakura.without_members(data, team))
    _save(team, record)
    try:
        for target in targets:
            row = jp_party._sword_map(data).get(target.serial, {})
            current = sakura.target_for(target.serial, row, 'light')
            if not current or replace(current, fatigue=target.fatigue) != target:
                raise SallyStop('待补花成员状态变化，停止派遣')
            if current.fatigue > 49:
                yield f'[远征补花] {target.zh}气力已到 {current.fatigue}，跳过'
                continue
            target = current
            yield f'[远征补花] 第{team}部队，{target.zh}单骑补花'
            data = yield from sakura.train_one(nav, watch, data, team, target, 'light', True)
    except (SallyStop, jp_party.PartyWatchError, jp_vision.TemplateNotFound, OSError, ValueError):
        # 行军中和弹窗前不做任何导航，留待下次恢复。
        if nav.classify(nav.device.screenshot(force=True)) in ('formation', 'home'):
            _restore(nav, watch, presets._refresh(nav, watch), team, record)
        raise
    _restore(nav, watch, data, team, record)
    yield f'[远征补花] 第{team}部队已恢复，原队成员、位置和装备核对完毕'
    return record


def before_dispatch(host, team, enabled):
    if type(enabled) is not bool:
        raise SallyStop('派遣前补花开关无效，未派遣')
    host.sakura_expected = None
    if not enabled and not pending(team):
        return
    try:
        nav = sakura.SakuraSortie(host.device, params={'auto_march': False, 'auto_equip': True})
        nav.expedition_sakura_team = team
        with jp_party.PartyWatch(formation_only=True) as watch:
            record = yield from prepare(nav, watch, team, enabled)
        nav._go_home()
        host.sakura_expected = (team, record, time.time())
    except (jp_party.PartyWatchError, jp_vision.TemplateNotFound, OSError, ValueError) as exc:
        raise SallyStop(f'远征补花未完成，未派遣：{exc}') from exc

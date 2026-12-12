"""日服预设换人。只用本次结成页的完整名单，逐格回读全部队伍。"""
from __future__ import annotations

from collections import defaultdict
import hashlib
import json
import time

from . import custom_formations, jp_browser, jp_formation, jp_game_device, jp_party
from . import jp_vision, sword_db
from .flow_control import FlowAborted
from .jp_sally import SallyStop
from .jp_sortie import JpSortie
from .sword_identity import distinguishable, visible_identity


def selection_key(preset):
    """预设编号可复用，选择时绑定当时的内容。"""
    raw = json.dumps(preset, sort_keys=True, separators=(',', ':')).encode()
    return f"{preset['id']}-{hashlib.sha256(raw).hexdigest()[:20]}"


def _teams(payload):
    assignments = {}
    party = payload.get('party')
    if not isinstance(party, dict) or not party:
        raise SallyStop('没有读到日服部队')
    for key, team in party.items():
        if key not in ('1', '2', '3', '4', '5') or not isinstance(team, dict):
            raise SallyStop('部队信息不完整')
        slots = team.get('slot')
        if not isinstance(slots, dict):
            if team.get('status') == 0:
                continue
            raise SallyStop('部队成员信息不完整')
        for slot, entry in slots.items():
            if slot not in ('1', '2', '3', '4', '5', '6') or not isinstance(entry, dict):
                raise SallyStop('部队位置不明确')
            serial = entry.get('serial_id')
            if serial is None:
                continue
            if str(serial) in assignments.values():
                raise SallyStop('当前编队中同一振重复出现')
            assignments[int(key), int(slot)] = str(serial)
    return assignments


def _plan(preset, payload):
    team = preset['target_team']
    if jp_party.party_status(payload, team) != 1:
        raise SallyStop(f'第{team}部队未确认待命，不能套用预设')
    current = _teams(payload)
    roster = jp_party._sword_map(payload)
    raw = payload.get('sword') or {}
    if not isinstance(raw, dict) or len(roster) != len(raw.get('sword', raw)):
        raise SallyStop('所持名单不完整，无法排除重名')
    identities = {}
    for serial, member in roster.items():
        sid = member.get('sword_id')
        identity = sword_db.find_game_sword(sid) if type(sid) is int else None
        if not identity:
            raise SallyStop('有刀剑未能确认名字，无法排除重名')
        identities[serial] = identity
    if not set(current.values()) <= identities.keys():
        raise SallyStop('所持名单和当前部队不一致')
    # 日服入替列表没有普通/极筛选保证，所有同名刀都要比较。
    by_name = defaultdict(dict)
    for serial, identity in identities.items():
        by_name[identity[1]['name']][serial] = visible_identity(roster[serial], identity)
    changes = []
    desired = set()
    for key, saved in sorted(preset['slots'].items()):
        oid = saved.get('observation_id')
        if not isinstance(oid, str) or not oid.startswith('jp:') or oid[3:] not in roster:
            raise SallyStop(f'{key}号位没找到指定的日服刀剑，请重新选择')
        serial = oid[3:]
        catalog, info, form = identities[serial]
        name = info['name']
        if (saved.get('sword_catalog_id') != catalog or saved.get('form_status') != form
                or catalog in desired):
            raise SallyStop(f'{key}号位身份、形态不符或重复指定，请重新选择')
        desired.add(catalog)
        if current.get((team, int(key))) == serial:
            continue
        if serial in current.values():
            raise SallyStop(f'{name}已在其他位置，不自动调位或拆队')
        candidates = by_name[name]
        target = candidates[serial]
        if len(candidates) > 1:
            ambiguous = sum(not distinguishable(target, other, jp_formation.PICKER_FIELDS)
                            for other in candidates.values())
            if ambiguous > 1 or target['level'] is None or target['tou_level'] is None:
                summary = jp_formation.describe_identity(target)
                raise SallyStop(f'第{team}部队{key}号位的{name}（{summary}）有同名刀无法区分，'
                                '请在游戏中确认并手动放到该位置，再重新套用预设')
        changes.append((int(key), serial, name, target))
    return current, changes


def _refresh(nav, watch):
    nav._go_home()
    started = time.time()
    nav._navigate(jp_formation.FORMATION_ROUTE, frozenset({'formation'}), '前往结成')
    latest = nav._await_party_data(watch, after=started)
    if not latest:
        raise SallyStop('未读到本次结成的名单，已停止，请确认当前部队')
    return latest[1]


def apply_preset(nav, watch, preset):
    team = preset['target_team']
    current, changes = _plan(preset, _refresh(nav, watch))
    while changes:
        slot, serial, name, target = changes[0]
        nav.log(f'[日服编队] 第{team}部队{slot}号位换入{name}')
        jp_formation._ensure_team_tab(nav, team)
        jp_formation._open_picker(nav, slot)
        try:
            jp_formation._picker_pick(nav, name, verify_row=True, target=target)
        except SallyStop as exc:
            raise SallyStop(f'第{team}部队{slot}号位的{name}（{jp_formation.describe_identity(target)}）'
                            f'未确认。{exc}。请核对游戏中的成员后再试') from exc
        expected = {**current, (team, slot): serial}
        fresh = _refresh(nav, watch)
        if _teams(fresh) != expected:
            raise SallyStop('换人后部队与预期不符，已停止，请检查游戏里的部队')
        current, changes = _plan(preset, fresh)
    nav._go_home()
    nav.log(f'[日服编队] 第{team}部队的指定成员已全部核对，装备保持原样')


def run_script(config_path=None, params=None):
    key = (params or {}).get('preset_id')
    preset = next((p for p in custom_formations.load_formations('jp')
                   if p.get('id') and selection_key(p) == key), None)
    if not preset:
        raise FlowAborted('未选择日服预设或内容已变化，请重新选择')
    error = custom_formations.validate_formation(preset)
    if error or not preset['slots']:
        raise FlowAborted(error or '预设没有指定成员')
    try:
        with jp_game_device.JpGameDevice(jp_browser.JpBrowser()) as device:
            with jp_party.PartyWatch(formation_only=True) as watch:
                apply_preset(JpSortie(device), watch, preset)
    except (jp_party.PartyWatchError, jp_vision.TemplateNotFound, SallyStop) as exc:
        raise FlowAborted(f'{exc}；已完成的换人会保留') from exc
    yield from ()

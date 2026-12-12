"""Client identity evidence for the visible sword selection list."""
import subprocess

from . import youzu_log, sword_db
from .sword_identity import visible_identity, distinguishable
from .game_state import FACT_MAX_AGE, party_home, read_events, successful_body, sword_facts


def protected_formation_blocker(events, team, mutable_slots, serial, catalog_id, now):
    """A partial formation must not pull members out of protected positions."""
    home = party_home(events, team, now=now)
    if home is not True:
        return "部队不在本丸" if home is False else "未确认部队在本丸"
    if serial is None:
        return "未确认推荐刀剑的具体一振"
    facts = sword_facts(events)
    parties, slot_times = facts["parties"], facts["slot_times"]
    if str(team) not in parties or any(
            any(not 0 <= now - slot_times[number].get(str(slot), 0) <= FACT_MAX_AGE
                for slot in range(1, 7))
            for number in parties):
        return "未读齐当前编队，无法确认换队长会影响哪些位置"
    for number, members in parties.items():
        for slot, member in members.items():
            if not member or str(member) == "0" or (number == str(team) and slot in mutable_slots):
                continue
            if str(member) == str(serial):
                return f"推荐刀剑已在部队{number}的{slot}号位"
            if number == str(team):
                row = facts["swords"].get(str(member), {})
                found = sword_db.find_game_sword(youzu_log._int(row.get("sword_id")))
                if not found:
                    return f"没认出部队{number}的{slot}号位，无法核对同名刀"
                if found[0] == catalog_id:
                    return f"部队{number}的{slot}号位已有同名刀"
    return None


def client_events(device):
    """Pull observations only; never click or update the roster."""
    try:
        return read_events(device.adb_path, device.adb_address)
    except (OSError, ValueError, RuntimeError, subprocess.TimeoutExpired):
        return []


def team_cleared(events, team, after):
    """第一部队解散保留队长；其余位置必须明确为空。"""
    for event in reversed(events):
        body = successful_body(event)
        if not body or (youzu_log._event_epoch(event) or 0) < after:
            continue
        endpoint = event.get('endpoint')
        if endpoint not in ('/party/dissolution', '/party/list', '/party/setsword'):
            continue
        parties = body if endpoint == '/party/setsword' else body.get('party')
        party = parties.get(str(team)) if isinstance(parties, dict) else None
        if not isinstance(party, dict):
            continue
        slots = party.get('slot')
        if not isinstance(slots, dict):
            return False
        if team == 1 and not (isinstance(slots.get('1'), dict)
                              and 'serial_id' in slots['1']):
            return False
        return all(isinstance(slots.get(str(slot)), dict)
                   and 'serial_id' in slots[str(slot)]
                   and slots[str(slot)]['serial_id'] is None
                   for slot in range(2 if team == 1 else 1, 7))
    return False


def identity_target(events, serial, after):
    for event in reversed(events):
        body = successful_body(event)
        if (not body or event.get('endpoint') != '/party/list'
                or (youzu_log._event_epoch(event) or 0) < after):
            continue
        row = (body.get('sword') or {}).get(str(serial))
        if not isinstance(row, dict):
            return None
        found = sword_db.find_game_sword(youzu_log._int(row.get('sword_id')))
        if not found:
            return None
        return visible_identity(row, found, parse=youzu_log._int)
    return None


def selected_serial(events, team, slot, after):
    for event in reversed(events):
        body = successful_body(event)
        if not body or (youzu_log._event_epoch(event) or 0) < after:
            continue
        if event.get('endpoint') not in ('/party/setsword', '/party/list', '/party/dissolution'):
            continue
        parties = body if event.get('endpoint') == '/party/setsword' else body.get('party')
        party = parties.get(str(team)) if isinstance(parties, dict) else None
        member = ((party.get('slot') or {}).get(str(slot))
                  if isinstance(party, dict) else None)
        if isinstance(member, dict):
            return youzu_log._int(member.get('serial_id'), None)
        if isinstance(party, dict):
            return None
    return None


def identity_unique(events, serial, after):
    """Client roster proves uniqueness within the confirmed type/form filter."""
    target = identity_target(events, serial, after)
    if not target:
        return False
    for event in reversed(events):
        body = successful_body(event)
        if (not body or event.get('endpoint') != '/party/list'
                or (youzu_log._event_epoch(event) or 0) < after):
            continue
        swords = body.get('sword')
        if not isinstance(swords, dict) or str(serial) not in swords:
            return False
        for sid in swords:
            if str(sid) == str(serial):
                continue
            other = identity_target([event], sid, after)
            if not other:
                return False
            if (other['sword_catalog_id'], other['form']) != (target['sword_catalog_id'], target['form']):
                continue
            if not distinguishable(target, other):
                return False
        return True
    return False


def formation_snapshot(events, now):
    """仅用最近的完整编队，合并随后确认的换人结果。"""
    from .formation_plan import Conflict
    facts = sword_facts(events)
    current, ready = {}, set()
    for key, members in facts["parties"].items():
        team = int(key)
        if party_home(events, team, now=now) is True:
            ready.add(team)
        for index in range(1, 7):
            slot = str(index)
            if slot not in members or not 0 <= now - facts["slot_times"][key][slot] <= 300:
                raise Conflict(f"未读齐第{team}部队当前成员，请重新进入编队")
            value = members[slot]
            if value not in (None, 0, "0"):
                current[team, index] = str(value)
    return current, ready


def formation_moves(events, now, team, slots, allow, reserved):
    from .formation_plan import Conflict, plan_moves
    current, ready = formation_snapshot(events, now)
    desired = {}
    for key, entry in slots.items():
        serial = str(entry.get("observation_id") or "").removeprefix("youzu:")
        desired[int(key)] = serial
        if current.get((team, int(key))) == serial:
            continue
        target = identity_target(events, serial, now - 300)
        if (not target or target["sword_catalog_id"] != entry.get("sword_catalog_id")
                or target["level"] is None or target["tou_level"] is None
                or not identity_unique(events, serial, now - 300)):
            raise Conflict(f"第{team}部队{key}号位身份不明确，请先在游戏里放好这一振")
    return current, plan_moves(current, team, desired, ready, allow=allow, reserved=reserved)

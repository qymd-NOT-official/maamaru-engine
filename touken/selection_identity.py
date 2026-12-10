"""Client identity evidence for the visible sword selection list."""
import subprocess

from . import youzu_log, sword_db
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
        # The screen includes equipment bonuses. Unknown bonuses must never be
        # compared to raw base values. Levels remain usable on equipped swords.
        geared = any(row.get(key) for key in ('equip_serial_id1', 'equip_serial_id2',
                     'equip_serial_id3', 'horse_serial_id', 'artifact_serial_id1',
                     'artifact_serial_id2'))
        artifact = any(row.get(key) for key in ('artifact_serial_id1', 'artifact_serial_id2'))
        return {'sword_catalog_id': found[0], 'form': found[2],
                'level': youzu_log._int(row.get('level'), None),
                'tou_level': youzu_log._int(row.get('ranbu_level'), None),
                'survival_max': None if artifact else youzu_log._int(row.get('hp_max'), None),
                'recon': None if geared else youzu_log._int(row.get('scout'), None)}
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
            # Missing values cannot exclude a same-name copy.
            if not any(target.get(key) is not None and other.get(key) is not None
                       and target[key] != other[key]
                       for key in ('level', 'tou_level', 'survival_max', 'recon')):
                return False
        return True
    return False

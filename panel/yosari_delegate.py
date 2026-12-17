"""One-off Yosari team selection for CN commissions."""
from uuid import uuid4

from touken import sword_archive, sword_db, training_history, youzu_log
from touken.client_equipment import EQUIPMENT_NAMES
from touken.expedition_sakura import fresh_body_stream
from touken.flow_control import FlowAborted
from touken.team_state import injury_reaches_threshold

from . import activity_automation as loan, formation_preview, scheduler
from .activity_automation import _number
from .event_briefing_api import _slot_entry


def blocked(body, team, settings, blacklist):
    if str(team) not in (body.get("party") or {}):
        return None
    if not loan._at_home(body, team):
        return "原队不在本丸"
    lineup = loan._lineup(body, team)
    if not lineup:
        return None
    for serial in lineup.values():
        row = body.get("sword", {}).get(serial, {})
        hp, maximum = _number(row.get("hp")), _number(row.get("hp_max"))
        if not maximum or not hp:
            continue
        injury = youzu_log.injury_tier(hp, maximum)
        name = youzu_log._sword_name(row.get("sword_id"), sword_db)
        if injury and injury_reaches_threshold(injury, settings.get("repair_threshold", "light")):
            if injury == "重伤" or settings.get("repair_on_injury") == "stop" or (
                    name and name.removesuffix("·极") in blacklist):
                return f"{name}{injury}，达到停止条件"
    return None


def choose(body, settings, blacklist, managed, history, archive):
    team = int(settings.get("team_no", 3))
    excluded = set(managed) | set(settings.get("delegate_reserved", [])) | {team}
    teams = {key: {"home": loan._at_home(body, key), "slots": loan._lineup(body, key)}
             for key in body.get("party", {})}
    if not teams or any(not t["slots"] for t in teams.values()):
        return None
    swords = body.get("sword") or {}
    troops = {}
    for item in (body.get("equip") or {}).values():
        kind, name = EQUIPMENT_NAMES.get(_number(item.get("equip_id")), (None, None))
        if kind == "troop" and _number(item.get("soldier")):
            troops[_number(item.get("serial_id"))] = name
    decisions = []
    formation_preview.simulate([{"type": "yosari", "params": settings}],
        {"swords": swords, "formation": {"teams": teams}}, troops, hyakki=False,
        blacklist=blacklist, managed=excluded, history=history, decisions=decisions)
    if not decisions:
        return None
    choice = decisions[0]
    team = choice["team"]
    before = teams[str(team)]["slots"]
    after = dict(zip("123456", choice["after"]))
    if team in excluded or len(set(after.values())) != 6 or choice["trial"]:
        return None
    entries = {str(e.get("serial_id")): e for e in archive.get("entries", [])}
    original, changes = {}, {}
    for slot, serial in after.items():
        if serial == before[slot]:
            continue
        for target, sid in ((changes, serial), (original, before[slot])):
            entry = entries.get(sid, {})
            row = swords.get(sid, {})
            found = sword_db.find_game_sword(_number(row.get("sword_id")))
            if (not found or found[0] != entry.get("sword_catalog_id")
                    or found[2] != entry.get("form_status")
                    or entry.get("observation_id") != f"youzu:{sid}"
                    or str(row.get("status")) != "0"):
                return None
            target[slot] = _slot_entry({**entry, "level": _number(row.get("level"))})
    return dict(team=team, before=before, after=after, changes=changes, original=original,
                mode="异去", restore=True, decision_id=uuid4().hex, reason=choice["reason"])


def run(agent, path, settings, dispatch):
    requested = int(settings.get("team_no", 3))
    pending = loan._pending()
    if pending and pending.get("mode") == "异去":
        agent._activity_loan = pending["decision_id"]
        if not (yield from loan.recover_current(agent)):
            raise FlowAborted("未确认上次异去借队已归还")
    body = yield from fresh_body_stream(agent, requested)
    blacklist = agent.config.get("repair", {}).get("blacklist", ())
    reason = blocked(body, requested, settings, blacklist) if body else None
    if not reason:
        yield from dispatch(agent, path, settings)
        return
    if pending and pending.get("mode") != "异去":
        raise FlowAborted("还有活动编队待归还，暂不借队")
    plan = choose(body, settings, blacklist, scheduler.managed_teams(),
                  training_history.recent(), sword_archive.get_sword_archive())
    if not plan:
        raise FlowAborted(f"部队{requested}受阻：{reason}，没有合适的替补队，停止异去")
    yield f"[异去] 部队{requested}受阻：{reason}。{plan['reason']}"
    alternate = {**settings, "team_no": plan["team"], "auto_equip": False,
                 "rotate_captain": False, "auto_refill": False, "repair_on_injury": "stop",
                 "stop_on_fatigue": True}

    def sortie(script, host, params, config_path):
        return dispatch(host, config_path, params)
    yield from loan.execute_lineup(agent, plan, sortie, "yosari", alternate, path)

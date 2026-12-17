"""Choose an open activity, apply a verified party, and run its existing workflow step."""
from __future__ import annotations

import json
import time
from uuid import uuid4

from touken import advisor, custom_formations, event_briefing, sword_archive, sword_db
from touken.expedition_sakura import fresh_body_stream
from touken.flow_control import FlowAborted
from touken.game_state import available_events, team_snapshot
from touken.runtime_paths import STATE_DIR, STATUS_DIR

from . import scheduled_gameplay
from .event_briefing_api import _resolve_candidate, _slot_entry, archive_to_roster

NODE = "auto_activity"
# Keep the starter round, route and cost explicit for each supported activity.
PROFILES = {
    "hyakki": ("hyakki-low-c", 1, {"route": "低", "enemy": "丙", "runs": 1,
                                   "auto_refill": False, "stop_on_fatigue": True,
                                   "rotate_captain": False}),
    "edocastle": ("edocastle", None, {"runs": 1, "use_koban_refill": False}),
}
_PENDING = STATE_DIR / "auto_activity_restore.json"
_PREFIX = "[自动活动]"
_SKIP = f"{_PREFIX} ⏭ "


def _select_activity(load_calendar):
    calendar, _ = load_calendar()
    cards = advisor.load_event_cards(STATUS_DIR)
    announcements = calendar.get("announcements", [])
    now = time.time()
    opened = [script for script in PROFILES
              if scheduled_gameplay.event_window(script, cards, announcements, now)]
    if len(opened) != 1:
        return None
    script = opened[0]
    window = scheduled_gameplay.event_window(script, cards, announcements, now)
    return script, window["event_key"]


def _lineup(body, team):
    party = (body.get("party") or {}).get(str(team), {})
    slots = party.get("slot")
    if not isinstance(slots, dict) or set(slots) != set("123456"):
        return None
    if any(not isinstance(row, dict) or "serial_id" not in row for row in slots.values()):
        return None
    return {key: str(row["serial_id"]) if row["serial_id"] and str(row["serial_id"]) != "0"
            else None for key, row in slots.items()}


def _at_home(body, team):
    return str((body.get("party") or {}).get(str(team), {}).get("status")) == "1"


def _other_members(parties, team):
    return {serial for number, slots in parties.items() if number != str(team)
            for serial in slots.values() if serial}


def _number(value, default=0):
    if type(value) is int or (isinstance(value, str) and value.isascii() and value.isdecimal()):
        return int(value)
    return default


def _fit(row, minimum):
    hp = _number(row.get("hp"))
    return (hp > 0 and hp == _number(row.get("hp_max"))
            and _number(row.get("level")) >= minimum and _number(row.get("fatigue")) >= 20)


def _eligible(entry, live, occupied, minimum):
    serial = str(entry.get("serial_id"))
    row = live.get(serial, {})
    if (serial in occupied or str(row.get("status")) != "0" or not _fit(row, minimum)
            or entry.get("form_status") not in ("normal", "kiwame")):
        return False
    identity = sword_db.find_game_sword(_number(row.get("sword_id")))
    return bool(identity and identity[0] == entry.get("sword_catalog_id")
                and identity[2] == entry.get("form_status")
                and (identity[1].get("name_zh") or identity[1].get("name")) == entry.get("name_zh"))


def _recommend(event, eligible):
    return event_briefing.build_briefing(
        event, archive_to_roster({"entries": eligible}))["formation"]["candidates"]


def estimate_hyakki(swords, teams):
    guide, team, _ = PROFILES["hyakki"]
    event = next(e for e in event_briefing.load_guide()["entries"] if e["id"] == guide)
    occupied = {str(s) for s in _other_members({k: v["slots"] for k, v in teams.items()}, team)}
    entries = []
    # Availability is only known at execution. Never apply a preview as a plan.
    for serial, row in swords.items():
        if serial in occupied or not _fit(row, event.get("recommended_level") or 1):
            continue
        found = sword_db.find_game_sword(_number(row.get("sword_id")))
        if found:
            catalog, info, form = found
            entries.append({"serial_id": serial, "name_zh": info.get("name_zh") or info["name"],
                            "sword_type": sword_archive._catalog_type(catalog), "level": int(row["level"]),
                            "fatigue": int(row["fatigue"]), "form_status": form})
    candidates = _recommend(event, entries)
    if len(candidates) != 6:
        return
    serials = []
    for candidate in candidates:
        entry, reason = _resolve_candidate(candidate, entries)
        if reason:
            return
        serials.append(entry["serial_id"])
    missing = missing_troops(swords, serials)
    if missing:
        return f"百鬼夜行预计编队中{'、'.join(missing)}刀装未满"


def troop_capacity(info, form):
    if form == "kiwame" and info.get("type") == "短刀":
        return 2
    return _number(info.get("slots"))


def missing_troops(swords, serials):
    """Check only real slots. Missing fields are unknown, not empty."""
    missing = []
    for serial in serials:
        row = swords.get(str(serial), {})
        found = sword_db.find_game_sword(_number(row.get("sword_id")))
        if not found:
            continue
        _, info, form = found
        capacity = troop_capacity(info, form)
        if any(row.get(f"equip_serial_id{i}", "unknown") in (None, 0, "0")
               for i in range(1, capacity + 1)):
            missing.append(info.get("name_zh") or info["name"])
    return missing


def _plan(body, team, event, archive, restore):
    if not _at_home(body, team):
        return None, "目标部队不在本丸"
    parties = {number: _lineup(body, number) for number in (body.get("party") or {})}
    current = parties.get(str(team))
    if not current or any(slots is None for slots in parties.values()):
        return None, "游戏里有部队名单未读齐"
    if restore and any(serial is None for serial in current.values()):
        return None, "目标部队有空位，暂时无法保证还原这些空位"
    if not archive.get("done"):
        return None, "还没有完整刀帐"
    entries = archive.get("entries") or []
    by_serial = {str(entry.get("serial_id")): entry for entry in entries}
    live = body.get("sword") or {}
    occupied = _other_members(parties, team)
    minimum = event.get("recommended_level") or 1
    eligible = [{**entry, "level": _number(live[serial]["level"]), "fatigue": _number(live[serial]["fatigue"])}
                for serial, entry in by_serial.items() if _eligible(entry, live, occupied, minimum)]
    recommendations = _recommend(event, eligible)
    if len(recommendations) != 6:
        return None, "凑不齐符合当前活动条件的六振刀"
    chosen = {}
    for candidate in recommendations:
        entry, reason = _resolve_candidate(candidate, entries)
        if reason or not _eligible(entry, live, occupied, minimum):
            return None, reason or "推荐刀剑的当前状态未确认"
        serial = str(entry["serial_id"])
        if _number(live[serial]["level"]) != candidate["level"] or serial in chosen:
            return None, "推荐刀剑没能逐振对上"
        chosen[serial] = entry
    target = {key: serial for key, serial in current.items() if serial in chosen}
    free_slots = sorted(set(current) - target.keys())
    new_members = [serial for serial in chosen if serial not in target.values()]
    target.update(zip(free_slots, new_members))
    # Only fill changed slots. Members already selected stay at their original positions.
    changes = {key: _slot_entry(chosen[serial]) for key, serial in target.items()
               if serial != current[key]}
    if restore and any(by_serial.get(current[key], {}).get("observation_id") != f"youzu:{current[key]}"
                       for key in changes):
        return None, "有要替换的位置没能核对原刀剑"
    original = {key: _slot_entry(by_serial[current[key]]) for key in changes
                if restore}
    return {"team": team, "before": current, "after": target,
            "changes": changes, "original": original}, None


def _save_pending(record):
    _PENDING.parent.mkdir(parents=True, exist_ok=True)
    temporary = _PENDING.with_suffix(".tmp")
    temporary.write_text(json.dumps(record, ensure_ascii=False), encoding="utf-8")
    temporary.replace(_PENDING)


def _pending():
    try:
        data = json.loads(_PENDING.read_text(encoding="utf-8"))
        return data if data.get("status") == "pending" else None
    except (OSError, ValueError, AttributeError):
        return None


def _record(team, name, slots):
    return {"id": uuid4().hex, "target_team": team, "name": name, "slots": slots}


def _decision(agent, plan, status, reason):
    record = getattr(agent, "record_event", None)
    if callable(record):
        try:
            record("formation.decision", status=status, reason=reason,
                   decision_id=plan.get("decision_id"), mode=plan.get("mode"),
                   team=plan["team"], before=[plan["before"][k] for k in "123456"],
                   after=[plan["after"][k] for k in "123456"],
                   restore=plan.get("restore", True), cost=plan.get("cost"))
        except Exception:
            pass


def _verify(agent, team, expected):
    observed = team_snapshot(available_events(agent.device), team)
    if observed is None:
        return False
    slots = {str(i): None for i in range(1, 7)}
    slots.update({str(member.slot): member.serial_id for member in observed.members})
    return slots == expected


def _restore(agent, plan):
    team = plan["team"]
    body = yield from fresh_body_stream(agent, team)
    if not body:
        return False
    parties = {number: _lineup(body, number) for number in (body.get("party") or {})}
    current = parties.get(str(team))
    if current is None or any(slots is None for slots in parties.values()):
        return False
    needed = {plan["before"][key] for key in plan["original"] if current[key] != plan["before"][key]}
    if (not _at_home(body, team) or needed & _other_members(parties, team)
            or any(value not in (plan["before"][key], plan["after"][key])
                   for key, value in current.items())):
        _save_pending({**plan, "status": "taken_over"})
        _decision(agent, plan, "taken_over", "部队已另有安排，保留现状")
        yield f"{_PREFIX} 部队已另有安排，保留游戏里的现状"
        return True
    slots = {key: sword for key, sword in plan["original"].items()
             if current[key] != plan["before"][key]}
    if slots and not (yield from custom_formations.apply_formation_preset_stream(
            agent, _record(team, "还原活动部队", slots), preserve_unselected=True)):
        return False
    if slots and not _verify(agent, team, plan["before"]):
        return False
    _save_pending({**plan, "status": "restored"})
    _decision(agent, plan, "restored", "原阵容已核对")
    yield f"{_PREFIX} 已还原部队{team}的原阵容"
    return True


def _return_and_restore(agent, pending):
    yield from agent.navigate_to_stream("本丸")
    if agent.current_location != "本丸":
        return False
    return (yield from _restore(agent, pending))


def recover_current(agent):
    """Only clean up this step's loan after the workflow confirmed a safe return."""
    token = getattr(agent, "_activity_loan", None)
    if not token:
        return True
    plan = _pending()
    if not plan or plan.get("decision_id") != token:
        return False
    try:
        if not (yield from _restore(agent, plan)):
            _decision(agent, plan, "pending", "暂未核对原阵容")
            return False
        agent._activity_loan = None
        yield from agent.navigate_to_stream("本丸")
        return agent.current_location == "本丸"
    except Exception:
        if agent._activity_loan:
            _decision(agent, plan, "pending", "归还时中断")
        return False


def run(agent, params, config_path, dispatch, load_calendar):
    agent._activity_loan = None
    restore = params.get("restore_formation", True) is True
    pending = _pending()
    if pending:
        if not restore and pending.get("mode") != "异去":
            _save_pending({**pending, "status": "kept"})
            _decision(agent, pending, "kept", "已关闭还原，保留当前阵容")
        else:
            if not pending.get("decision_id"):
                pending["decision_id"] = uuid4().hex
                _save_pending(pending)
            agent._activity_loan = pending["decision_id"]
            if not (yield from _restore(agent, pending)):
                raise FlowAborted("上次的活动编队还未确认还原")
            agent._activity_loan = None
    selected = _select_activity(load_calendar)
    if not selected:
        yield _SKIP + "没有唯一可确认的已适配活动"
        return
    script, _ = selected
    guide_id, fixed_team, activity_params = PROFILES[script]
    try:
        team = fixed_team or int(params.get("team_no", 3))
    except (TypeError, ValueError):
        team = 0
    if team not in range(1, 6):
        raise FlowAborted("活动目标部队无效")
    event = next(entry for entry in event_briefing.load_guide()["entries"] if entry["id"] == guide_id)
    if script == "hyakki":
        tokens = yield from agent.hyakki_available_tokens_stream()
        ready = bool(tokens)
        unavailable = "未读清通行令牌" if tokens is None else "通行令牌用完了"
    else:
        config = agent.config.get("edocastle")
        ready = config and (yield from agent._open_edocastle_entry(config))
        unavailable = "游戏里未确认江户城已开放"
    yield from agent.navigate_to_stream("本丸")
    if agent.current_location != "本丸":
        raise FlowAborted("活动确认后未能返回本丸")
    if not ready:
        yield _SKIP + unavailable
        return
    body = yield from fresh_body_stream(agent, team)
    if not body:
        yield _SKIP + "未读齐当前编队"
        return
    plan, reason = _plan(body, team, event, sword_archive.get_sword_archive(), restore)
    if reason:
        yield _SKIP + reason
        return
    if _select_activity(load_calendar) != selected:
        yield _SKIP + "活动开放状态已变化"
        return
    plan.update(decision_id=uuid4().hex, mode=event["name"], restore=restore,
                cost=dict(runs=1, unit="通行令牌" if script == "hyakki" else "通行手形", auto_refill=False))
    if script == "hyakki":
        missing = missing_troops(body.get("sword") or {}, plan["after"].values())
        if missing:
            _decision(agent, plan, "skipped", "、".join(missing) + "刀装未满")
            yield _SKIP + f"百鬼夜行推荐队伍中{'、'.join(missing)}刀装未满，未更改编队"
            return
    yield f"{_PREFIX} {event['name']}使用部队{team}，只打一局"
    yield from execute_lineup(agent, plan, dispatch, script, {**activity_params, "team_no": team}, config_path)


def execute_lineup(agent, plan, dispatch, script, settings, config_path):
    """Verify borrowed members before departure and restore after safe return."""
    team, restore = plan["team"], plan["restore"]
    changes = plan["changes"]
    pending = {**plan, "status": "pending"} if restore and changes else None
    if pending:
        _save_pending(pending)
        agent._activity_loan = plan["decision_id"]
    _decision(agent, plan, "planned", plan.get("reason") or "已确认活动开放，按推荐练度和在家成员编队")
    try:
        if changes and not (yield from custom_formations.apply_formation_preset_stream(
                agent, _record(team, "异去临时编队" if script == "yosari" else "自动活动编队", changes), preserve_unselected=True)):
            raise FlowAborted("推荐编队没换齐，本次未出阵")
        if not _verify(agent, team, plan["after"]):
            raise FlowAborted("没有确认活动编队，本次未出阵")
        _decision(agent, plan, "verified", "活动部队已核对")
        yield from dispatch(script, agent, settings, config_path)
    except Exception:
        _decision(agent, plan, "interrupted", "编队或活动中断")
        if pending:
            yield f"{_PREFIX} 原编队已保留，安全回到本丸后再核对归还"
        raise
    if pending and (getattr(agent, "_preserve_game_scene", False) is True
                    or (script != "yosari" and getattr(agent, "_workflow_takeover_requested", False) is True)):
        raise FlowAborted("暂留现场，原编队待归还")
    if pending and not (yield from _return_and_restore(agent, pending)):
        raise FlowAborted("活动结束后未确认原编队已还原")
    agent._activity_loan = None


def report_status(message, previous):
    return message.removeprefix(f"{_PREFIX} ") if message.startswith(_SKIP) else previous

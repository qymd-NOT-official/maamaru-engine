"""规划用的本丸现状。只读本地记录，不打开游戏、不执行任务。

observed_at 为 Unix 秒。fresh 只描述最近一次同步，不表示部队可用。
缺失与已观测为空分开，老记录保留给玩家参考。
"""
from datetime import datetime, timedelta, timezone
import json
import math

from . import advisor, event_intel, event_timeline, honmaru_profile, sword_archive
from .game_state import FACT_MAX_AGE
from .telemetry import LEDGER_RESOURCES

_DISPLAY_TZ = timezone(timedelta(hours=8))


def _stamp(value, now, max_age=FACT_MAX_AGE):
    if isinstance(value, str):
        try:
            dt = datetime.fromisoformat(value)
            value = (dt if dt.tzinfo else dt.replace(tzinfo=_DISPLAY_TZ)).timestamp()
        except (ValueError, OverflowError, OSError):
            value = None
    if type(value) not in (int, float) or not math.isfinite(value) or value <= 0:
        return {"observed_at": None, "fresh": False}
    return {"observed_at": value, "fresh": 0 <= now - value < max_age}


def _swords(store, server, now):
    if server == "jp":
        archive = sword_archive.build_jp_sword_archive(store)
        complete = archive["roster_complete"]
    else:
        profile = honmaru_profile.build_honmaru_profile(store, bind_annotations=False)
        archive = sword_archive.build_sword_archive(store, profile)
        complete = archive["done"]
    entries = []
    for row in archive["entries"]:
        entry = {key: row.get(key) for key in (
            "observation_id", "serial_id", "sword_catalog_id", "name_zh", "sword_type",
            "form_status", "level", "exp", "tou_level", "ranbu_exp", "survival",
            "survival_max", "fatigue", "locked", "human", "data_source")}
        entry.update(_stamp(row.get("observed_at"), now))
        entries.append(entry)
    # 最后一次局部更新不代表整份名单都刚刚读过。
    stamp = _stamp(archive.get("observed_at"), now)
    stamp["fresh"] = stamp["fresh"] and complete and all(row["fresh"] for row in entries)
    return {"known": archive["done"], "complete": complete, "entries": entries, **stamp}


def _home(situation, server, now):
    home = {}
    for key, stamp in (("parties", "parties"), ("repair", "repair"), ("duty", "duty"),
                       ("forge_slots", "forge"), ("kiwame_return", "kiwame"),
                       ("event_points", "event_points")):
        info = _stamp(situation.get(stamp + "_observed_at"), now)
        value = situation.get(key) if info["observed_at"] is not None else None
        if key == "parties" and server == "jp" and isinstance(value, list):
            # 日服近况只同步归期，空占位不能当作空队。
            value = [{**party, "members": party.get("members") or None} for party in value]
        home[key] = {**info, "value": value}
    return home


def _calendar(server, state_dir, plan, now, ttl):
    # 只使用现有缓存。规划查询本身不联网，也不刷新缓存。
    try:
        if server == "jp":
            cache = event_intel.read_jp(state_dir)
            if cache is None:
                return None
        else:
            cache = json.loads((state_dir / "events_calendar.json").read_text(encoding="utf-8"))
        announcements = cache["data"]["announcements"]
        if not isinstance(announcements, list):
            raise ValueError
        stamp = cache.get("fetched_at")
        freshness = _stamp(stamp, now.timestamp(), ttl)
        if server == "jp":
            timeline = event_intel.jp_timeline(announcements, now, freshness["fresh"])
            return {"announcements": freshness, "partial": bool(cache.get("partial")), "timeline": timeline}
    except (OSError, ValueError, KeyError, TypeError):
        if server == "jp":
            return None
        announcements, freshness = [], _stamp(None, now.timestamp(), ttl)
    valid = []
    for item in announcements:
        if not isinstance(item, dict):
            continue
        candidates = item.get("schedule_candidates")
        if isinstance(candidates, list):
            valid.append({**item, "schedule_candidates": [c for c in candidates if isinstance(c, dict)]})
    cards = advisor.load_event_cards(state_dir)
    timeline = event_timeline.build_timeline(cards, plan["events"], valid, now=now)
    if freshness["fresh"]:
        timeline["signals"] = event_intel.cn_forge_signals(valid, now)
    for item in timeline["ongoing"]:
        card = cards.get(item["name"], {})
        if card.get("refill_hours") and card.get("refill_amount"):
            item["refill"] = {key: card.get(key) for key in ("refill_hours", "refill_amount", "ticket_cap")}
    return {"announcements": freshness, "timeline": timeline}


def build_snapshot(store, server, state_dir, plan, situation, scripts, calendar_ttl):
    """plan、situation 和 scripts 必须由调用方按同一服务器选择。"""
    if server not in ("cn", "jp"):
        raise ValueError("本丸来源不正确")
    now = plan["generated_at"]
    inventory = plan["client_inventory"]
    resources = {}
    for name in LEDGER_RESOURCES:
        row = inventory["resources"].get(name, {})
        rate = plan["rates"].get(name, {})
        resources[name] = {"count": row.get("count"), **_stamp(row.get("observed_at"), now),
                           "daily_net": rate.get("daily"), "days_observed": rate.get("days_observed", 0)}
    calendar = _calendar(server, state_dir, plan, datetime.fromtimestamp(now, _DISPLAY_TZ), calendar_ttl)
    return {
        "schema_version": 1, "server": server, "generated_at": now,
        "freshness_seconds": FACT_MAX_AGE, "rate_window_days": plan["rate_window_days"],
        "resources": resources, "koban_boxes": inventory["koban_boxes"],
        "boxed_koban": inventory["koban_reserve"],
        "koban_budgets": plan["koban_watch"]["budgets"],
        "swords": _swords(store, server, now),
        "home": _home(situation or {}, server, now),
        "calendar": calendar,
        "goals": [g for g in plan["goals"] if g.get("status") not in ("expired", "done")],
        "registered_scripts": scripts,
    }

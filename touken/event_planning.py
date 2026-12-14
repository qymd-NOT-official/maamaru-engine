"""双服活动建议共用的档期、库存预测和队员占用判断。"""
from datetime import datetime
from math import ceil

from . import expedition_planner
from .youzu_log import injury_tier


def matches(name, rules):
    # 巧克力也叫战术强化训练，不能仅凭系列名认作南瓜。
    return any(alias in (name or "") for alias in rules["match"])


def period(snapshot, rules):
    timeline = (snapshot["calendar"] or {}).get("timeline", {})
    for phase in ("ongoing", "upcoming", "later", "unverified"):
        for item in timeline.get(phase, []):
            if matches(item.get("name"), rules):
                return {"phase": phase, "event": item}
    return {"phase": "preview", "event": None}


def forecast(period, now, stock, reserved, cost):
    """只外推开场前的整天，不把计划中的远征和历史进账重复相加。"""
    if period["phase"] not in ("upcoming", "later"):
        return None
    if not stock["fresh"] or stock["count"] is None or stock.get("daily_net") is None:
        return None
    event = period["event"]
    if not event.get("start_at") or not stock.get("days_observed"):
        return None
    start = datetime.fromisoformat(event["start_at"])
    if not start.tzinfo:
        return None
    days = int((start.timestamp() - now) // 86400)
    if days < 1:
        return None
    expected = max(0, int(stock["count"] + days * stock["daily_net"]))
    return {"days": days, "expected_koban": expected,
            "shortfall_at_max": max(0, cost - max(0, expected - reserved))}


def routes(server, gap):
    # 地图表标注的是国服大成功收益，不当作确定收入。
    maps = [(code, row) for code, row in expedition_planner.load_maps().items()
            if row["rules"].get("server") == server and row.get("小判") and row.get("duration_min")]
    maps.sort(key=lambda pair: pair[1]["小判"] / pair[1]["duration_min"], reverse=True)
    return [{"code": code, "name": row["name"], "minutes": row["duration_min"],
             "great_success_koban": row["小判"], "great_successes_needed": ceil(gap / row["小判"])}
            for code, row in maps[:2]]


def _busy_names(home):
    # 占用记录只有名字时，避开可能同名的候选，不猜具体是哪一振。
    names = set()
    for key in ("repair", "kiwame_return", "parties"):
        if not home[key]["fresh"]:
            continue
        for slot in home[key]["value"] or []:
            if key == "parties":
                if not slot.get("finished_at"):
                    continue
                members = slot.get("members") or []
            else:
                members = [slot]
            for member in members:
                if member.get("name"):
                    names.add(member["name"].split("·")[0])
    return names


def candidates(snapshot):
    busy = _busy_names(snapshot["home"])
    for row in snapshot["swords"]["entries"]:
        name = row["name_zh"]
        if not name or not row["sword_catalog_id"] or name.split("·")[0] in busy:
            continue
        if row["form_status"] not in ("normal", "kiwame"):
            continue
        if type(row["level"]) is not int or row["level"] <= 0:
            continue
        injury = injury_tier(row["survival"], row["survival_max"])
        if injury != "重伤":
            yield row, injury

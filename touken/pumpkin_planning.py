"""南瓜备战与初级练级建议。只消费本丸快照，不生成调度或派遣指令。"""
from collections import defaultdict
from datetime import datetime, timedelta, timezone
from math import ceil

from . import event_briefing, expedition_planner, sword_db
from .youzu_log import injury_tier


def _matches(name, rules):
    # 巧克力也叫战术强化训练，不能仅凭系列名认作南瓜。
    return any(alias in (name or "") for alias in rules["match"])


def _period(snapshot, rules):
    timeline = (snapshot["calendar"] or {}).get("timeline", {})
    for phase in ("ongoing", "upcoming", "later", "unverified"):
        for item in timeline.get(phase, []):
            if _matches(item.get("name"), rules):
                return {"phase": phase, "event": item}
    return {"phase": "preview", "event": None}


def _resets(period, now, rule):
    """只数精确窗口内、尚未发生的恢复。结束瞬间不算。"""
    if period["phase"] not in ("ongoing", "upcoming", "later"):
        return None
    event = period["event"]
    zone = timezone(timedelta(hours=rule["utc_offset"]))
    try:
        start, end = (datetime.fromisoformat(event[key]) for key in ("start_at", "end_at"))
    except (KeyError, ValueError, TypeError):
        return None
    if not start.tzinfo or not end.tzinfo or end <= start:
        return None
    since = max(start, datetime.fromtimestamp(now, zone)).astimezone(zone)
    first = since.replace(hour=rule["hour"], minute=0, second=0, microsecond=0)
    if first <= since:
        first += timedelta(days=1)
    return max(0, ceil((end - first) / timedelta(days=1)))


def _forecast(period, now, stock, reserved, cost):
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


def _routes(server, gap):
    # 地图表标注的是国服大成功收益，不当作确定收入。
    maps = [(code, row) for code, row in expedition_planner.load_maps().items()
            if row["rules"].get("server") == server and row.get("小判") and row.get("duration_min")]
    maps.sort(key=lambda pair: pair[1]["小判"] / pair[1]["duration_min"], reverse=True)
    return [{"code": code, "name": row["name"], "minutes": row["duration_min"],
             "great_success_koban": row["小判"], "great_successes_needed": ceil(gap / row["小判"])}
            for code, row in maps[:2]]


def _budget(snapshot, rules, period, updates, tokens, reserve, spread):
    server = snapshot["server"]
    rule = rules["servers"][server]
    stock = snapshot["resources"]["小判"]
    count = stock["count"]
    other = sum(item["amount"] for item in snapshot["koban_budgets"]
                if not _matches(item.get("event"), rules) and item.get("amount"))
    resets = _resets(period, snapshot["generated_at"], rule)
    # 只在明确按整期分摊时考虑将来的恢复。默认是单次脚本预算。
    replenished = resets * rule["daily"] if spread and resets else 0
    opening = period["phase"] in ("upcoming", "later")
    available = tokens if tokens is not None else rule["initial"] if opening else None
    low = 0 if available is None else max(0, updates - available - replenished) * rule["price"]
    high = max(0, updates - (available or 0)) * rule["price"]
    usable = None if count is None else max(0, count - reserve - other)
    gap = None if usable is None else max(0, high - usable)
    minimum_gap = None if usable is None else max(0, low - usable)
    notes = [f"按换板 {updates} 次估算，每补一枚需 {rule['price']} 小判。战斗次数不计费。"]
    if period["phase"] in ("preview", "unverified"):
        notes.append("未确认本期档期，按往期规则试算，不据此改变安排。")
    if available is None and updates:
        notes.append("令牌余量未知，按全部需要补购估算上限。")
    elif available is not None:
        notes.append(f"计入 {available} 枚" + ("指定可用令牌。" if tokens is not None else "往期开场令牌。"))
    if spread and resets is None:
        notes.append("缺少已核实的起止时刻，未计入后续恢复。")
    if replenished:
        cap = rule["free_cap"]
        limit = f"免费令牌最多存{cap}枚。" if cap else "囤积上限待确认。"
        notes.append(f"若及时用掉免费令牌，剩余{resets}次恢复最多补{replenished}枚。" + limit)
    if other or reserve:
        notes.append(f"另留 {reserve} 小判，其他活动已预留 {other} 小判。")
    forecast = _forecast(period, snapshot["generated_at"], stock, reserve + other, high)
    if gap is None:
        notes.append("还没有小判读数，暂时无法判断缺口。")
    elif forecast:
        if forecast["shortfall_at_max"]:
            notes.append(f"按近期收支推算，开场前距换板预算上限还差{forecast['shortfall_at_max']}小判。"
                         "可先核对免费令牌，再考虑小判远征。")
        else:
            notes.append("按近期收支估算，开场前可覆盖换板预算。")
    elif minimum_gap:
        notes.append(f"按最低开销还差 {minimum_gap} 小判。可先少换板，或优先跑小判远征。")
    elif gap:
        notes.append(f"按上限还差 {gap} 小判，先核对免费令牌，再决定是否要跑远征。")
    else:
        notes.append("现有记录足够覆盖这次换板预算，无需为此调整远征。")
    if count is not None and not stock["fresh"]:
        notes.append("小判是上次同步的读数，调整安排前需更新。")
    if forecast:
        notes.append(f"最近有{stock['days_observed']}天有效记录，按日均净变化{stock['daily_net']:+g}估算，"
                     f"距离开场还有{forecast['days']}个整天，预计届时约有{forecast['expected_koban']}小判。")
    projected_gap = forecast["shortfall_at_max"] if forecast else gap
    routes = _routes(server, projected_gap) if projected_gap else []
    if routes:
        notes.append("地图按大成功时薪排序，未验证可派队伍，实际收入可能更低。")
    return {"updates": updates, "spread": spread, "available_tokens": available, "future_resets": resets,
            "cost_min": low, "cost_max": high, "stock": stock, "reserve": reserve,
            "other_budgets": other, "usable": usable, "shortfall_at_max": gap, "notes": notes,
            "shortfall_at_min": minimum_gap, "forecast": forecast, "routes_if_all_great_success": routes}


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


def _candidates(snapshot, rule):
    busy = _busy_names(snapshot["home"])
    catalog = sword_db.all_swords()
    groups = defaultdict(list)
    for row in snapshot["swords"]["entries"]:
        level, form = row["level"], row["form_status"]
        name, key = row["name_zh"], row["sword_catalog_id"]
        if not name or not key or name in busy or form not in ("normal", "kiwame"):
            continue
        if type(level) is not int or not 0 < level < rule["training_target"]:
            continue
        if form == "normal" and level < rule["normal_min"]:
            continue
        injury = injury_tier(row["survival"], row["survival_max"])
        if injury == "重伤":
            continue
        kind = row["sword_type"]
        covers = [kind] if kind in rule["types"] else []
        if catalog.get(key, {}).get("school") == rule["school"]:
            covers.append(rule["school"])
        if (row["tou_level"] or 0) >= rule["ranbu"]:
            covers.append(f"乱舞{rule['ranbu']}以上")
        if form == "normal" and level >= rule["normal_total"]:
            covers.append(f"初始合计{rule['normal_total']}级")
        human = row.get("human") or {}
        preferred = bool(human.get("favorite") and not human.get("stale"))
        reasons = [f"离本次培养目标还差{rule['training_target'] - level}级"]
        if preferred:
            reasons.append("已标记喜欢")
        if covers:
            reasons.append("可兼顾" + "、".join(covers))
        if injury:
            reasons.append("上次记录为" + injury + "，出发前确认")
        groups[key].append({
            "observation_id": row["observation_id"], "name": name, "level": level,
            "form": form, "type": kind, "covers": covers, "reasons": reasons,
            "preferred": preferred, "fresh": row["fresh"], "fatigue": row["fatigue"],
        })
    return groups


def _team(snapshot, rule):
    # 每个刀帐编号最多取一振。相同人数和题目覆盖下只保留最合适的组合。
    states = {(0, frozenset()): ((0, 0, 0), [])}
    for group in _candidates(snapshot, rule).values():
        previous = list(states.items())
        for row in group:
            for (size, covered), ((liked, levels, energy), members) in previous:
                if size == 6:
                    continue
                key = size + 1, covered.union(row["covers"])
                score = liked + row["preferred"], levels - row["level"], energy + (row["fatigue"] or 0)
                if key not in states or score > states[key][0]:
                    states[key] = score, members + [row]

    def rank(item):
        (size, covered), (score, _) = item
        pair = {"胁差", "打刀"} <= covered
        return size, len(covered) + int(pair), pair, score

    (size, covered), (_, members) = max(states.items(), key=rank)
    needs = [*rule["types"], rule["school"], f"乱舞{rule['ranbu']}以上",
             f"初始合计{rule['normal_total']}级"]
    missing = [need for need in needs if need not in covered]
    notes = [f"初始刀参考{rule['normal_min']}级起，极化刀单独考虑。只选未到{rule['training_target']}级的培养对象。"]
    if rule["school"] in covered:
        notes.append(f"已兼顾{rule['school']}刀派题。")
    if not snapshot["swords"]["fresh"]:
        notes.append("名册不完整或记录较旧，仅供预览。")
    if size < 6:
        notes.append(f"找到{size}振符合条件的刀，仍有{6 - size}个空位。")
    pair = {"胁差", "打刀"} <= covered
    if not pair:
        missing.append("二刀开眼")
    if missing:
        notes.append("以下题目需要另换人或补位：" + "、".join(missing))
    if pair:
        notes.append("已配打刀和胁差，二刀开眼还需要实际触发。")
    notes.append("按常见题目预选，出发前仍需核对当前题面、伤势、占用和装备。")
    return {"members": members, "missing": missing, "check_equipment": rule["equipment"],
            "notes": notes}


def plan(snapshot, *, updates, tokens=None, reserve=0, spread=False):
    guide = next(g for g in event_briefing.load_guide()["entries"] if g["id"] == "pumpkin")
    rules = guide["planning"]
    period = _period(snapshot, rules)
    return {
        "server": snapshot["server"], "generated_at": snapshot["generated_at"],
        "event": guide["name"], "period": period, "advice_only": True,
        "rule": rules["servers"][snapshot["server"]], "sources": guide["sources"],
        "budget": _budget(snapshot, rules, period, updates, tokens, reserve, spread),
        "beginner": _team(snapshot, rules["beginner"]),
    }

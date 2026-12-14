"""联队战备战建议。活动本体、战前加成和出阵次数试算各自独立。"""
from datetime import datetime, timedelta, timezone

from . import advisor, event_briefing, event_planning
from .event_intel import JST


def _boosts(snapshot, rule):
    calendar = snapshot["calendar"] or {}
    if not calendar.get("announcements", {}).get("fresh"):
        return []
    result = []
    for item in calendar.get("timeline", {}).get("signals", []):
        if not (item.get("active") and not item.get("stale")
                and event_planning.matches(item.get("name"), rule)
                and item.get("end_at") and item.get("exp_multipliers")):
            continue
        end = datetime.fromisoformat(item["end_at"])
        if not end.tzinfo or end.timestamp() <= snapshot["generated_at"]:
            continue
        actions = []
        for target, action in (("演练", "有剩余次数时，先让培养对象参加演练"),
                               ("普通合战场", "再去已验证能稳定周回的普通地图练级，注意真实战损"),
                               ("检非违使", "遇到时有额外经验，不为倍率专门追击")):
            factor = item["exp_multipliers"].get(target)
            if factor and factor > 1:
                actions.append({"target": target, "multiplier": factor, "reason": action})
        if actions:
            result.append({"end_at": item["end_at"], "url": item.get("url"), "actions": actions})
    return result


def _budget(snapshot, rule, period, runs, tickets, reserve):
    stock = snapshot["resources"]["小判"]
    other = sum(b["amount"] for b in snapshot["koban_budgets"]
                if b.get("amount") and not event_planning.matches(b.get("event"), rule))
    usable = None if stock["count"] is None else max(0, stock["count"] - reserve - other)
    price = rule["ticket_price"]
    zone = JST if snapshot["server"] == "jp" else timezone(timedelta(hours=8))
    event = period["event"] or {}
    phase = period["phase"]
    future = phase in ("upcoming", "later")
    known = tickets if tickets is not None else rule["ticket_cap"] if future else None
    refills = None
    if (future or phase == "ongoing") and event.get("end_at"):
        end = datetime.fromisoformat(event["end_at"])
        start = datetime.fromtimestamp(snapshot["generated_at"], zone)
        if future:
            start = datetime.fromisoformat(event["start_at"]) if event.get("start_at") else None
        if start and start.tzinfo and end.tzinfo and start < end:
            refills = advisor.ticket_refills(rule, start, end, zone=zone)
    notes = [f"按往期手形规则试算，每次出阵用一张，额外补购每张{price}小判。"]
    if refills is None:
        notes.append("缺少确认的活动时刻，未扣除未来回票。")
    else:
        notes.append(f"及时用掉免费手形，剩余回票最多{refills}张。免费部分最多同时存{rule['ticket_cap']}张。")
    if known is None:
        notes.append("当前手形数量未知，上限按全部补购算。")
    if runs is None:
        notes.append("未指定出阵次数，以下只做情景比较。")
    if not stock["fresh"]:
        notes.append("小判记录缺失或较旧，更新库存后再决定是否调整远征。")
    scenarios = []
    for total in ([runs] if runs is not None else [100, 300, 500]):
        upper = max(0, total - (known or 0)) * price
        timely = None if known is None or refills is None else max(0, total - known - refills) * price
        gap = None if usable is None else max(0, upper - usable)
        scenarios.append({"runs": total, "cost_max": upper, "cost_if_timely": timely,
                          "shortfall_at_max": gap, "forecast": event_planning.forecast(
                              period, snapshot["generated_at"], stock, reserve + other, upper)})
    if runs is not None and stock["fresh"] and usable is not None:
        if upper <= usable:
            notes.append("现有小判能覆盖补购上限，无需为这次出阵调整远征。")
        elif timely is not None and timely > usable:
            notes.append(f"及时用票仍差{timely - usable}小判，可优先跑小判远征。")
        else:
            notes.append("先用免费手形，核对实际缺口后再安排小判远征。")
    return {"stock": stock, "reserve": reserve, "other_budgets": other, "usable": usable,
            "tickets": known, "future_refills": refills, "ticket_price": price,
            "target_runs": runs, "scenarios": scenarios, "notes": notes}


def _teams(snapshot, rule):
    pool = {}
    for row, injury in event_planning.candidates(snapshot):
        kind = row["sword_type"]
        if kind not in rule["night_types"] + rule["day_types"]:
            continue
        level = row["level"]
        extreme = row["form_status"] == "kiwame"
        if not extreme and level < rule["normal_reference"]:
            continue
        human = row.get("human") or {}
        favorite = bool(human.get("favorite") and not human.get("stale"))
        night = kind in rule["night_types"]
        anchor = extreme and kind == "短刀" and level >= rule["night_anchor"]
        reasons = ["夜战位，优先保留短刀、胁差和打刀" if night else "昼战位，补足白天的输出"]
        if anchor:
            reasons.append("达到往期攻略的极短带队参考线")
        if favorite:
            reasons.append("已标记喜欢")
        if injury:
            reasons.append(f"上次记录为{injury}，出发前核对")
        fatigue = row.get("fatigue")
        ready = fatigue is None or fatigue >= 30
        if not ready:
            reasons.append("气力低，先休息")
        member = {"name": row["name_zh"], "observation_id": row["observation_id"],
                  "type": kind, "level": level, "form": row["form_status"], "night": night,
                  "favorite": favorite, "fresh": row["fresh"], "reasons": reasons}
        rank = (ready, not injury, anchor, extreme, level, favorite, fatigue or 0)
        key = row["sword_catalog_id"]
        if key not in pool or rank > pool[key][0]:
            pool[key] = rank, member
    ranked = sorted(pool.values(), key=lambda pair: pair[0], reverse=True)
    night = [m for _, m in ranked if m["night"]]
    day = [m for _, m in ranked if not m["night"]]
    notes = [f"备战试排优先选初始{rule['normal_reference']}级以上和极化刀，等级线仅用于推荐。"]
    if len(night) >= 6 and len(day) >= 6:
        teams = [{"role": "夜战", "members": night[:6]}, {"role": "昼战", "members": day[:6]}]
        bench = []
        notes.append("按实际战场昼夜切换两队，保留夜战队应对后段。")
    else:
        main = night[:4] + day[:2]
        extra = night[4:] + day[2:]
        bench = extra[6 - len(main):][:6]
        main.extend(extra[:6 - len(main)])
        teams = [{"role": "混编", "members": main}] if main else []
        if len(main) < 6:
            notes.append(f"只有{len(main)}振符合候选条件，暂时无法推荐满编。")
        elif len(night) >= 6 and day:
            notes.append("昼战阵容不足一队，先混编试低难度。夜战吃力时，下次出阵可把昼战位换成候补。")
        else:
            notes.append("先混编试低难度，夜战和连续战斗的表现需要实测。")
    if not snapshot["swords"]["fresh"]:
        notes.append("名册较旧或不完整，以下只作备战参考。")
    notes.append("出阵前仍需核对占用、气力、伤势和装备，不保证能通关。")
    trainees = []
    for rank, member in ranked:
        if member["level"] >= rule["training_target"] or not rank[0] or not rank[1]:
            continue
        if member not in bench and not any(member in team["members"] for team in teams):
            continue
        gap = rule["training_target"] - member["level"]
        trainees.append({**member, "reason": f"距阶段目标还差{gap}级，优先补足" +
                         ("夜战练度" if member["night"] else "昼战练度")})
    trainees.sort(key=lambda m: (not m["favorite"], m["level"], not m["night"]))
    return {"teams": teams, "alternates": bench, "train_first": trainees[:3],
            "training_target": rule["training_target"], "notes": notes}


def plan(snapshot, *, runs=None, tickets=None, reserve=0):
    guide = next(g for g in event_briefing.load_guide()["entries"] if g["id"] == "raid")
    rule = guide["planning"]
    period = event_planning.period(snapshot, rule)
    boosts = _boosts(snapshot, rule)
    if boosts and period["phase"] == "preview":
        period["phase"] = "preparation"
    return {"server": snapshot["server"], "event": guide["name"], "advice_only": True,
            "generated_at": snapshot["generated_at"], "period": period,
            "boosts": boosts, "formation": _teams(snapshot, rule),
            "budget": _budget(snapshot, rule, period, runs, tickets, reserve),
            "sources": guide["sources"]}

"""今日建议。只读取同服快照和本地规则，不生成任务或操作游戏。"""
from datetime import datetime, timedelta, timezone

from . import event_intel, event_planning, expedition_planner, pumpkin_planning, raid_planning

_DAY = 86400
_MATERIALS = ("木炭", "玉钢", "冷却材", "砥石", "委托符")


def _current_target(snapshot, budget):
    observed = budget.get("tama_observed_at")
    return (budget.get("tama_target_custom") and observed is not None
            and 0 <= snapshot["generated_at"] - observed < snapshot["freshness_seconds"])


def _resources(snapshot, timeline):
    # 账房已按活动合并手动预算与补票估算。只有明确的收集目标才参与自动建议。
    targets = {}
    for goal in snapshot["goals"]:
        if (goal.get("kind") == "resource" and goal.get("target")
                and goal.get("status") not in ("done", "expired")):
            name = goal["resource"]
            targets[name] = max(targets.get(name, 0), goal["target"])
    reserves = []
    for row in snapshot["koban_budgets"]:
        if row.get("source") == "estimated":
            budget = next((event.get("budget") or {} for event in timeline.get("ongoing", [])
                           if event["name"] == row["event"]), {})
            if not _current_target(snapshot, budget):
                if not row.get("manual_amount"):
                    continue
                row = {**row, "source": "manual", "amount": row["manual_amount"]}
        reserves.append(row)
    reserved = sum(row.get("amount") or 0 for row in reserves)
    gaps = {}
    unknown = []
    for name in dict.fromkeys(["小判", *targets]):
        stock = snapshot["resources"].get(name, {})
        target = targets.get(name, 0) + (reserved if name == "小判" else 0)
        if not target:
            continue
        if not stock.get("fresh") or stock.get("count") is None:
            unknown.append(name)
        elif target > stock["count"]:
            gaps[name] = target - stock["count"]
    return {"reserves": reserves, "reserved_koban": reserved, "targets": targets,
            "shortfalls": gaps, "needs_update": unknown}


def _next_refill(item, now):
    rule = item.get("refill")
    if not rule:
        return None
    for day in (now, now + timedelta(days=1)):
        for hour in sorted(rule["refill_hours"]):
            point = day.replace(hour=hour, minute=0, second=0, microsecond=0)
            if point <= now:
                continue
            if item.get("end_at") and point >= datetime.fromisoformat(item["end_at"]):
                return None
            return {"at": point.isoformat(), "amount": rule["refill_amount"],
                    "cap": rule.get("ticket_cap")}
    return None


def decide(snapshot):
    server = snapshot["server"]
    zone = event_intel.JST if server == "jp" else timezone(timedelta(hours=8))
    now = datetime.fromtimestamp(snapshot["generated_at"], zone)
    calendar = snapshot["calendar"] or {}
    fresh = calendar.get("announcements", {}).get("fresh", False)
    timeline = {phase: [dict(row) for row in calendar.get("timeline", {}).get(phase, [])]
                for phase in ("ongoing", "upcoming", "signals")}
    for rows in timeline.values():
        for row in rows:
            row["guide_ids"] = []
    event_intel.related_guides(timeline)
    resources = _resources(snapshot, timeline)
    gaps = resources["shortfalls"]
    notes, choices = [], []
    if not fresh:
        notes.append("公告还没更新，暂不采用限时加成。")
    elif calendar.get("partial"):
        notes.append("部分公告未能更新，只采用已核实的活动。")
    if resources["needs_update"]:
        notes.append("等下次同步" + "、".join(resources["needs_update"]) + "库存后再判断缺口。")

    def offer(kind, title, reason, *, event=None, end_at=None, priority=2, **details):
        # 24 小时内截止的机会优先，同一档先看截止时间，再保留稳定的录入顺序。
        remaining = (datetime.fromisoformat(end_at) - now).total_seconds() if end_at else float("inf")
        if remaining <= 0:
            return
        urgent = remaining <= _DAY
        if urgent:
            deadline = datetime.fromisoformat(end_at).astimezone(zone)
            reason = f"本服 {deadline:%m月%d日 %H:%M} 截止。" + reason
        choices.append(((0 if urgent else priority, remaining),
                        {"kind": kind, "title": title, "reason": reason, "event": event,
                         "end_at": end_at, "urgent": urgent, **details}))

    raid = None
    if any("raid" in row.get("guide_ids", []) for phase in ("ongoing", "upcoming", "signals")
           for row in timeline.get(phase, [])):
        raid = raid_planning.plan(snapshot)
        for boost in raid["boosts"]:
            students = raid["formation"]["train_first"]
            names = "、".join(m["name"] for m in students)
            actions = boost["actions"]
            first = actions[0]
            offer("training", "优先练" + names if names else "利用经验加倍练级",
                  f"{first['target']}经验 {first['multiplier']} 倍。{first['reason']}。",
                  event=raid["event"], end_at=boost["end_at"], url=boost.get("url"),
                  actions=actions, candidates=students, priority=1)
    for item in timeline.get("ongoing", []):
        name, end = item["name"], item.get("end_at")
        ids = item.get("guide_ids", [])
        budget = item.get("budget") or {}
        if _current_target(snapshot, budget) and budget.get("tama_remaining") == 0:
            notes.append(f"{name}已达到设定的收集目标，暂不追加出阵。")
            continue
        extra = {}
        if "hyakki-low-c" in ids:
            title = "看看百鬼夜行的免费令牌"
            reason = "如果还有免费令牌，可以用第一部队迎击，先腾出回票空间。"
        elif "pumpkin" in ids:
            title = "按当前题面安排南瓜初级队"
            reason = "优先用免费换板机会，能完成的题目先做。"
            extra["team"] = pumpkin_planning.plan(snapshot, updates=0)["beginner"]
        elif "raid" in ids:
            title = "有免费手形时参加联队战"
            reason = "先试队伍能稳定完成的难度，再决定是否补票。"
            extra["formation"] = raid["formation"]
        else:
            title, reason = f"查看{name}的活动进度", "先确认想拿的奖励还差多少。"
        if "小判" in gaps and ("raid" in ids or "pumpkin" in ids):
            reason = "小判储备有缺口，先用免费次数，暂缓额外购买。"
        if _current_target(snapshot, budget) and budget.get("tama_remaining"):
            reason += f"离目标还差 {budget['tama_remaining']:,} {budget.get('currency') or '活动道具'}。"
        refill = _next_refill(item, now)
        if refill:
            reason += f"下次在本服 {refill['at'][11:16]} 补 {refill['amount']} 张，留意余量。"
        offer("event", title, reason, event=name, end_at=end, refill=refill, **extra)

    for item in timeline.get("upcoming", []):
        ids = item.get("guide_ids", [])
        if "raid" in ids and raid and raid["formation"]["train_first"] and not raid["boosts"]:
            students = raid["formation"]["train_first"]
            offer("prepare", "为联队战先练" + "、".join(m["name"] for m in students),
                  "从预计上场和轮换的成员中补足昼夜战练度。", event=item["name"],
                  start_at=item.get("start_at"), candidates=students, priority=3)
        elif "pumpkin" in ids:
            offer("prepare", "预排南瓜初级队", "先看培养对象能覆盖哪些题目，开场后再按题面换人。",
                  event=item["name"], start_at=item.get("start_at"), priority=3,
                  team=pumpkin_planning.plan(snapshot, updates=0)["beginner"])

    materials = [name for name in _MATERIALS if name in gaps]
    forge = [row for row in timeline.get("signals", []) if fresh and row.get("active")
             and row.get("kind") == "forge" and not row.get("stale")]
    for row in forge:
        reason = "先确认目标刀是否已入手，按当期配方核对库存，不预设锻刀次数。"
        if materials:
            reason = "、".join(materials) + "还没达到储备目标，建议先保留资源。"
        elif any(not snapshot["resources"].get(name, {}).get("fresh") for name in _MATERIALS):
            reason = "材料或委托符记录较旧，先核对库存和当期配方。"
        offer("forge", "核对限锻目标和余量", reason, event=row["name"], end_at=row.get("end_at"),
              url=row.get("url"), priority=3)

    # 远征只给一个方向。同一资源的库存目标取最大值，活动开销另外预留。
    eligible = [name for name in expedition_planner.YIELD_RESOURCES if name in gaps]
    if "小判" in gaps:
        gap = gaps["小判"]
        reason = f"计入活动预算和攒钱目标后还差 {gap:,} 小判。"
        if materials:
            reason += "先留足小判，再补锻刀资源。"
        offer("expedition", "远征优先带回小判", reason,
              priority=1, resource="小判", shortfall=gap, routes=event_planning.routes(server, gap))
    elif eligible:
        name = max(eligible, key=lambda k: gaps[k] / resources["targets"][k])
        offer("expedition", f"远征优先补{name}", f"离储备目标还差 {gaps[name]:,}，按比例缺口最大。",
              priority=1, resource=name, shortfall=gaps[name])
    if (resources["reserved_koban"] and "小判" not in gaps and "小判" not in resources["needs_update"]
            and all(r.get("amount") is not None for r in resources["reserves"])):
        notes.append("小判能覆盖已知预算，无需为此调整远征。")
    if any(row.get("amount") is None for row in resources["reserves"]):
        notes.append("还有活动开销暂时算不清，已知预算只作参考。")
    ordered = [item for _, item in sorted(choices, key=lambda pair: pair[0])]
    if any(row.get("candidates") or row.get("formation") or row.get("team") for row in ordered):
        if not snapshot["swords"]["fresh"]:
            notes.append("刀帐较旧或不完整，名单仅供参考，出阵前再核对当前状态。")
    if not ordered and not notes:
        notes.append("暂时没有需要优先处理的事，按平常的节奏玩就好。")
    return {"server": server, "generated_at": snapshot["generated_at"], "advice_only": True,
            "primary": ordered[0] if ordered else None, "next": ordered[1:3],
            "deferred": ordered[3:], "resources": resources, "notes": notes}

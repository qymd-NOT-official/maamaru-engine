# -*- coding: utf-8 -*-
"""对大规模作战强化计划 · 练级编队推荐。

机制依据（国服 2026-11-26 首期公告 cv54045768 / 12-03 cv54155959 + 日服wiki，
明细在 touken/data/event_guide.json 的 kyouka 卡、events_meta.json 同名卡）：

  - 评价制模拟战：只有第一部队出阵，总经验 = 战斗分数 ÷ 6 均分全队——
    满级刀上场 = 这份经验直接蒸发。所以主队目标是「能稳定 4 回合内 S 评价
    收工的前提下，塞等级最低的非满级刀」；
  - 第一部队满编 6 振才可能触发「连击」（5 振以下不触发），连击伤害随队里
    极化刀数量增加 → 主队极化刀优先；
  - 第二~五部队编好放在本丸，部队长概率「支援攻击」（每回合最多 1 次、
    一次出阵最多 10 次），支援部队每队吃 1/60 经验 → 支援队长位也放
    非满级刀，顺手捡经验；
  - 有近期编队数据时，优先保留符合条件的现任支援队长，只从未编队的
    刀剑补位。真正换人前由执行器再核对一次位置。

数据口径：

  - 库存 = honmaru_profile.build_candidate_pool 的当前候选池（游戏数据档案
    优先，其次完整的刀帐盘点快照）；形态结论只信 kiwame/normal 正面结论，
    unknown 一律按普通刀口径（宁保守，不把没认出来的刀当极化推）；
  - 满级线：国服普通/极化都是 99（与练度快照链 level=99 满级口径一致）。
    日服 2025-10-28 实装「极开花」后极化上限放到 199，国服尚未跟进；
    哪天跟进只改 MAX_LEVEL 这张表；
  - 难度线（攻略口径）：中级 = 萌新普刀 99 能过（极刀线攻略没写，按极 50
    推算并标注）；上级 = 极 70+（短刀极 80+）；特级 = 极 99 稳——国服满级
    即 99，「稳」与「吃经验」互斥，非满级池天然为空，如实说明不硬塞；
    初级 = 训练难度，没有攻略线；
  - 支援队长取舍：攻击范围大的刀种（大太刀「複」/ 薙刀「全」/ 枪「貫」）
    支援攻击覆盖宽、补刀得分高，优先；但本活动出阵地点随机、可能随出
    室内战，室内战里大太刀/薙刀会退成单体（江户城同款机制）——范围优势
    不是百分百兑现，所以只作优先、不作门槛，推荐理由里如实写明。

纯函数模块：不碰 FastAPI、不碰游戏画面。输入是候选池 entries（或 telemetry
仓库），输出结构化推荐 + 一句狐狸人话。
"""
from __future__ import annotations

import time
from datetime import datetime, timedelta, timezone

try:
    from zoneinfo import ZoneInfo
    _TZ = ZoneInfo("Asia/Shanghai")
except Exception:  # pragma: no cover - 老 Python 兜底
    _TZ = timezone(timedelta(hours=8))

from . import sword_db

DIFFICULTIES = ("初级", "中级", "上级", "特级")

# 满级线：国服普通/极化都是 99（练度快照链同口径）。日服「极开花」
# （2025-10-28）把极化上限放到 199，国服未跟进；跟进时只改这张表。
MAX_LEVEL = {"normal": 99, "kiwame": 99, "unknown": 99}

# 盘点保鲜期：超过就拒排——等级早就练变了，照老黄历排等于瞎编
STALE_DAYS = 14

_MAIN_TEAM_SIZE = 6      # 第一部队满编 6 振才触发连击
_SUPPORT_TEAM_SIZE = 4   # 二~五部队各一位支援队长

# 攻击范围「宽」的范围值（swords.json range 字段）：大太刀=複、薙刀=全、枪=貫。
# 支援攻击范围越大补刀面越宽；室内战大太/薙退成单体（取舍见模块 docstring）。
_WIDE_RANGES = ("複", "貫", "全")

# 刀种枚举规范化：与 flows/team_roster.norm_sword_type 同口径的轻量版——
# 那边拖着 device_adapter 依赖，建议层不引；字表稳定，就这三个异体。
_TYPE_ALIAS = {"脇差": "胁差", "槍": "枪", "剣": "剑"}

_FORM_LABELS = {"kiwame": "极化", "normal": "普通", "unknown": "形态未识别"}

# 中级极刀线（50）是推算口径：攻略只写了「萌新普 99 能过中级」
_ESTIMATED_LINE_DIFFICULTIES = ("中级",)


def _as_ts(now) -> float:
    if now is None:
        return time.time()
    if isinstance(now, datetime):
        if now.tzinfo is None:
            now = now.replace(tzinfo=_TZ)
        return now.timestamp()
    return float(now)


def _max_level(form: str) -> int:
    return MAX_LEVEL.get(form, MAX_LEVEL["unknown"])


def _min_level(difficulty: str, form: str, sword_type: str | None) -> int | None:
    """攻略口径最低等级线；None = 这个形态在该难度没有攻略线，不推荐、不硬编。

    形态未识别（unknown）一律按普通刀口径——宁保守，不把没认出来的刀
    当极化推。
    """
    eff = "kiwame" if form == "kiwame" else "normal"
    if difficulty == "初级":
        return 1
    if difficulty == "中级":
        return 50 if eff == "kiwame" else 99
    if difficulty == "上级":
        if eff != "kiwame":
            return None
        return 80 if sword_type == "短刀" else 70
    if difficulty == "特级":
        if eff != "kiwame":
            return None
        return 99
    raise ValueError(f"不认识难度「{difficulty}」，得是{'/'.join(DIFFICULTIES)}之一")


def _line_note(difficulty: str) -> str:
    return {
        "初级": "训练难度，没有等级线",
        "中级": "萌新口径普刀 99；极刀按 50 推算（攻略没明写）",
        "上级": "极 70+（短刀 80+）；普刀没有攻略线，不推荐",
        "特级": "极 99 才稳——国服满级即 99，练级与稳 S 互斥",
    }[difficulty]


# ── 候选规范化 ──


def _normalize_candidates(entries) -> tuple[list[dict], int]:
    """候选池 entries → 推荐用候选。返回 (候选列表, 等级没读出来的数量)。

    等级读不出来的刀不参与推荐（满级线/难度线都无从判起），如实计数。
    """
    catalog = sword_db.all_swords()
    cands, unleveled = [], 0
    for index, entry in enumerate(entries or []):
        if not isinstance(entry, dict):
            continue
        level = entry.get("level")
        if not isinstance(level, int) or isinstance(level, bool) or level <= 0:
            unleveled += 1
            continue
        catalog_id = entry.get("sword_catalog_id")
        info = catalog.get(catalog_id) or {}
        form = entry.get("form_status")
        if form not in ("kiwame", "normal"):
            form = "unknown"
        cands.append({
            "observation_id": entry.get("observation_id"),
            "name_zh": entry.get("name_zh") or "没认出来的刀",
            "level": level,
            "form": form,
            "type": _TYPE_ALIAS.get(info.get("type"), info.get("type")),
            "rarity": info.get("rarity"),
            "range": info.get("range") or "単",
            "exp": (entry.get("exp")
                    if isinstance(entry.get("exp"), (int, float))
                    and not isinstance(entry.get("exp"), bool) else None),
            "survival": entry.get("survival"),
            "survival_max": entry.get("survival_max"),
            # 同位刀互斥键：同队不能上同名刀（普通+极化、同名多振同此键）；
            # 键缺失时退回行序号，绝不把 None 全挤成一把
            "exclusion_key": (entry.get("same_team_exclusion_key")
                              or catalog_id or entry.get("observation_id")
                              or f"row:{index}"),
        })
    return cands, unleveled


def _survival_warning(cand: dict) -> str | None:
    """盘点时残血（≤25%，重伤线）的刀提个醒——虚拟伤害活动不拦人，只提示。"""
    cur, total = cand.get("survival"), cand.get("survival_max")
    if (isinstance(cur, (int, float)) and not isinstance(cur, bool)
            and isinstance(total, (int, float)) and not isinstance(total, bool)
            and total and cur / total <= 0.25):
        return f"盘点时残血（{int(cur)}/{int(total)}），上场前确认伤势"
    return None


# ── 排序 ──


def _main_sort_key(cand: dict):
    """主队：极化优先（连击加成）→ 等级低优先（经验缺口大）→ 缺口细排。"""
    return (0 if cand["form"] == "kiwame" else 1,
            cand["level"],
            cand["exp"] if cand["exp"] is not None else 0,
            cand["name_zh"])


def _support_sort_key(cand: dict):
    """支援队长：范围大优先 → 极化优先 → 等级高优先（支援要打得动，
    1/60 经验是顺手捡的，不为主）。"""
    return (0 if cand["range"] in _WIDE_RANGES else 1,
            0 if cand["form"] == "kiwame" else 1,
            -cand["level"],
            cand["name_zh"])


# ── 推荐理由 ──


def _main_reason(cand: dict, difficulty: str) -> str:
    clauses = ["非满级，经验不浪费"]
    if cand["form"] == "kiwame":
        clauses.append("极化刀，给连击凑数")
    if difficulty not in ("初级",):
        clauses.append(f"过{difficulty}线")
    if difficulty in _ESTIMATED_LINE_DIFFICULTIES and cand["form"] == "kiwame":
        clauses.append("等级线是推算口径")
    if cand["form"] == "unknown":
        clauses.append("形态没认出来，按普通刀排的")
    return (f"{_FORM_LABELS[cand['form']]}·{cand['type']} Lv.{cand['level']}："
            + "，".join(clauses))


def _support_reason(cand: dict) -> str:
    if cand["range"] in _WIDE_RANGES:
        clauses = [f"攻击范围「{cand['range']}」，支援补刀面宽"]
        if cand["range"] in ("複", "全"):
            clauses.append("室内战会退成单体，范围优势不一定兑现")
    else:
        clauses = ["单体攻击，支援补刀面窄"]
    clauses.append("未满级，支援位 1/60 经验也是经验")
    if cand["form"] == "kiwame":
        clauses.append("极化刀伤害稳")
    return (f"{_FORM_LABELS[cand['form']]}·{cand['type']} Lv.{cand['level']}："
            + "，".join(clauses))


def _filler_reason(cand: dict) -> str:
    return (f"满级{_FORM_LABELS[cand['form']]}·{cand['type']} "
            f"Lv.{cand['level']}：经验零收益，纯战力垫刀保 S 评价")


def _public(cand: dict, reason: str) -> dict:
    out = {"observation_id": cand["observation_id"],
           "name_zh": cand["name_zh"], "level": cand["level"],
           "form": cand["form"], "form_label": _FORM_LABELS[cand["form"]],
           "type": cand["type"], "rarity": cand["rarity"], "reason": reason}
    warning = _survival_warning(cand)
    if warning:
        out["warning"] = warning
    return out


# ── 单难度编队 ──


def _build_plan(cands: list[dict], difficulty: str, formation=None, roster_keys=None) -> dict:
    occupied = {identity: (team, slot) for team, row in (formation or {}).items()
                for slot, identity in row["slots"].items() if identity}
    keys_by_id = roster_keys or {}
    main_keys = {keys_by_id[identity] for identity, (team, _) in occupied.items()
                 if team == 1 and identity in keys_by_id}
    eligible, filler_pool = [], []
    for cand in cands:
        identity = cand["observation_id"]
        location = occupied.get(identity)
        if formation is not None and (not str(identity or "").startswith("youzu:")
                or (location and location[0] != 1)
                or (not location and cand["exclusion_key"] in main_keys)):
            continue
        line = _min_level(difficulty, cand["form"], cand["type"])
        if line is None:
            continue  # 该形态此难度没有攻略线
        if cand["level"] >= _max_level(cand["form"]):
            if cand["level"] >= line:
                filler_pool.append(cand)  # 满级但够线：只能当保 S 垫刀
            continue
        if cand["level"] >= line:
            eligible.append(cand)

    eligible.sort(key=_main_sort_key)
    main, seen_keys, dropped_dupes = [], set(), 0
    for cand in eligible:
        key = cand["exclusion_key"]
        if key in seen_keys:
            dropped_dupes += 1  # 同位刀不能同队，多出来的同名刀让位
            continue
        seen_keys.add(key)
        main.append(cand)
        if len(main) >= _MAIN_TEAM_SIZE:
            break

    main_rows = [_public(c, _main_reason(c, difficulty)) for c in main]
    if formation is None:
        main_ids = {id(cand) for cand in main}
        support_pool = sorted((cand for cand in eligible if id(cand) not in main_ids),
                              key=_support_sort_key)
        support = [_public(c, _support_reason(c)) for c in support_pool[:_SUPPORT_TEAM_SIZE]]
    else:
        pinned = {occupied[c["observation_id"]][1] for c in main if c["observation_id"] in occupied}
        available_slots = sorted(set(range(1, 7)) - pinned,
                                 key=lambda slot: (bool(formation[1]["slots"][slot]), slot))
        free_slots = iter(available_slots)
        for row in main_rows:
            location = occupied.get(row["observation_id"])
            row["slot_no"] = location[1] if location else next(free_slots)
        main_rows.sort(key=lambda row: row["slot_no"])
        support = _assign_support(cands, main, formation, occupied, keys_by_id, difficulty)

    fillers = []
    if len(main) < _MAIN_TEAM_SIZE:
        filler_pool.sort(key=lambda c: (0 if c["form"] == "kiwame" else 1,
                                        -c["level"], c["name_zh"]))
        fillers = filler_pool[:_MAIN_TEAM_SIZE - len(main)]

    notes = []
    if 0 < len(main) < _MAIN_TEAM_SIZE:
        notes.append(f"满编 {_MAIN_TEAM_SIZE} 振才触发连击（5 振以下不触发），"
                     f"{difficulty}够线的非满级刀只有 {len(main)} 振")
    if dropped_dupes:
        notes.append(f"{dropped_dupes} 振同名刀没排进主队（同位刀不能同队）")
    if len(main) == _MAIN_TEAM_SIZE:
        notes.append("疲劳只第一部队攒，连刷记得换队或刷花")
    if formation is not None:
        notes.append("按最近同步的编队安排。支援只考虑在本丸的部队，优先保留合适的现任队长。")
    elif support:
        notes.append("二~五部队队长概率触发支援攻击（每回合最多 1 次、"
                     "一次出阵最多 10 次）；远征/手入/修行/重伤的部队不触发，"
                     "排班时确认那四队在家")
    elif len(main) == _MAIN_TEAM_SIZE:
        notes.append("够线的非满级刀全进了主队，支援队长没人了——"
                     "要么满级刀顶支援位（经验蒸发），要么支援位空着")
    if (difficulty in _ESTIMATED_LINE_DIFFICULTIES
            and any(c["form"] == "kiwame" for c in main + support)):
        notes.append("中级极刀线（50）是推算口径：攻略只写了萌新普 99 能过；"
                     "不稳就降初级")
    if difficulty == "特级" and not main:
        notes.append("特级稳刷线是极 99——国服满级就是 99，派上去经验全蒸发；"
                     "练级别打特级，想冲评价再派满级极刀队")

    status = ("ok" if len(main) >= _MAIN_TEAM_SIZE
              else "partial" if main else "empty")
    return {
        "difficulty": difficulty,
        "status": status,
        "line_note": _line_note(difficulty),
        "estimated_line": difficulty in _ESTIMATED_LINE_DIFFICULTIES,
        "main": main_rows,
        "support": support,
        "fillers": [_public(c, _filler_reason(c)) for c in fillers],
        "notes": notes,
    }


def _assign_support(cands, main, formation, occupied, keys_by_id, difficulty):
    main_ids = {c["observation_id"] for c in main}
    eligible = {}
    for cand in cands:
        identity = cand["observation_id"]
        line = _min_level(difficulty, cand["form"], cand["type"])
        if (str(identity or "").startswith("youzu:") and identity not in main_ids
                and line is not None and line <= cand["level"] < _max_level(cand["form"])
                and not _survival_warning(cand)):
            eligible[identity] = cand
    idle = sorted((c for identity, c in eligible.items() if identity not in occupied),
                  key=_support_sort_key)
    support = []
    for team, row in sorted(formation.items()):
        if team == 1 or not row["home"]:
            continue
        captain = eligible.get(row["slots"][1])
        if captain:
            support.append({**_public(captain, _support_reason(captain)),
                            "team_no": team, "already_captain": True})
            continue
        other_members = {identity for slot, identity in row["slots"].items() if slot != 1 and identity}
        if not other_members.issubset(keys_by_id):
            continue
        other_keys = {keys_by_id[identity] for identity in other_members}
        candidate = next((c for c in idle if c["exclusion_key"] not in other_keys), None)
        if candidate:
            idle.remove(candidate)
            support.append({**_public(candidate, _support_reason(candidate)),
                            "team_no": team, "already_captain": False})
    return support


# ── 库存新鲜度 ──


def _degraded(status: str, *, age_days: float | None = None,
              observed_day: str | None = None, reason: str | None = None) -> dict:
    if status == "no_inventory":
        message = ("狐之助还没读到能信的刀账盘点，强化计划的练级队排不了——"
                   "先去跑一次「刀帐盘点」（刀剑男士一览逐页认刀），盘完再来。")
    else:
        message = (f"刀账盘点是 {age_days} 天前（{observed_day}）的老黄历了，"
                   "练级队不敢照着排——先重新跑一次「刀帐盘点」再来。")
    return {"status": status, "reason": reason, "plans": {}, "headline": None,
            "inventory": None, "message": message}


def _freshness(entries, observed_at, now_ts: float,
               stale_days: int) -> dict | None:
    """库存缺失/过旧 → 降级 dict；新鲜 → None。"""
    if entries is None:
        return _degraded("no_inventory")
    if observed_at and now_ts and \
            (now_ts - float(observed_at)) > stale_days * 86400:
        age = (now_ts - float(observed_at)) / 86400
        day = datetime.fromtimestamp(float(observed_at), _TZ).strftime("%Y-%m-%d")
        return _degraded("stale_inventory", age_days=round(age, 1),
                         observed_day=day)
    return None


def _inventory_info(entries, cands, unleveled, observed_at, now_ts) -> dict:
    return {"observed_at": observed_at,
            "observed_day": (datetime.fromtimestamp(float(observed_at), _TZ)
                             .strftime("%Y-%m-%d") if observed_at else None),
            "age_days": (round((now_ts - float(observed_at)) / 86400, 1)
                         if observed_at and now_ts else None),
            "count": len(cands), "unleveled": unleveled}


# ── 对外入口 ──


def recommend(entries, difficulty: str, *, observed_at=None, now=None,
              stale_days: int = STALE_DAYS) -> dict:
    """单难度推荐：输入候选池 entries + 目标难度，输出主队/支援队长/垫刀。

    entries 为 None（没盘点）或过旧都优雅降级，不硬编名单。
    """
    if difficulty not in DIFFICULTIES:
        raise ValueError(f"不认识难度「{difficulty}」，得是{'/'.join(DIFFICULTIES)}之一")
    now_ts = _as_ts(now)
    degraded = _freshness(entries, observed_at, now_ts, stale_days)
    if degraded:
        return degraded
    cands, unleveled = _normalize_candidates(entries)
    plan = _build_plan(cands, difficulty)
    return {"status": "ok", "difficulty": difficulty, "plan": plan,
            "inventory": _inventory_info(entries, cands, unleveled,
                                         observed_at, now_ts),
            "message": _plan_message(plan)}


def recommend_all(entries, *, observed_at=None, now=None,
                  stale_days: int = STALE_DAYS, formation=None) -> dict:
    """四个难度全排 + 主刷难度结论。面板活动卡吃这份。"""
    now_ts = _as_ts(now)
    degraded = _freshness(entries, observed_at, now_ts, stale_days)
    if degraded:
        return degraded
    cands, unleveled = _normalize_candidates(entries)
    roster_keys = {row["observation_id"]: key for row in entries if isinstance(row, dict)
                   and row.get("observation_id")
                   and (key := row.get("same_team_exclusion_key") or row.get("sword_catalog_id"))}
    plans = {d: _build_plan(cands, d, formation, roster_keys) for d in DIFFICULTIES}
    headline = _pick_headline(plans)
    inventory = _inventory_info(entries, cands, unleveled, observed_at, now_ts)
    return {"status": "ok", "plans": plans, "headline": headline,
            "inventory": inventory,
            "message": _summary_message(plans, headline, inventory)}


def recommend_from_store(store, *, now=None) -> dict:
    """面板/建议层入口：从 telemetry 仓库取当前候选池后排练级队。

    候选池走 honmaru_profile.build_candidate_pool（游戏数据档案优先、
    其次完整刀帐盘点）；store 没有盘点能力或还没盘点过时优雅降级。
    """
    now_ts = _as_ts(now)
    pool = None
    if callable(getattr(store, "latest_sword_snapshot", None)):
        try:
            from .honmaru_profile import build_candidate_pool
            pool = build_candidate_pool(store)
        except Exception as exc:  # 盘点读取翻车不该拖垮建议层
            pool = {"done": False, "reason": f"候选池读取失败：{exc}"}
    if not pool or not pool.get("done"):
        return _degraded("no_inventory",
                         reason=(pool or {}).get("reason"))
    formation = None
    if (pool.get("source") or {}).get("kind") == "youzu_log":
        from .game_sword_archive import recent_formation
        formation = recent_formation(store, now_ts)
    result = recommend_all(pool.get("entries") or [],
                           observed_at=pool.get("observed_at"), now=now_ts, formation=formation)
    if result["status"] == "ok":
        result["formation_verified"] = formation is not None
    return result


# ── 人话 ──


def _pick_headline(plans: dict) -> str | None:
    """主刷难度：能满编 6 振的最高难度；都满编不了就挑有人的最高难度。"""
    for want in ("ok", "partial"):
        for difficulty in reversed(DIFFICULTIES):  # 特级→初级，从高往低挑
            if plans[difficulty]["status"] == want:
                return difficulty
    return None


def _plan_message(plan: dict) -> str:
    main, support = plan["main"], plan["support"]
    if plan["status"] == "empty":
        if plan["difficulty"] == "特级":
            return ("特级稳刷线是极 99，国服满级就是 99——派上去经验全蒸发，"
                    "练级别打特级；想冲评价再派满级极刀队。")
        return (f"{plan['difficulty']}没有够线的非满级刀"
                f"（{plan['line_note']}），换个难度看看。")
    lowest = min(c["level"] for c in main)
    msg = (f"{plan['difficulty']}：主队 {len(main)} 振非满级"
           f"（最低 Lv.{lowest}），支援队长 {len(support)} 位。")
    if plan["status"] == "partial":
        msg += "不满 6 振触发不了连击，垫刀方案在名单里。"
    return msg


def _summary_message(plans: dict, headline: str | None,
                     inventory: dict) -> str:
    if headline:
        plan = plans[headline]
        lowest = min(c["level"] for c in plan["main"])
        msg = (f"强化计划练级队排好了：主刷【{headline}】，主队 "
               f"{len(plan['main'])} 振非满级（最低 Lv.{lowest}），"
               f"支援队长 {len(plan['support'])} 位。")
        if plan["status"] == "partial":
            msg += "够线的刀不满 6 振，连击触发不了，名单里附了满级垫刀。"
    else:
        msg = "四个难度都凑不出够线的非满级刀，先去初级练起来再说。"
    if plans["特级"]["status"] == "empty":
        msg += "特级是满级极 99 的天下，练级别去那儿。"
    if inventory.get("unleveled"):
        msg += f"另有 {inventory['unleveled']} 振等级没读出来，没参与推荐。"
    return msg

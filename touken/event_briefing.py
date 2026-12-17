"""活动开幕参谋：喂活动参数和刀帐，输出编队/刀装/控花简报。

纯函数模块：不碰游戏画面、不碰网络，和 advisor.py 一个模子。
编队偏好见 data/event_briefing_rules.json，环境修正由 battlefield 统一解释。

活动参数靠人喂（每期三分钟）：加成刀、伤害类型、战场类型、地图点数、
建议等级。自动读公告不在本模块范围内。
"""
from __future__ import annotations

import json
from collections import Counter
from pathlib import Path

from .battlefield import Battlefield, RANGED

_RULES_PATH = Path(__file__).resolve().parent / "data" / "event_briefing_rules.json"
_GUIDE_PATH = Path(__file__).resolve().parent / "data" / "event_guide.json"

DAMAGE_TYPES = ("virtual", "real")
BATTLE_TYPES = ("day", "night", "indoor", "mixed")
INJURY_ORDER = {None: 0, "轻伤": 1, "中伤": 2, "重伤": 3}

# 加成刀评级线：达到建议等级即「带得动」；差 20 级以内算「勉强」
_BONUS_MARGINAL_GAP = 20


def load_rules(path: Path | None = None) -> dict:
    """读规则表；文件缺失或损坏就 ValueError——规则表是正式资源，坏了要喊出来。"""
    path = Path(path) if path else _RULES_PATH
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise ValueError(f"活动参谋规则表读不出来：{exc}") from exc
    if not isinstance(data, dict) or "troops" not in data or "fatigue" not in data:
        raise ValueError("活动参谋规则表格式不对（缺 troops/fatigue）")
    return data


def load_guide(path: Path | None = None) -> dict:
    """读攻略库（活动+合战场参数与要点）；文件缺失或损坏就 ValueError。

    攻略库是正式资源，坏了要喊出来——前端拿到 500 如实告诉玩家，
    不许拿空列表装没事。
    """
    path = Path(path) if path else _GUIDE_PATH
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise ValueError(f"活动参谋攻略库读不出来：{exc}") from exc
    if not isinstance(data, dict) or not isinstance(data.get("entries"), list):
        raise ValueError("活动参谋攻略库格式不对（缺 entries）")
    return data


def _validate_event(event: dict) -> dict:
    if not isinstance(event, dict):
        raise ValueError("活动参数得是个字典")
    name = str(event.get("name") or "").strip()
    if not name:
        raise ValueError("活动得有个名字")
    damage = event.get("damage")
    if damage not in DAMAGE_TYPES:
        raise ValueError("伤害类型得填 virtual（虚拟伤害）或 real（真伤）")
    battle = event.get("battle")
    if battle not in BATTLE_TYPES:
        raise ValueError("战场类型得填 day/night/indoor/mixed 之一")
    points = event.get("map_points")
    if points is not None:
        if not isinstance(points, int) or isinstance(points, bool) or not 1 <= points <= 99:
            raise ValueError("地图点数得是 1~99 的整数（不知道就别填）")
    level = event.get("recommended_level")
    if level is not None:
        if not isinstance(level, int) or isinstance(level, bool) or not 1 <= level <= 99:
            raise ValueError("建议等级得是 1~99 的整数（不知道就别填）")
    bonus = event.get("bonus_swords") or []
    if not isinstance(bonus, list) or not all(isinstance(b, str) and b.strip() for b in bonus):
        raise ValueError("加成刀得是一串名字")
    return {
        "name": name,
        "damage": damage,
        "battle": battle,
        "map_points": points,
        "recommended_level": level,
        "bonus_swords": [b.strip() for b in bonus],
        "notes": str(event.get("notes") or "").strip()[:200],
    }


def _normalize_roster(roster: list[dict], *, default_form="normal") -> list[dict]:
    """刀帐条目清洗：缺等级/刀种的条目丢掉（不知道就是不知道），返回干净列表。"""
    clean = []
    for item in roster or []:
        if not isinstance(item, dict):
            continue
        name = str(item.get("name") or "").strip()
        stype = str(item.get("type") or "").strip()
        level = item.get("level")
        if not name or not stype or type(level) is not int or level < 1:
            continue
        form = item.get("form", default_form)
        fatigue = item.get("fatigue")
        injury = item.get("injury")
        clean.append({
            "name": name,
            "type": stype,
            "level": level,
            "form": form if form in ("kiwame", "normal") else "unknown",
            "fatigue": fatigue if isinstance(fatigue, (int, float)) else None,
            "injury": injury if injury in INJURY_ORDER else None,
            "slots": item.get("slots") if isinstance(item.get("slots"), int) else None,
            **({"gear": item["gear"]} if isinstance(item.get("gear"), (list, tuple)) else {}),
            **({"horse_bonus": item["horse_bonus"]} if type(item.get("horse_bonus")) in (int, float) else {}),
        })
    return clean


# ── 加成刀评估 ──


def _judge_bonus_sword(name: str, owned: dict | None, event: dict, field: Battlefield) -> dict:
    verdict = {"name": name, "owned": owned is not None,
               "level": None, "form": None, "verdict": "missing", "reason": "刀帐里没有这把"}
    if owned is None:
        return verdict
    verdict.update({"level": owned["level"], "form": owned["form"]})
    recommended = field.levels.get(owned["form"]) if field.levels else event["recommended_level"]
    if event["damage"] == "virtual":
        verdict["verdict"] = "free"
        verdict["reason"] = "虚拟伤害活动，多少级都能带，白嫖加成不受伤"
        return verdict
    if recommended is None:
        verdict["verdict"] = "unknown"
        verdict["reason"] = "没有该形态的参考等级，真伤战场请先核实"
        return verdict
    if owned["level"] >= recommended:
        verdict["verdict"] = "carry"
        verdict["reason"] = f"{owned['level']} 级 ≥ 建议 {recommended} 级，带得动"
    elif owned["level"] >= recommended - _BONUS_MARGINAL_GAP:
        verdict["verdict"] = "marginal"
        verdict["reason"] = (f"{owned['level']} 级，差建议等级 "
                             f"{recommended - owned['level']} 级，能带但放后排吃经验")
    else:
        verdict["verdict"] = "burden"
        verdict["reason"] = (f"{owned['level']} 级，差建议等级太多；"
                             "真伤活动带它是白带，还会拖累队伍")
    return verdict


# ── 编队建议 ──


def _suggest_formation(event: dict, roster: list[dict], rules: dict, profile: dict,
                       field: Battlefield) -> dict:
    templates = rules["formation_templates"]
    battle = event["battle"]
    if field.place == "屋内" or field.time == "夜":
        template = templates["night_indoor"]
    elif field.time in ("昼", "朝", "夕"):
        template = templates["day"]
    elif battle == "mixed":
        template = templates["mixed"]
    else:  # night / indoor
        template = templates["night_indoor"]

    wanted = profile.get("types", template["types"])
    # 无伤或轻伤才进编队候选；中伤以上直接不建议上阵
    candidates = [r for r in roster
                  if r["type"] in wanted and INJURY_ORDER.get(r["injury"], 0) <= 1]
    recommended = event["recommended_level"]
    if profile:
        candidates = [r for r in candidates if r["fatigue"] is None or r["fatigue"] >= 20]
        prefer_kiwame = (recommended or 0) >= profile["kiwame_priority_level"]
        preferred_type = profile["preferred_type"]
        candidates.sort(key=lambda r: (
            recommended is not None and r["level"] < recommended,
            prefer_kiwame and r["form"] != "kiwame",
            r["type"] != preferred_type,
            -(r["fatigue"] if r["fatigue"] is not None else -1),
            -r["level"],
            r["name"],
        ))
    else:
        def priority(row):
            meets = field.meets_level(row["form"], row["level"])
            return (meets is not True, row["form"] == "unknown",
                    "kiwame" in field.levels and row["form"] != "kiwame",
                    -row["level"], row["name"])

        candidates.sort(key=priority)
    # 同名刀只占一个位置，保留该刀在本次排序中最靠前的一振。
    unique = {}
    for sword in candidates:
        unique.setdefault(sword["name"], sword)
    candidates = list(unique.values())
    slots = template.get("slots", {}) if not profile else {}
    if slots:
        preferred = [r for kind, count in slots.items()
                     for r in [s for s in candidates if s["type"] == kind][:count]]
        candidates = preferred + [r for r in candidates if r not in preferred]
    candidates = candidates[:6]

    note = profile.get("note", template["note"])
    if slots and Counter(r["type"] for r in candidates) != slots:
        note = f"{note}。刀帐可用候选按实际刀种补位。"

    kiwame_tanto = [r for r in roster if r["type"] == "短刀" and r["form"] == "kiwame"]
    line = {
        "template_note": note,
        "wanted_types": [profile["preferred_type"]] if profile else wanted,
        "candidates": candidates,
        "train_note": None,
    }
    if kiwame_tanto and rules["formation_templates"]["train"]["kiwame_tanto_universal"]:
        line["train_note"] = rules["formation_templates"]["train"]["note"]
    return line


# ── 刀装建议 ──


def _suggest_troops(roster: list[dict], rules: dict, *, field: Battlefield,
                    enemy_fast_spear: bool = False) -> list[dict]:
    table = rules["troops"]
    advice = []
    for sword in roster:
        tree = table.get(sword["type"])
        if not tree:
            continue
        need_flower = (sword["fatigue"] is not None and sword["fatigue"] < 50)
        for rule in tree:
            cond = rule["condition"]
            hit = (
                cond == "always"
                or (cond == "need_flower" and need_flower)
                or (cond == "enemy_fast_spear" and enemy_fast_spear)
            )
            if hit:
                troop = {"投石": "投石兵"}.get(rule["troop"], rule["troop"])
                if troop in RANGED and field.ranged(troop) is False:
                    continue
                advice.append({"name": sword["name"], "type": sword["type"],
                               "troop": rule["troop"], "why": rule["why"]})
                break
    return advice


# ── 控花建议 ──


def _suggest_flower(event: dict, rules: dict) -> list[str]:
    ctrl = rules["flower_control"]
    fatigue = rules["fatigue"]
    tips = []
    points = event["map_points"]
    if points is None:
        tips.append("地图点数没填：点数 ≥5 的图才有控花操作空间，<5 的图直接摆烂薙刀一带五。")
        return tips
    if points < ctrl["min_map_points"]:
        tips.append(f"这图只有 {points} 个点，控不了花——薙刀一带五摆烂，或者别管花了。")
        return tips
    for rule in ctrl["rules"]:
        if rule["when"] != "地图点数<5":
            tips.append(f"{rule['when']}：{rule['do']}")
    tips.append(ctrl["archer_rule"])
    reflower = fatigue["reflower"]
    tips.append(f"花掉了去 {reflower['solo_map']} 刷：A 胜 +{reflower['a_win_gain']} / "
                f"S 胜 +{reflower['s_win_gain']}；活动期 {'/'.join(reflower['event_spots'])} 可整队刷。")
    return tips


# ── 状态警告 ──


def _warnings(roster: list[dict]) -> list[str]:
    warnings = []
    for sword in roster:
        if INJURY_ORDER.get(sword["injury"], 0) >= 2:
            warnings.append(f"{sword['name']} {sword['injury']}：先进手入，别进编队。")
        elif sword["fatigue"] is not None and sword["fatigue"] < 20:
            warnings.append(f"{sword['name']} 黄脸/红脸（疲劳 {int(sword['fatigue'])}）："
                            "先刷花或歇着，别硬拉上阵。")
    return warnings


# ── 主入口 ──


def build_briefing(event: dict, roster: list[dict], *,
                   rules: dict | None = None,
                   enemy_fast_spear: bool = False) -> dict:
    """生成开幕简报。event 见 _validate_event；roster 见 _normalize_roster。"""
    rules = rules or load_rules()
    raw = event
    event = _validate_event(raw)
    field = Battlefield.from_event(raw, node=raw.get("battlefield_node"))
    roster = _normalize_roster(roster, default_form="unknown" if field.levels else "normal")
    profile = next((profile for name, profile in rules.get("event_profiles", {}).items()
                    if name in event["name"]), {})

    by_name = {}
    for sword in roster:
        by_name.setdefault(sword["name"], sword)

    bonus = [_judge_bonus_sword(name, by_name.get(name), event, field)
             for name in event["bonus_swords"]]
    formation = _suggest_formation(event, roster, rules, profile, field)
    troops = _suggest_troops(formation["candidates"] or roster, rules, field=field,
                             enemy_fast_spear=enemy_fast_spear)
    flower = profile.get("flower") or _suggest_flower(event, rules)
    warnings = _warnings(roster)
    disabled = [kind for kind in RANGED if field.ranged(kind) is False]
    if disabled:
        warnings.append("、".join(disabled) + "不能发动远战，刀装仍能提供防护。")

    carry = sum(1 for b in bonus if b["verdict"] in ("carry", "free"))
    missing = sum(1 for b in bonus if b["verdict"] == "missing")
    if profile and event["recommended_level"] is not None:
        picked = formation["candidates"]
        average = (f"，候选平均 {sum(r['level'] for r in picked) / len(picked):.1f} 级"
                   if picked else "")
        head = f"建议平均等级 {event['recommended_level']}，已选 {len(picked)} 振{average}。"
    elif not event["bonus_swords"]:
        head = f"「{event['name']}」本期没填加成刀，编队按战场类型走。"
    elif missing == len(bonus):
        head = f"「{event['name']}」的加成刀你一把都没有，安心灵活编队。"
    else:
        head = f"「{event['name']}」加成刀 {carry}/{len(bonus)} 把能上场，详细看下面。"

    if field.difficulty:
        head += " " + field.describe(()) + "。"
    return {
        "event": event,
        "battlefield": field.assess(formation["candidates"]),
        "summary": head,
        "bonus": bonus,
        "formation": formation,
        "troops": troops,
        "flower": flower,
        "warnings": warnings,
    }

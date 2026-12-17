"""Read-only formation rehearsal using the supplied roster and equipment."""
from collections import Counter
from contextlib import closing
from dataclasses import dataclass
import json
import sqlite3
import time

from touken import event_briefing, sword_db, youzu_log
from touken.battlefield import Battlefield
from touken.client_equipment import EQUIPMENT_NAMES
from touken.formation_plan import plan_moves
from touken.runtime_paths import LOG_DIR
from touken.team_state import tactical_roles
from .activity_automation import PROFILES, _number, troop_capacity


def recent_troops(since, path=None):
    """A party-only update can omit bench equipment. Match by instance, newest first."""
    path = path or LOG_DIR / "telemetry.db"
    result = {}
    try:
        with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True, timeout=0.05)) as db:
            rows = db.execute(
                "SELECT payload FROM events WHERE script='youzu_log' AND event_type='game_assets.captured' "
                "AND ts BETWEEN ? AND ? ORDER BY ts DESC, id DESC LIMIT 12", (since, time.time()))
            for payload, in rows:
                for row in json.loads(payload).get("equip", []):
                    sid = _number(row.get("serial_id"))
                    if not sid or sid in result:
                        continue
                    kind, name = EQUIPMENT_NAMES.get(_number(row.get("equip_id")), (None, None))
                    result[sid] = name if kind == "troop" and _number(row.get("soldier")) else None
    except (sqlite3.Error, ValueError, AttributeError, TypeError):
        return {}
    return result


@dataclass(frozen=True)
class Candidate:
    serial: str
    name: str
    form: str
    kind: str
    level: int
    fatigue: int
    gear: tuple
    mounted: bool | None = None

    @property
    def label(self):
        return self.name + ("·极" if self.form == "kiwame" else "")


def _pool(swords, troops, blacklist):
    candidates, protected = {}, set()
    identities = Counter()
    for serial, row in swords.items():
        found = sword_db.find_game_sword(_number(row.get("sword_id")))
        if not found:
            continue
        _, info, form = found
        name = info.get("name_zh") or info["name"]
        kind = {"脇差": "胁差"}.get(info["type"], info["type"])
        hp, maximum = _number(row.get("hp")), _number(row.get("hp_max"))
        fatigue, level = _number(row.get("fatigue")), _number(row.get("level"))
        identities[name, form, level] += 1
        injury = youzu_log.injury_tier(hp, maximum)
        if injury == "重伤" or (injury and name in blacklist) or (
                injury == "中伤" and tactical_roles(kind, form, "medium")):
            protected.add(serial)
        if not hp or hp != maximum or not 20 <= fatigue <= 100 or not level:
            continue
        count = troop_capacity(info, form)
        gear = tuple(troops.get(_number(row.get(f"equip_serial_id{i}"))) for i in range(1, count + 1))
        if gear and all(gear):
            horse = row.get("horse_serial_id", "unknown")
            horse_id = 0 if horse is None else _number(horse, -1)
            mounted = None if horse_id < 0 else horse_id > 0
            candidates[serial] = Candidate(serial, name, form, kind, level, fatigue, gear, mounted)
    return candidates, protected, identities


def _choose(pool, current, team, identities, minimum, strategy, profile, field):
    occupants = set(current.values())
    own = {s for (t, _), s in current.items() if t == team}
    choices = []
    for c in pool.values():
        if c.serial not in own and (c.serial in occupants or identities[c.name, c.form, c.level] != 1):
            continue
        if field.levels:
            if field.meets_level(c.form, c.level) is not True:
                continue
        elif c.level < minimum:
            continue
        if strategy == "极短满远程":
            if c.kind != "短刀" or c.form != "kiwame" or not all(
                    field.ranged(g) is True for g in c.gear):
                continue
        elif strategy == "三槽极太刀":
            if c.kind != "太刀" or c.form != "kiwame" or len(c.gear) != 3 or field.effects(c.kind):
                continue
        elif c.kind not in profile["types"]:
            continue
        choices.append(c)
    choices.sort(key=lambda c: ("夜战削弱" in field.effects(c.kind), c.serial not in own,
                                c.kind != profile["preferred_type"],
                                -c.level, -c.fatigue, c.name, c.serial))
    # Keep five escorts under the same field rules. Reserve one training
    # position before minimizing swaps, even if six max-level swords are ready.
    training = [c for c in choices if c.level < 99]
    chosen = {}
    if training:
        learner = min(training, key=lambda c: (c.serial not in own, c.level, -c.fatigue, c.serial))
        chosen[learner.name] = learner
    for c in choices:
        chosen.setdefault(c.name, c)
        if len(chosen) == 6:
            return list(chosen.values())


def _project(current, team, chosen):
    """Retain existing positions. Only fill vacated slots from the bench."""
    keep = {c.serial for c in chosen}
    slots = {i: s for (t, i), s in current.items() if t == team and s in keep}
    new = [c.serial for c in chosen if c.serial not in slots.values()]
    slots.update(zip(sorted(set(range(1, 7)) - slots.keys()), new))
    moves = plan_moves(current, team, slots, {team})
    for move in moves:
        current = move.after(current)
    return current, moves


def _mode(node, hyakki):
    kind, params = node["type"], node["params"]
    if kind == "yosari" or kind == "daily_sortie" and params.get("sortie_mode") == "yosari":
        return "异去"
    if kind == "auto_activity" and hyakki:
        return "百鬼夜行"


def _reserved(remaining, hyakki):
    """A projected swap must not change a later fixed lineup."""
    reserved = set()
    for node in remaining:
        if _mode(node, hyakki):
            continue
        params = node["params"]
        reserved.add(_number(params.get("team_no")))
        if node["type"] == "expedition":
            reserved.update(t for t in range(2, 6) if params.get(f"enabled_{t}") in (True, "true"))
        if node["type"] == "hyakki":
            reserved.add(1)
    return reserved


_EXPAND_AFTER = 5
_MAX_LEARNERS = 3


def _learned(history, node, pool, current, team, identities, swords, field):
    """Newest first. Rehearse exact parties only, then at most one new learner."""
    positions = {s: pos for pos, s in current.items()}
    groups = {}
    failures = []
    seen = set()
    for index, row in enumerate(history):
        if row["node"] != node or row["receipt_key"] in seen:
            continue
        seen.add(row["receipt_key"])
        key = tuple((m["serial"], m["sword_id"], tuple(m["gear"]), m["horse"])
                    for m in row["members"])
        groups.setdefault(key, []).append((index, row))
        if not row["clean"]:
            failures.append((index, {m["serial"] for m in row["members"]}))

    for key, records in groups.items():
        if len(key) != 6 or len({s for s, *_ in key}) != 6:
            continue
        streak = []
        for _, r in records:
            if r["clean"] is not True:
                break
            streak.append(r["receipt_key"])
        if not streak:
            continue
        members = []
        for slot, m in enumerate(records[0][1]["members"], 1):
            serial = m["serial"]
            c = pool.get(serial)
            if not c or c.kind != "短刀" or c.form != "kiwame" or c.level < m["level"]:
                break
            if serial in positions:
                if positions[serial] != (team, slot):
                    break
            elif identities[c.name, c.form, c.level] != 1:
                break
            row = swords[serial]
            gear = tuple(EQUIPMENT_NAMES.get(i, (None, None))[1] for i in m["gear"] if i)
            if (_number(row["sword_id"]) != m["sword_id"] or gear != c.gear
                    or _number(row.get("horse_serial_id")) != m["horse"]
                    or not all(field.ranged(g) is True for g in gear)):
                break
            members.append(c)
        count = sum(c.level < 99 for c in members)
        if len({c.name for c in members}) != 6 or not 1 <= count <= _MAX_LEARNERS:
            continue
        yield members, streak, False
        if len(streak) < _EXPAND_AFTER or count >= _MAX_LEARNERS:
            continue
        # Changing a different escort does not erase a failed expansion.
        original = {c.serial for c in members}
        if any(i < records[_EXPAND_AFTER - 1][0] and len(original & failed) >= 5 for i, failed in failures):
            continue
        trial = _extra_learner(pool, positions, identities, members, field, history, node)
        if trial:
            yield trial, streak, True


def _extra_learner(pool, positions, identities, members, field, history, node):
    names = {v.name for v in members}
    known = {frozenset(m["serial"] for m in r["members"]) for r in history if r["node"] == node}
    bench = sorted((c for c in pool.values() if c.serial not in positions and c.name not in names
                    and c.kind == "短刀" and c.form == "kiwame" and c.level < 99
                    and field.meets_level(c.form, c.level) and identities[c.name, c.form, c.level] == 1),
                   key=lambda x: (x.level, -x.fatigue, x.serial))
    for index in range(5, 0, -1):
        # Keep the captain and all demonstrated learners. Only suggest a bench
        # replacement meeting the normal field threshold and matching ranged gear.
        escort = members[index]
        if escort.level < 99:
            continue
        for c in bench:
            if c.gear != escort.gear:
                continue
            trial = members.copy()
            trial[index] = c
            if frozenset(v.serial for v in trial) not in known:
                return trial


def _cost(node):
    p = node["params"]
    if node["type"] == "auto_activity":
        return dict(runs=1, unit="通行令牌", auto_refill=False)
    daily = node["type"] == "daily_sortie"
    runs = p.get("yosari_runs", 1) if daily else p.get("runs") or p.get("loops", 1)
    refill = p.get("yosari_auto_refill" if daily else "auto_refill", False)
    return dict(runs=_number(runs, 1), unit="提灯", auto_refill=refill in (True, "true", "1", "on", "yes"))


def simulate(plan, state, troops, *, hyakki, blacklist=(), managed=(), history=(), decisions=None):
    """Return explanations and proposed slot changes, keeping the original archive intact."""
    teams = state["formation"]["teams"]
    swords = state["swords"]
    current, ready = {}, set()
    for number, row in teams.items():
        if set(row["slots"]) != set("123456"):
            return ["部队名单不全，暂不试排"]
        for slot, serial in row["slots"].items():
            if serial:
                current[int(number), int(slot)] = str(serial)
        if row.get("home") is True and all(row["slots"].values()):
            ready.add(int(number))
    if len(set(current.values())) != len(current) or not set(current.values()) <= swords.keys():
        return ["编队和刀帐未对齐，暂不试排"]
    if any(n["type"] == "apply_formation_preset" or
           str(n["params"].get("team_no", "")).startswith("preset:") for n in plan):
        return ["安排中有指定编队，保留预设，不另调人"]
    profile = event_briefing.load_rules()["event_profiles"]["百鬼夜行"]
    guides = {e["id"]: e for e in event_briefing.load_guide()["entries"]}
    pool, protected, identities = _pool(swords, troops, blacklist)
    ready -= set(managed) | {t for (t, _), s in current.items() if s in protected}
    result = []
    previous = None
    for i, node in enumerate(plan):
        mode = _mode(node, hyakki)
        if not mode:
            previous = None
            continue
        params = node["params"]
        is_map = mode == "异去"
        requested = _number(params.get("team_no", 3)) if is_map else 1
        map_no = params.get("yosari_map_no" if node["type"] == "daily_sortie" else "map_no", 1)
        node_id = f"1-{map_no}" if is_map else None
        if is_map and node_id not in guides["yosari"]["battlefield_nodes"]:
            result.append("异去目前只试排 1-3、1-4，其他地图保留原安排")
            previous = None
            continue
        guide = guides["yosari" if is_map else PROFILES["hyakki"][0]]
        field = Battlefield.from_event(guide, node=node_id)
        strategies = ("极短满远程", "三槽极太刀") if is_map else ("低难度丙，满装六振",)
        reserved = _reserved(plan[i+1:], hyakki)
        next_hyakki = (is_map and i + 1 < len(plan) and 1 in ready
                       and _mode(plan[i+1], hyakki) == "百鬼夜行")

        def followup_cost(lineup):
            if not next_hyakki:
                return 0
            next_guide = guides[PROFILES["hyakki"][0]]
            followup = _choose(pool, lineup, 1, identities, next_guide["recommended_level"],
                               "百鬼夜行", profile, Battlefield.from_event(next_guide))
            if not followup:
                return None
            _, swaps = _project(lineup, 1, followup)
            return None if swaps and 1 in reserved else len(swaps)

        original_cost = followup_cost(current)
        options = []
        for team in sorted(ready if is_map else ready & {1}):
            choices = []
            for rank, strategy in enumerate(strategies):
                chosen = _choose(pool, current, team, identities, guide["recommended_level"],
                                 strategy, profile, field)
                if chosen:
                    choices.append((rank, strategy, chosen, [], False))
            if is_map:
                for members, evidence, trial in _learned(
                        history, node_id, pool, current, team, identities, swords, field):
                    choices.append((0, strategies[0], members, evidence, trial))
            for rank, strategy, chosen, evidence, trial in choices:
                if trial and params.get("delegate_fallback"):
                    continue
                projected, moves = _project(current, team, chosen)
                if moves and team in reserved:
                    continue
                later = followup_cost(projected)
                if later is None and original_cost is not None:
                    continue
                training = any(c.level < 99 for c in chosen)
                learned = sum(c.level < 99 for c in chosen) if evidence else 0
                prefer_intact = bool(params.get("delegate_fallback") and moves)
                score = (later is None, prefer_intact, not training, -learned, trial, len(moves) + (later or 0),
                         rank, team != requested, team)
                options.append((score, strategy, projected, moves, evidence, trial))
        if not options:
            result.append(f"{mode}没有找到满足练度、刀装及占用条件的完整队伍，保留原安排")
            previous = None
            continue
        before = current
        score, strategy, current, moves, evidence, trial = min(options, key=lambda o: o[0])
        team = score[-1]
        members = [pool[current[team, slot]] for slot in range(1, 7)]
        prefix = f"{mode}{' ' + node_id if is_map else ''} 建议用部队{team}（{strategy}）"
        if requested != team:
            prefix += f"，保留原定部队{requested}"
        if previous == team and not moves:
            result.append(prefix + "，沿用上一步六振，出阵前须复核战损、气力和刀装")
        else:
            changed = {m.dest[1] for m in moves}
            kept = "、".join(c.label for slot, c in enumerate(members, 1) if slot not in changed)
            changes = "、".join(f"{m.dest[1]}号位换{pool[m.serial].label}" for m in moves)
            result.append(prefix + (f"，{changes}" if moves else "，无需换人")
                          + (f"。留队成员有{kept}" if kept else ""))
        previous = team
        learners = [f"{c.label} {c.level}级" for c in members if c.level < 99]
        if learners:
            result[-1] += "。可练级成员有" + "、".join(learners)
        elif is_map:
            result[-1] += "。本队已满级，仅适合刷掉落"
        if is_map:
            result[-1] += "。" + field.describe(g for c in members for g in c.gear)
            if field.horse_factor and all(c.mounted is not None for c in members):
                result[-1] += f"，其中{sum(c.mounted for c in members)}振已骑乘"
        if evidence:
            result[-1] += f"。{'原阵容' if trial else '同阵容'}在本图连续无损{len(evidence)}圈"
            if trial:
                result[-1] += "，可多带一振试一圈，新阵容尚未验证"
            elif len(evidence) < _EXPAND_AFTER:
                result[-1] += "，样本少，先按原人数试练"
            if any(not field.meets_level(c.form, c.level) for c in members):
                result[-1] += "，有成员低于参考等级"
        if decisions is not None:
            decisions.append(dict(step=i+1, mode=mode, node=node_id, team=team, requested=requested,
                                  before=[before[team, j] for j in range(1, 7)],
                                  after=[c.serial for c in members], learners=len(learners),
                                  reason=result[-1], evidence=evidence, trial=trial, cost=_cost(node)))
        if not is_map and params.get("restore_formation", True) is True:
            current = before
            previous = None
    return result

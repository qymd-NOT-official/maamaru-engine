"""Shared, advisory battlefield rules for both clients. Never authorizes departure.

References: https://wikiwiki.jp/toulove/合戦場一覧 and
https://wikiwiki.jp/toulove/戦闘について . Levels refer to a boss clear, not farming odds.
"""
from dataclasses import dataclass

LEVELS = {
    1: {"normal": 10}, 2: {"normal": 25}, 3: {"normal": 50}, 4: {"normal": 75},
    5: {"normal": 90, "kiwame": 35}, 6: {"kiwame": 40}, 7: {"kiwame": 50},
    8: {"kiwame": 65}, 9: {"kiwame": 80}, 10: {"kiwame": 90},
}
RANGED = ("投石兵", "弓兵", "铳兵")
HORSE = {"有效": 1, "减半": 0.5, "无效": 0}
LARGE = {"太刀", "大太刀", "枪", "薙刀"}


@dataclass(frozen=True)
class Battlefield:
    difficulty: int | None = None
    time: str | None = None
    place: str | None = None
    weather: str | None = None
    horse: str | None = None
    no_ranged: bool = False

    @classmethod
    def from_event(cls, event, *, node=None, overrides=None):
        """Explicit node conditions supersede defaults. Absent facts stay unknown."""
        raw = event.get("battlefield", {})
        if not isinstance(raw, dict) or overrides is not None and not isinstance(overrides, dict):
            raise ValueError("战场条件应为一组字段")
        nodes = event.get("battlefield_nodes", {})
        if not isinstance(nodes, dict) or (node is not None and
                (not isinstance(node, str) or not isinstance(nodes.get(node), dict))):
            raise ValueError("战场分段没有对应资料")
        data = {**raw, **nodes.get(node, {}), **(overrides or {})}
        legacy = event.get("battle")
        data.setdefault("time", {"day": "昼", "night": "夜"}.get(legacy))
        if legacy == "indoor":
            data.setdefault("place", "屋内")
        difficulty = data.get("difficulty")
        if difficulty is not None and (type(difficulty) is not int or difficulty not in LEVELS):
            raise ValueError("战场难度应为 1 到 10")
        for key, allowed in (("time", ("昼", "夜", "朝", "夕")), ("place", ("屋内", "屋外", "市街")),
                             ("weather", ("晴", "雨", "雾雨")), ("horse", tuple(HORSE))):
            if data.get(key) is not None and data[key] not in allowed:
                raise ValueError(f"战场条件 {key} 无法识别")
        if type(data.get("no_ranged", False)) is not bool:
            raise ValueError("远战限制应为开关")
        if data.keys() - cls.__dataclass_fields__.keys():
            raise ValueError("存在未知战场条件")
        return cls(**data)

    @property
    def levels(self):
        return LEVELS.get(self.difficulty, {})

    @property
    def horse_factor(self):
        if self.horse is not None:
            return HORSE[self.horse]
        return {"屋内": 0, "市街": 0.5, "屋外": 1}.get(self.place)

    def horse_bonus(self, bonus):
        factor = self.horse_factor
        if factor == 0:
            return 0
        if factor is None or type(bonus) not in (int, float):
            return None
        return bonus * factor

    def ranged_factor(self, name):
        """Only the ranged attack is affected. Keep armor and stat bonuses."""
        if not isinstance(name, str) or not name:
            return None
        kind = name.split("·")[0]
        if kind not in RANGED or self.no_ranged:
            return 0
        if kind == "铳兵":
            return {"晴": 1, "雨": 0, "雾雨": 0.5}.get(self.weather)
        if self.place is None:
            return None
        return 0 if self.place == "屋内" else 1

    def ranged(self, name):
        factor = self.ranged_factor(name)
        return None if factor is None else factor > 0

    def describe(self, gear):
        parts = [value for value in (self.time, self.place, self.weather) if value]
        if self.horse_factor is not None:
            parts.append("马匹" + {0: "无效", 0.5: "减半", 1: "有效"}[self.horse_factor])
        if self.difficulty:
            parts.insert(0, f"难度{self.difficulty}")
        if self.levels:
            parts.append("或".join(f"{'极' if f == 'kiwame' else '初始'}{n}级以上"
                                 for f, n in self.levels.items()) + "供参考")
        attacks = [self.ranged_factor(g) for g in gear if g.split("·")[0] in RANGED]
        if attacks:
            if None in attacks:
                parts.append("部分远战条件待确认")
            else:
                parts.append(f"可远战{sum(bool(a) for a in attacks)}/{len(attacks)}格")
                if 0.5 in attacks:
                    parts.append("雾雨下铳兵远战伤害减半")
        return "、".join(parts)

    def effects(self, kind):
        kind = {"脇差": "胁差", "槍": "枪", "剣": "剑"}.get(kind, kind)
        effects = []
        if self.time == "夜":
            if kind in LARGE:
                effects.append("夜战削弱")
            elif kind in ("短刀", "胁差", "打刀", "剑"):
                effects.append("夜战强化")
        if self.place == "屋内" and kind in LARGE:
            effects.append("屋内打击降低")
            if kind in ("大太刀", "薙刀"):
                effects.append("改为单体攻击")
        return effects

    def level_status(self, form, level):
        reached = self.meets_level(form, level)
        if reached is not None:
            return "达到参考等级" if reached else "低于参考等级"
        if not self.levels or form not in ("normal", "kiwame") or type(level) is not int:
            return "未知"
        return "未列参考等级"

    def meets_level(self, form, level):
        if form not in ("normal", "kiwame") or form not in self.levels or type(level) is not int:
            return None
        return level >= self.levels[form]

    def assess(self, members):
        """Explain the contribution of each member without claiming a win rate."""
        rows = []
        for member in members:
            gear = member.get("gear")
            attacks = [self.ranged_factor(g) for g in gear] if gear is not None else None
            rows.append({"name": member["name"], "level_status": self.level_status(
                member.get("form"), member.get("level")), "effects": self.effects(member["type"]),
                "horse_bonus": self.horse_bonus(member.get("horse_bonus")),
                "ranged_factors": attacks})
        return {"difficulty": self.difficulty, "recommended": dict(self.levels),
                "time": self.time, "place": self.place, "weather": self.weather,
                "horse_factor": self.horse_factor,
                "ranged_factors": {k: self.ranged_factor(k) for k in RANGED}, "members": rows}

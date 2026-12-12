"""从整条工作流推导预设换人时不能借用的队伍。"""
from touken import custom_formations
from touken.formation_plan import Conflict

CROSS_TEAM = {"key": "allow_cross_team", "type": "toggle", "label": "允许跨队调人",
              "default": False, "help": "可从待命队调走队员，也可借空队换位。保留其他队长和后续任务用队。"}
PRESET = {"apply_formation_preset", "jp-formation-preset"}


def reservations(steps, registry, *, jp=False):
    if not any(kind in PRESET and params.get("allow_cross_team") is True
               for kind, params in steps):
        return {}
    if jp:
        from touken.jp_formation_preset import selection_key
        records = {selection_key(p): p for p in custom_formations.load_formations("jp") if p.get("id")}
        protected = set()
    else:
        from .scheduler import managed_teams
        records = {p["id"]: p for p in custom_formations.load_formations()}
        protected = set(managed_teams())
    result = {}
    presets = {}
    for i in reversed(range(len(steps))):
        kind, params = steps[i]
        defaults = {f["key"]: f.get("default") for f in registry[kind].get("params", [])}
        values = {**defaults, **params}
        team = str(values.get("team_no", ""))
        if team in ("1", "2", "3", "4", "5"):
            protected.add(int(team))
        if kind == "hyakki" or (kind in ("jp-pumpkin", "daily_sortie") and not team):
            protected.add(1)
        if kind == "expedition":
            protected.update(t for t in range(2, 6) if values.get(f"enabled_{t}") in (True, "true"))
        if kind not in PRESET and not team.startswith("preset:"):
            continue
        key = values.get("preset_id") if kind in PRESET else team[7:]
        record = records.get(key)
        if not record:
            raise Conflict(f"第{i+1}步的部队预设已变化，请重新选择")
        dest = int(record["target_team"])
        if kind in PRESET and values.get("allow_cross_team") is True:
            result[i] = frozenset(protected)
        presets[i] = record
        protected.add(dest)

    # 只追踪预设明确占用的位置。中途换走的成员已释放，不再与后面的步骤冲突。
    occupied = {}
    for i in sorted(presets):
        record = presets[i]
        dest = int(record["target_team"])
        for slot in record["slots"]:
            occupied.pop((dest, slot), None)
        for slot, row in record["slots"].items():
            oid = row.get("observation_id")
            if not isinstance(oid, str) or not oid.startswith(("jp:", "youzu:")):
                continue
            previous = next((pos for pos, (_, member) in occupied.items() if member == oid), None)
            if previous:
                source, index = previous
                earlier, _ = occupied.pop(previous)
                if source != dest and (i not in result or source in result[i] or str(index) == "1"):
                    raise Conflict(f"第{earlier+1}步第{source}部队{index}号位与第{i+1}步要用同一振，"
                                   "该位置不能调走，请调整预设或顺序")
            occupied[dest, slot] = (i, oid)
    return result

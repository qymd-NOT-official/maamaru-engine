"""Player control survives a panel restart. Only an explicit handback releases it."""
from .runtime_paths import STATE_DIR

PATH = STATE_DIR / "player_control.json"


def held():
    try:
        return PATH.read_text(encoding="utf-8").strip() != "false"
    except FileNotFoundError:
        return False
    except (OSError, UnicodeError):
        return True


def set_held(value):
    PATH.parent.mkdir(parents=True, exist_ok=True)
    tmp = PATH.with_suffix(".tmp")
    tmp.write_text("true" if value else "false", encoding="utf-8")
    tmp.replace(PATH)


def manual_rounds(agent, kind, params, resume):
    """Only count confirmed results from the player's window for this map."""
    since = resume.get("manual_at")
    if not since or not resume.get("remaining_runs") or held():
        return 0
    daily = kind in {"daily_sortie", "daily"}
    if daily:
        kind = params.get("sortie_mode")
    if kind not in {"yosari", "osaka"}:
        return 0
    from .game_state import available_events
    from .training_history import observations
    try:
        until = PATH.stat().st_mtime
        events = available_events(getattr(agent, "device", None))
        if kind == "yosari":
            node = "1-" + str(params.get("yosari_map_no" if daily else "map_no", 1))
            completed = {(r["started"], r["team"]) for ts, r in observations(events)
                         if r["completed"] and r["node"] == node and since < r["started"] <= ts <= until}
        else:
            prefix = "osaka_" if daily else ""
            selected = params.get(prefix + "select_floor") in (True, "true", "1", "on", "yes")
            floor = int(params.get(prefix + "target_floor", 81)) if selected else None
            completed = _osaka_victories(events, since, until, floor)
        return min(len(completed), resume["remaining_runs"])
    except (OSError, TypeError, ValueError, AttributeError, OverflowError):
        return 0


def _osaka_victories(events, since, until, floor):
    import re
    from .game_state import successful_body
    from .youzu_log import _event_epoch
    completed = set()
    for event in events:
        if event.get("endpoint") != "/battle/battle":
            continue
        body = successful_body(event)
        if not body or (body.get("koban") or {}).get("is_boss_defeat") is not True:
            continue
        ts = _event_epoch(event)
        if not ts or not since < ts <= until:
            continue
        # A reward alone proves a clear but cannot identify a specific floor.
        if floor is not None:
            name = (body.get("enemy") or {}).get("name", "")
            match = re.search(r"地下\s*([0-9]{1,2})\s*[层階]", name)
            if not match or int(match[1]) != floor:
                continue
        completed.add(ts)
    return completed

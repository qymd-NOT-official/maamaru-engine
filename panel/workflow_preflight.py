"""Read-only estimates. No game access, network refresh or changes to the plan."""
import json
import time

from touken import game_sword_archive, sword_db, youzu_log
from touken.injury_recovery import protected_injuries
from touken.runtime_paths import STATUS_DIR


def _cached_calendar():
    cache = STATUS_DIR / "events_calendar.json"
    data = json.loads(cache.read_text(encoding="utf-8"))
    return data["data"], True


def preview(plan, config, *, record=None, offset=0):
    """Never use an old lineup to skip work. Recheck at the actual step."""
    started = time.perf_counter()
    checks = [n for n in plan if n["type"] in ("yosari", "auto_activity")
              or n["type"] == "daily_sortie" and n["params"].get("sortie_mode") == "yosari"]
    if not checks:
        return
    warnings = []
    suggestions = []
    fallback = set()
    try:
        state = game_sword_archive.read_archive(None)
        if not state or not state.get("formation"):
            yield "[开工检查] 暂无编队档案，执行时确认"
            return
        teams = state["formation"]["teams"]
        swords = state["swords"]
        blacklist = config.get("repair", {}).get("blacklist", ())
        for node in checks:
            params = node["params"]
            if node["type"] == "auto_activity":
                continue
            team = str(params.get("team_no", 3))
            if team not in teams or params.get("repair_on_injury") == "stop":
                continue
            members = []
            for serial in teams[team]["slots"].values():
                row = swords.get(str(serial), {})
                members.append((youzu_log._sword_name(row.get("sword_id"), sword_db),
                                youzu_log.injury_tier(row.get("hp"), row.get("hp_max"))))
            threshold = params.get("repair_threshold") or "light"
            blocked = protected_injuries(members, threshold, blacklist)
            if blocked:
                if params.get("delegate_fallback"):
                    fallback.update([int(team), *params.get("delegate_reserved", [])])
                warnings.append(f"异去部队{team}的{'、'.join(blocked)}伤势达到设定上限且在手入黑名单")
        selected = None
        if any(n["type"] == "auto_activity" for n in checks):
            from .activity_automation import _select_activity, estimate_hyakki
            try:
                selected = _select_activity(_cached_calendar)
            except (OSError, ValueError, KeyError):
                warnings.append("部分资料不全")
            if selected and selected[0] == "hyakki":
                note = estimate_hyakki(swords, teams)
                if note:
                    warnings.append(note)
        if warnings or any(n["type"] in ("yosari", "daily_sortie") for n in checks):
            from .formation_preview import recent_troops, simulate
            from .scheduler import managed_teams
            from touken.training_history import recent
            decisions = []
            suggestions = simulate(plan, state, recent_troops(state["complete_at"]),
                                   hyakki=bool(selected and selected[0] == "hyakki"),
                                   blacklist=blacklist, managed=set(managed_teams()) | fallback,
                                   history=recent(), decisions=decisions)
            if fallback:
                for decision in decisions:
                    if decision.get("mode") == "异去" and not decision.get("trial"):
                        warnings.append("若仍受阻，" + decision["reason"].split("。")[0])
            if callable(record):
                for decision in decisions:
                    decision["step"] += offset
                    try:
                        record("formation.decision", status="preview", warnings=warnings, **decision)
                    except Exception:
                        break
    except (OSError, ValueError, KeyError, AttributeError, TypeError, StopIteration, OverflowError):
        warnings.append("部分资料不全")
    elapsed = (time.perf_counter() - started) * 1000
    for note in dict.fromkeys(warnings):
        yield f"[开工检查] 按上次同步，{note}，执行时复核"
    for suggestion in suggestions:
        yield f"[编队试排·不执行] {suggestion}"
    yield f"[开工检查] 本地核对用时 {elapsed:.0f} 毫秒"

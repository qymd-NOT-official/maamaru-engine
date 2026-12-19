"""Compile a one-off CN commission without editing workflows or schedules."""
import time

from . import daily_chores, daily_progress, delegation_limits, scheduled_gameplay, scheduler, workflow, workflow_preflight
from .day_conductor import _digest
from .task_parameters import expedition_routes, expedition_snapshot

ID = "builtin-delegation"
GOALS = {"daily", "event", "training", "expedition"}
CHORES = {"signin", "free_gift", "practice", "naihanka", "forge", "dismantle", "synthesize"}
FINISH = {"inbox_supplies", "inbox_scan", "snapshot", "ledger_sync"}


def _event_sources():
    from touken.advisor import load_event_cards
    from touken.runtime_paths import STATUS_DIR
    try:
        calendar, _ = workflow_preflight._cached_calendar()
    except (OSError, ValueError, KeyError):
        calendar = {}
    return load_event_cards(STATUS_DIR), calendar.get("announcements", [])


def current_event():
    cards, announcements = _event_sources()
    opened = []
    for kind in ("osaka", "hyakki", "edocastle", "raid", "hanafuda"):
        window = scheduled_gameplay.event_window(kind, cards, announcements, time.time())
        if window and window["event_key"] != "permanent":
            opened.append((kind, window["event_key"]))
    return opened[0] if len(opened) == 1 else None


def build(options, *, approved=None):
    from .server import _load_panel_settings, _resolve_team
    if not isinstance(options, dict):
        raise ValueError("请重新选择委托")
    goals = options.get("goals", [])
    if not isinstance(goals, list) or any(not isinstance(k, str) or k not in GOALS for k in goals):
        raise ValueError("委托项目无效")

    def number(key, default, limit=99):
        value = options.get(key, default)
        if type(value) is not int or not 1 <= value <= limit:
            raise ValueError(f"请填写 1 到 {limit} 之间的整数")
        return value

    daily = "daily" in goals
    saved = _load_panel_settings().get("params", {})
    source = workflow.find_preset(workflow.DAILY_PRESET_ID) if daily else {}
    nodes = (source or {}).get("nodes", [])
    chores = [n for n in nodes if n["type"] in CHORES]
    finish = [n for n in nodes if n["type"] in FINISH]
    plan = [{"type": k, "params": {}} for k in ("boot_emulator", "login")]
    battles, reservations, identities = [], set(), []
    details = {key: [] for key in GOALS}
    warnings = []

    def reserve(settings, default=3):
        team, formation, error = _resolve_team(settings, default)
        if error or team not in range(1, 6):
            raise ValueError(error or "请检查出阵部队")
        reservations.add(team)
        if formation:
            identities.append(formation)
        return f"部队{team}" + (f" · 换成{formation['name']}" if formation else "")

    for node in chores + finish:
        kind, params = node["type"], node["params"]
        label = workflow.NODE_REGISTRY[kind]["label"]
        if kind == "practice":
            label += " · " + reserve(params, 2)
        if kind == "forge":
            target = daily_chores.forge_target(params)
            label += f" · 今日目标 {target} 振" if target else " · 请检查次数"
        details["daily"].append(label)
    if daily:
        y = next((n["params"] for n in nodes if n["type"] == "yosari"), None)
        if y is None:
            legacy = next((n["params"] for n in nodes if n["type"] == "daily_sortie"
                           and n["params"].get("sortie_mode") == "yosari"), None)
            y = ({**legacy, "map_no": legacy.get("yosari_map_no", 1)} if legacy
                 else saved.get("yosari", {}))
        y = {**y, "runs": 3, "auto_refill": False}
        y.pop("delegate_fallback", None)
        y.pop("delegate_reserved", None)
        if options.get("yosariTeam") is not None:
            y["team_no"] = number("yosariTeam", 3, 5)
        elif not str(y.get("team_no", "")).startswith("preset:") and str(y.get("map_no")) in ("3", "4"):
            y["delegate_fallback"] = True
        battles.append({"type": "yosari", "params": y})
        details["daily"].insert(len(chores), f"异去 1-{y.get('map_no', 1)} · {reserve(y)} · 今日目标 3 次")

    if approved is not None and not isinstance(approved, dict):
        raise ValueError("请刷新委托预览")
    event = current_event() if approved is None else approved.get("event")
    if event is not None:
        if (not isinstance(event, (tuple, list)) or len(event) != 2
                or event[0] not in ("osaka", "hyakki", "edocastle", "raid", "hanafuda")
                or not isinstance(event[1], str)):
            raise ValueError("活动信息无效，请刷新预览")
        event = tuple(event)
    count = max(6 if daily else 0, number("eventRuns", 6) if "event" in goals else 0)
    event_name = workflow.NODE_REGISTRY[event[0]]["label"] if event else ""
    mode = options.get("eventMode", "extra") if "event" in goals else "extra"
    if mode not in ("today", "extra"):
        raise ValueError("请选择活动次数的计算方式")
    can_total = bool(event and event[0] == "hyakki")
    total = mode == "today"
    target = count if total else None
    scope = None
    blocked = False
    if total and not can_total:
        blocked = True
        count = 0
        warnings.append("当前活动暂不支持今天合计，请改选本次再打。")
    progress_nodes = list(battles)
    if can_total and count:
        progress_nodes.append({"type": "hyakki", "params": {}})
    if approved is not None:
        progress = []
        if total and can_total:
            cap = approved.get("eventRuns")
            if type(cap) is not int or not 0 <= cap <= count:
                raise ValueError("活动次数已变化，请刷新预览")
            count = cap
    elif total and can_total:
        progress, scope = daily_progress.snapshot(progress_nodes, target=target, event_key=event[1])
        remaining = progress[-1]["remainingMax"]
        count = remaining or 0
        if remaining is None:
            warnings.append("无法核对本丸今天的百鬼进度，已略过活动。可选「本次再打」指定次数。")
            details["event"].append(f"{event_name} · 今日进度未确认，暂不出阵")
            blocked = set(goals) == {"event"}
        elif remaining == 0:
            details["event"].append(f"{event_name} · 今天已达标，只检查任务奖励")
    else:
        progress = daily_progress.preview(progress_nodes)
    if event and count:
        kind = event[0]
        params = scheduled_gameplay.merged_params(kind, saved.get(kind, {}))
        params.update(runs=count, auto_refill=False, use_koban_refill=False, auto_buy_ticket=False)
        if kind == "hyakki":
            params["auto_equip"] = True
        team = "部队1" if kind == "hyakki" else reserve(params)
        if kind == "osaka":
            params.update(select_floor=True, target_floor=number("floor", 1))
            team += f" · 地下{params['target_floor']}层"
        battles.append({"type": kind, "params": params})
        if kind == "hyakki":
            team += " · 用库存补空位"
        estimate = count
        if can_total and daily and not total and progress:
            estimate = max(progress[-1]["remainingMax"] if progress[-1]["remainingMax"] is not None else 6,
                           number("eventRuns", 6) if "event" in goals else 0)
        details["event"].append(f"{event_name} · {team} · 最多 {estimate} 次")
    elif count:
        warnings.append("暂时无法确认唯一可跑的活动。" +
                        ("请先取消活动勾选。" if "event" in goals else "日课会略过活动。"))
    if "training" in goals:
        params = scheduled_gameplay.merged_params("sortie", saved.get("sortie", {}))
        params.update(team_no=number("team", 3, 5), chapter=number("chapter", 1, 8),
                      map_no=number("map", 4, 4), runs=number("loops", 1))
        battles.append({"type": "sortie", "params": params})
        details["training"].append(f"合战场 {params['chapter']}-{params['map_no']} · {reserve(params)} · {params['runs']} 圈")
    if "expedition" in goals:
        schedule = scheduler.load_config()
        values = expedition_snapshot(schedule, saved.get("sakura", {}))
        for team in reservations | scheduler.managed_teams(schedule):
            values[f"enabled_{team}"] = False
        routes = expedition_routes(values, scheduler.find_map, set())
        details["expedition"].append("收取归来奖励")
        for route in routes:
            if route.get("formation_id"):
                route_team, formation, error = _resolve_team({"team_no": "preset:" + route["formation_id"]})
                if error or route_team != route["team_no"]:
                    raise ValueError(error or "远征预设的目标部队已变化，请检查常用安排")
                identities.append(formation)
            details["expedition"].append(f"部队{route['team_no']} · {route['map_name']}" +
                                          (" · 使用预设编队" if route.get("formation_id") else ""))
        plan.append({"type": "expedition", "params": values})
    if daily and y.get("delegate_fallback"):
        from .formation_preview import _reserved
        reserved = _reserved(plan + battles[1:], False)
        y["delegate_reserved"] = sorted(reserved - {0})
        details["daily"].insert(len(chores) + 1, "原队受阻时自动借队，临时换人后归还")
    plan.extend(chores + battles)
    if goals:
        plan.append({"type": "task_rewards", "params": {}})
    plan.extend(finish)
    preset = {"id": ID, "name": "本次委托", "nodes": workflow.normalize_nodes(plan),
              "daily_mode": daily, "after": "none"}
    limits = approved
    if limits is None:
        recorded = daily_chores.recorded() if daily else {}
        if daily:
            recorded["yosari"] = progress[0]["confirmed"] or 0
        if can_total and (total or daily):
            recorded["hyakki"] = progress[-1]["confirmed"] or 0
        limits = dict(day=delegation_limits.day_start(time.time()), recorded=recorded,
                      event=list(event) if event and (count or total) else None,
                      eventRuns=count, login=int(scope[1]) if scope and scope[1] else None,
                      extra=number("eventRuns", 6) if not total and "event" in goals else 0,
                      target=target if total else (6 if daily and can_total else None))
    signature = _digest([preset, identities, options, limits])
    return preset, dict(signature=signature, details=details, warnings=warnings,
                        progress=progress, canTotal=can_total, todayTarget=target, limits=limits,
                        eventName=event_name, osaka=bool(event and event[0] == "osaka"),
                        ready=not blocked and bool(goals) and ("event" not in goals or bool(event)))


def verified(params):
    preset, summary = build(params.get("choices"), approved=params.get("limits"))
    if not summary["ready"] or params.get("signature") != summary["signature"]:
        raise ValueError("委托内容有变化，请刷新预览再委托")
    return preset

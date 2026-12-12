"""日服日课与多时段收远征，共用一个时钟和任务工人。"""
from __future__ import annotations

import asyncio
from datetime import datetime, timedelta
import json
import logging
import re
import sqlite3
import threading

from touken.jp_home import DISPLAY_TZ
from touken.runtime_paths import JP_DATA_DIR
from touken.telemetry import get_jp_telemetry_store

_PATH = JP_DATA_DIR / "state" / "daily_schedule.json"
_LOCK = threading.Lock()
_WINDOW = timedelta(minutes=30)
_DEFAULTS = {"enabled": False, "time": "12:00", "last_started_day": None, "last_run_id": None}
_LOGGER = logging.getLogger(__name__)
_TIME = re.compile(r"(?:[01]\d|2[0-3]):[0-5]\d", re.ASCII)


def _expedition(settings=None) -> dict:
    if settings is None:
        return {"enabled": False, "on_return": False, "redispatch": False,
                "times": [], "last_slot": None, "last_return": None}
    if (not isinstance(settings, dict) or type(settings.get("enabled")) is not bool
            or type(settings.get("on_return", False)) is not bool
            or type(settings.get("redispatch")) is not bool):
        raise ValueError("请选择是否定时收远征、是否再派")
    times = settings.get("times")
    if (not isinstance(times, list) or (settings["enabled"] and not times)
            or any(not isinstance(t, str) or not _TIME.fullmatch(t) for t in times)):
        raise ValueError("请填写有效的远征收取时间")
    return {"enabled": settings["enabled"], "on_return": settings.get("on_return", False),
            "redispatch": settings["redispatch"], "times": sorted(set(times)),
            "last_slot": None, "last_return": None}


def load() -> dict:
    try:
        data = json.loads(_PATH.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        data = {}
    if (not isinstance(data, dict) or type(data.get("enabled")) is not bool
            or not isinstance(data.get("time"), str)
            or not _TIME.fullmatch(data["time"])):
        data = {}
    try:
        expedition = _expedition(data.get("expedition"))
        for key, fmt in (("last_slot", "%Y-%m-%d %H:%M"), ("last_return", "%Y-%m-%d %H:%M:%S")):
            last = (data.get("expedition") or {}).get(key)
            if last is not None:
                expedition[key] = datetime.strptime(last, fmt).strftime(fmt)
    except (TypeError, ValueError):
        expedition = _expedition()
    return {**{key: data.get(key, fallback) for key, fallback in _DEFAULTS.items()},
            "expedition": expedition}


def _write(data: dict):
    _PATH.parent.mkdir(parents=True, exist_ok=True)
    temp = _PATH.with_suffix(".tmp")
    temp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    temp.replace(_PATH)


def save(enabled, start_time, expedition=None) -> dict:
    if type(enabled) is not bool or not isinstance(start_time, str) or not _TIME.fullmatch(start_time):
        raise ValueError("请选择有效的每日开工时间")
    with _LOCK:
        data = {**load(), "enabled": enabled, "time": start_time}
        if expedition is not None:
            data["expedition"] = {**_expedition(expedition),
                                  "last_slot": data["expedition"]["last_slot"],
                                  "last_return": data["expedition"]["last_return"]}
        _write(data)
        return data


def _daily_status(schedule, now):
    if not schedule["enabled"]:
        return "disabled"
    if schedule["last_started_day"] == now.date().isoformat():
        return "already"
    hour, minute = map(int, schedule["time"].split(":"))
    due = now.replace(hour=hour, minute=minute, second=0, microsecond=0)
    if now < due:
        return "early"
    return "missed" if now >= due + _WINDOW else "due"


def _expedition_slot(plan, now):
    if not plan["enabled"]:
        return None
    # 忙时错过多档只收一次，跨午夜也保留半小时补跑窗口。
    times = plan["times"]
    latest = next((t for t in reversed(times) if t <= now.strftime("%H:%M")), None)
    date = now if latest else now - timedelta(days=1)
    hour, minute = map(int, (latest or times[-1]).split(":"))
    due = date.replace(hour=hour, minute=minute, second=0, microsecond=0)
    slot = due.strftime("%Y-%m-%d %H:%M")
    if now < due + _WINDOW and slot > (plan["last_slot"] or ""):
        return slot
    return None


def _return_due(plan, now):
    if not plan["on_return"]:
        return None
    # 只采用日服实时同步的最新队伍状态。手动收取后的空列表也会覆盖旧归期。
    try:
        row = get_jp_telemetry_store()._conn().execute(
            "SELECT payload FROM events WHERE event_type='home.observed' AND script='jp_listener' "
            "AND json_type(payload,'$.parties') IS NOT NULL ORDER BY ts DESC,id DESC LIMIT 1"
        ).fetchone()
        if not row:
            return None
        state = json.loads(row["payload"])
        fmt = "%Y-%m-%d %H:%M:%S"
        # 本丸同步时间已换算为北京时间，电脑的时区可能不同。
        current = now.astimezone(DISPLAY_TZ).replace(tzinfo=None)
        observed = datetime.strptime(state["parties_observed_at"], fmt)
        if observed > current or not isinstance(state["parties"], list):
            return None
        due = []
        for party in state["parties"]:
            if (not isinstance(party, dict) or type(party.get("party_no")) is not int
                    or party["party_no"] not in range(1, 6) or not party.get("finished_at")):
                continue
            finish = datetime.strptime(party["finished_at"], fmt)
            if current - _WINDOW < finish <= current:
                due.append(finish.strftime(fmt))
        if due and max(due) > (plan["last_return"] or ""):
            return max(due)
    except (sqlite3.Error, ValueError, KeyError, TypeError):
        _LOGGER.warning("未能确认日服远征归来时间，跳过本次检查")
    return None


def tick(config_path, runner, load_params, open_game, now=None) -> str:
    now = datetime.now() if now is None else now
    with _LOCK:
        schedule = load()
        daily = _daily_status(schedule, now)
        plan = schedule["expedition"]
        slot = _expedition_slot(plan, now)
        returned = _return_due(plan, now)
        if daily != "due" and not slot and not returned:
            return daily
        if runner.is_running:
            return "busy"

        reserved = dict(schedule)
        if daily == "due":
            params = {**load_params(), "_scheduled_start": True}
            reserved.update(last_started_day=now.date().isoformat(), last_run_id=None)
            # 日课默认包含收远征。相遇时尊重日课的再派设置，不在日课后重复收。
            if "收远征" not in params.get("steps", ["收远征"]):
                slot = returned = None
        else:
            params = {"steps": ["收远征"], "expedition_redispatch": plan["redispatch"],
                      "_scheduled_start": True}
        if slot or returned:
            reserved["expedition"] = {**plan, "last_slot": slot or plan["last_slot"],
                                      "last_return": returned or plan["last_return"]}
        # 先落时段，再启动工人，避免启动后随面板退出导致重复运行。
        _write(reserved)
        try:
            open_game()
            run_id = runner.start("jp-daily", config_path, params)
        except Exception:
            _write(schedule)
            raise
        if not run_id:
            _write(schedule)
            return "busy"
        if daily == "due":
            _write({**reserved, "last_run_id": run_id})
        return "started"


async def run_clock(config_path, runner, load_params, open_game):
    while True:
        try:
            await asyncio.to_thread(tick, config_path, runner, load_params, open_game)
        except Exception:
            _LOGGER.exception("日服定时任务启动失败")
        await asyncio.sleep(15)

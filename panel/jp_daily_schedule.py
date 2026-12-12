"""日服面板里的每日定时启动。"""
from __future__ import annotations

import asyncio
from datetime import datetime, timedelta
import json
import logging
import re
import threading

from touken.runtime_paths import JP_DATA_DIR

_PATH = JP_DATA_DIR / "state" / "daily_schedule.json"
_LOCK = threading.Lock()
_WINDOW = timedelta(minutes=30)
_DEFAULTS = {"enabled": False, "time": "12:00", "last_started_day": None, "last_run_id": None}
_LOGGER = logging.getLogger(__name__)


def load() -> dict:
    try:
        data = json.loads(_PATH.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return dict(_DEFAULTS)
    if (not isinstance(data, dict) or type(data.get("enabled")) is not bool
            or not isinstance(data.get("time"), str)
            or not re.fullmatch(r"(?:[01]\d|2[0-3]):[0-5]\d", data["time"], re.ASCII)):
        return dict(_DEFAULTS)
    return {key: data.get(key, fallback) for key, fallback in _DEFAULTS.items()}


def _write(data: dict):
    _PATH.parent.mkdir(parents=True, exist_ok=True)
    temp = _PATH.with_suffix(".tmp")
    temp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    temp.replace(_PATH)


def save(enabled, start_time) -> dict:
    if type(enabled) is not bool or not isinstance(start_time, str) or not re.fullmatch(
            r"(?:[01]\d|2[0-3]):[0-5]\d", start_time, re.ASCII):
        raise ValueError("请选择有效的每日开工时间")
    with _LOCK:
        data = {**load(), "enabled": enabled, "time": start_time}
        _write(data)
        return data


def tick(config_path, runner, load_params, open_game, now=None) -> str:
    now = datetime.now() if now is None else now
    with _LOCK:
        schedule = load()
        if not schedule["enabled"]:
            return "disabled"
        today = now.date().isoformat()
        if schedule["last_started_day"] == today:
            return "already"
        hour, minute = map(int, schedule["time"].split(":"))
        due = now.replace(hour=hour, minute=minute, second=0, microsecond=0)
        if now < due:
            return "early"
        if now >= due + _WINDOW:
            return "missed"
        if runner.is_running:
            return "busy"

        params = {**load_params(), "_scheduled_start": True}
        # 先落日期，再启动工人，避免启动后随面板退出导致当天再开一遍。
        reserved = {**schedule, "last_started_day": today, "last_run_id": None}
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
        _write({**reserved, "last_run_id": run_id})
        return "started"


async def run_clock(config_path, runner, load_params, open_game):
    while True:
        try:
            await asyncio.to_thread(tick, config_path, runner, load_params, open_game)
        except Exception:
            _LOGGER.exception("日服日课定时启动失败")
        await asyncio.sleep(15)

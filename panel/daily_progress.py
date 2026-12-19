"""国服本次委托的只读参考。整圈记录只能证明下限，不参与执行。"""
from contextlib import closing
from datetime import datetime
import json
import sqlite3
import time

from touken.advisor import _next_game_day_reset, _TZ
from touken.runtime_paths import LOG_DIR


def _records(path, start, now):
    with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True, timeout=.05)) as db:
        rows = db.execute(
            "SELECT ts, event_type, payload FROM events WHERE ts BETWEEN ? AND ? "
            "AND event_type IN ('training.yosari','sortie.completed',"
            "'hyakki.settled','hyakki.round_completed')", (start, now))
        for ts, kind, raw in rows:
            try:
                p = json.loads(raw)
            except (ValueError, TypeError):
                continue
            if isinstance(p, dict):
                yield ts, kind, p


def _progress(label, target, synced, scripted, reason, start):
    # 游戏先结算，脚本返回地图后才记账。沿用账房的 90 秒核对窗口，
    # 换日附近可能重复的一条只归入游戏结算日。
    previous = sorted(ts for ts in synced.values() if ts < start)
    synced = {k: ts for k, ts in synced.items() if ts >= start}
    for ts in previous:
        candidate = min((t for t in scripted if t >= ts), default=None)
        if candidate is not None and candidate - ts <= 90:
            del scripted[candidate]
    scripted = {ts: ts for ts in scripted if ts >= start}
    # 两份记录可能覆盖同一圈，也可能各缺几圈。只取能证明的较大下限。
    best = max((synced, scripted), key=len)
    count = len(best) or None
    last = max(best.values(), default=None)
    basis = reason
    if count:
        basis = "整圈结算" if best is synced else "脚本结算"
    return dict(label=label, target=target, confirmed=count,
                remainingMax=max(0, target - count) if count else None, basis=basis,
                last=datetime.fromtimestamp(last, _TZ).strftime("%H:%M") if last else None)


def preview(nodes, *, now=None, path=None):
    from . import delegation, scheduled_gameplay
    now = time.time() if now is None else now
    start = _next_game_day_reset(now) - 86400
    selected = {n["type"]: n["params"] for n in nodes}
    if not {"yosari", "hyakki"}.intersection(selected):
        return []
    window = None
    if "hyakki" in selected:
        window = scheduled_gameplay.event_window("hyakki", *delegation._event_sources(), now)
    reason = "未见今日整圈结算"
    try:
        rows = list(_records(path or LOG_DIR / "telemetry.db", start - 90, now))
    except sqlite3.Error:
        rows, reason = [], "暂时读不到本地记录"

    result = []
    if "yosari" in selected:
        field = str(selected["yosari"].get("map_no", 1))
        node = "1-" + field
        synced, scripted = {}, {}
        for ts, kind, p in rows:
            if (kind == "training.yosari" and p.get("completed") is True
                    and p.get("node") == node and isinstance(p.get("started"), (int, float))
                    and 0 < p["started"] <= ts):
                synced[p["started"]] = ts
            elif (kind == "sortie.completed" and p.get("mode") == "yosari"
                  and p.get("outcome") == "completed" and str(p.get("chapter")) == "1"
                  and str(p.get("map_no")) == field):
                scripted[ts] = ts
        result.append(_progress("异去 " + node, 3, synced, scripted, reason, start))
    if "hyakki" in selected:
        synced, scripted = {}, {}
        if window:
            for ts, kind, p in rows:
                if ts < window["start_at"]:
                    continue
                if (kind == "hyakki.settled" and p.get("period_start") == window["start_at"]
                        and p.get("period_end") == window["end_at"]
                        and isinstance(p.get("started"), (int, float))
                        and window["start_at"] <= p["started"] <= ts):
                    synced[p["started"]] = ts
                elif kind == "hyakki.round_completed" and p.get("route"):
                    scripted[ts] = ts
        result.append(_progress("百鬼夜行", 6, synced, scripted,
                                reason if window else "活动期次未确认", start))
    return result

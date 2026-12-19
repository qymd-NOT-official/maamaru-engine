"""国服日课杂务的只读记录。没有证据不等于还没做，不据此增加消耗。"""
from collections import Counter
from contextlib import closing
from datetime import datetime
import json
import sqlite3
import time

from touken.advisor import _TZ, _next_game_day_reset
from touken.event_points import _parse_server_time
from touken.runtime_paths import LOG_DIR


def forge_target(params):
    ten = params.get("forge_limited") == "true"
    value = params.get("ten_batches", 1) if ten else params.get("times", 3)
    if not str(value).isdecimal() or len(str(value)) > 3:
        return None
    return int(value) * (10 if ten else 1)


def _rows(path, start, now):
    with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True, timeout=.05)) as db:
        rows = db.execute("""
            SELECT ts, event_type, payload FROM events WHERE ts BETWEEN ? AND ?
            AND event_type IN ('practice.result','forge.started','forge.collected',
              'forge.tenren','forge.fast','dismantle.completed','synthesize.completed',
              'signin.claimed','free_gift.claimed','daily.observed') ORDER BY ts, id
        """, (min(start, now - 86400), now))
        for ts, kind, raw in rows:
            try:
                p = json.loads(raw)
            except (TypeError, ValueError):
                continue
            if isinstance(p, dict):
                yield ts, kind, p


def _facts(rows, start):
    # 同一件事可能既有脚本记录也有游戏结算，两份分别计数，取较大下限。
    synced, scripted = Counter(), Counter()
    seen = set()
    deadline = None
    for ts, kind, p in rows:
        if kind == "daily.observed" and p.get("action") == "naihanka":
            deadline = _parse_server_time(p.get("finished_at"))
            continue
        if ts < start or p.get("dry_run"):
            continue
        key = (ts, kind, str(p.get("slot_no", p.get("slot"))), str(p.get("action")))
        if key in seen:
            continue
        seen.add(key)
        if kind == "daily.observed":
            action = p.get("action")
            if action in ("practice", "synthesize", "dismantle", "signin"):
                synced[action] += 1
        elif kind == "practice.result" and p.get("won") is True:
            scripted["practice"] += 1
        elif kind == "dismantle.completed" and p.get("serial_ids"):
            scripted["dismantle"] += 1
        elif kind == "synthesize.completed" and p.get("confirmed") is True:
            scripted["synthesize"] += 1
        elif kind == "signin.claimed" and p.get("evidence") == "reward_detail":
            scripted["signin"] += 1
        elif kind == "free_gift.claimed" and p.get("evidence") in ("purchase", "sold_out"):
            scripted["free_gift"] += 1
        elif kind == "forge.started":
            if p.get("slot_no") and p.get("receipt_key"):
                synced["started"] += 1
            elif p.get("slot") and type(p.get("count")) is int and p["count"] in (1, 10):
                scripted["started"] += p["count"]
        elif kind == "forge.collected":
            if p.get("receipt_key") and isinstance(p.get("swords"), list):
                n = len(p["swords"])
                synced["collected"] += n
                if p.get("endpoint") == "/forge/fastmultiple":
                    synced["started"] += n
            elif p.get("slot"):
                scripted["collected"] += 1
        elif kind in ("forge.fast", "forge.tenren") and p.get("batch"):
            count = 10 if kind == "forge.tenren" else 1
            scripted["started"] += count
            scripted["collected"] += count
    return synced | scripted, deadline


def recorded(*, now=None, path=None):
    now = time.time() if now is None else now
    start = _next_game_day_reset(now) - 86400
    try:
        counts, _ = _facts(_rows(path or LOG_DIR / "telemetry.db", start, now), start)
    except sqlite3.Error:
        return {}
    return dict(forge=counts["started"], dismantle=counts["dismantle"],
                synthesize=counts["synthesize"])


def preview(nodes, config, *, path=None, now=None):
    now = time.time() if now is None else now
    start = _next_game_day_reset(now) - 86400
    try:
        counts, deadline = _facts(_rows(path or LOG_DIR / "telemetry.db", start, now), start)
    except sqlite3.Error:
        return ["暂时读不到本地记录"] * len(nodes)
    notes = []
    for node in nodes:
        kind = node["type"]
        note = "尚未确认"
        if kind == "forge":
            lit, got = counts["started"], counts["collected"]
            note = " · ".join([f"点火 {lit} 振" if lit else "点火未确认",
                             f"收刀 {got} 振" if got else "收刀未确认"])
        elif kind == "practice":
            target = config.get("practice", {}).get("max_wins", 3)
            note = f"已确认 {counts[kind]} 胜" if counts[kind] else "胜场未确认"
            note += f" · 目标 {target} 胜"
        elif kind == "naihanka" and deadline:
            if now < deadline <= now + 86400:
                end = datetime.fromtimestamp(deadline, _TZ)
                note = f"内番中 · {end:%m/%d %H:%M} 结束"
            elif deadline <= now:
                note = "上次内番已到期，待核对"
        elif counts[kind]:
            note = "已领取" if kind in ("signin", "free_gift") else "已确认完成"
        notes.append(note)
    return notes

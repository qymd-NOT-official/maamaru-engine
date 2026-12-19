"""委托专用。预览上限随断点保留，每块执行前只缩减本次参数。"""
import time

from touken.advisor import _next_game_day_reset
from touken.game_state import available_events, successful_body
from touken.youzu_log import _event_epoch
from .daily_chores import forge_target

CONSUMING = {"forge", "synthesize", "dismantle"}


def day_start(now):
    return int(_next_game_day_reset(now)) - 86400


def _session(events, start, now, kind):
    """只看最后一次登录后的记录。记录从半途开始时不能证明之前没做。"""
    login, first = None, None
    rows = []
    complete = True
    relevant = {
        "forge": {"/forge/startmultiple", "/forge/fastmultiple"},
        "synthesize": {"/composition/compose"},
        "dismantle": {"/sword/dismantle_many"},
        "hyakki": {"/sally/raid_sally"},
        "yosari": {"/sally/parallelpastsally"},
    }[kind]
    for event in events:
        ts = _event_epoch(event)
        if not ts or ts > now:
            if event.get("endpoint") in relevant:
                complete = False
            continue
        if first is None:
            first = ts
        if event.get("endpoint") == "/login/start" and successful_body(event):
            if any(_event_epoch(row) >= start and row.get("endpoint") in relevant for row in rows):
                complete = False
            rows = []
            login = ts
        rows.append(event)
    if not any(_event_epoch(e) >= start and successful_body(e) for e in reversed(rows)):
        return [], login, False
    return rows, login, bool(first and first <= start and complete)


def _spent(rows, kind, start):
    from touken.sword_receipts import _daily_actions
    if kind != "forge":
        if any(ts >= start and p["action"] == kind for ts, _, p in _daily_actions(rows)):
            return 1
        ep = "/composition/compose" if kind == "synthesize" else "/sword/dismantle_many"
        # 请求没有对应结果或本体不匹配时不能判为零次。
        return None if any(e.get("endpoint") == ep and _event_epoch(e) >= start for e in rows) else 0
    # 收旧炉不抵点火。加速锻造看完成数量，普通锻造看实际开炉。
    seen = set()
    count = 0
    pending = {}
    for event in rows:
        ep = event.get("endpoint")
        if ep not in ("/forge/startmultiple", "/forge/fastmultiple"):
            continue
        if event.get("direction") == "C->S":
            if ep in pending:
                return None
            pending[ep] = event.get("payload")
            continue
        body = successful_body(event)
        ts = _event_epoch(event)
        pending.pop(ep, None)
        if ts < start:
            continue
        if not body:
            return None
        if ep == "/forge/fastmultiple":
            n = body.get("finish_count")
        else:
            slots = body.get("multiple")
            n = len(slots) if isinstance(slots, list) else None
        if str(n) not in ("1", "10") or (ts, ep) in seen:
            return None
        seen.add((ts, ep))
        count += int(n)
    return None if pending else count


def adjust(agent, kind, params, limits, *, now=None):
    """返回实际参数和说明。None 表示跳过，⚠ 让整份成绩单标为部分完成。"""
    from . import delegation, scheduled_gameplay
    now = time.time() if now is None else now
    start = day_start(now)
    event = limits.get("event")
    if event and kind == event[0]:
        if tuple(event) != delegation.current_event():
            return None, "⚠ 活动已结束或换期，保留其他安排"
    if kind not in CONSUMING | {"yosari", "hyakki"}:
        return params, ""
    if kind == "hyakki" and (not limits.get("target") or limits.get("extra", 0) >= limits["target"]):
        return params, ""
    extra = limits.get("extra", 0) if kind == "hyakki" else 0
    def uncertain(reason):
        if extra:
            return {**params, "runs": min(extra, params["runs"])}, f"{reason}，只执行本次指定次数"
        return None, f"⚠ {reason}，未追加消耗"
    if start != limits["day"]:
        return None, "⚠ 已过换日时间，未沿用昨天的目标"
    rows, login, complete = _session(available_events(getattr(agent, "device", None)), start, now, kind)
    if not rows:
        return uncertain("暂时读不到游戏记录")
    if kind in CONSUMING:
        target = forge_target(params) if kind == "forge" else 1
        done = _spent(rows, kind, start)
        if done is None or not target:
            return None, "⚠ 操作结果不明确，未追加消耗"
        if done >= target:
            return None, f"✓ 今日已完成 {done}，跳过"
        if not complete or done < limits.get("recorded", {}).get(kind, 0):
            return None, "⚠ 今天的记录不完整，未追加消耗"
        if done:
            if params.get("forge_limited") == "true":
                return None, "⚠ 已有点火记录，不自动补十连"
            return {**params, "times": target - done}, f"今日已点火 {done} 振，只补 {target - done} 振"
        return params, ""
    if kind == "yosari":
        from touken.training_history import observations
        target = 3
        node = "1-" + str(params.get("map_no", 1))
        done = len({p["started"] for ts, p in observations(rows)
                    if start <= ts and p["completed"] and p["node"] == node})
    else:
        from touken.sword_receipts import _hyakki_rounds
        target = limits["target"]
        window = scheduled_gameplay.event_window(kind, *delegation._event_sources(), now)
        if not window or window["event_key"] != event[1]:
            return None, "⚠ 活动期次未确认"
        if limits.get("login") and limits["login"] != login:
            return None, "⚠ 登录记录已变化，未沿用之前的进度"
        done = len({p["started"] for ts, p in _hyakki_rounds(rows)
                    if ts >= start and p["period_start"] == window["start_at"]
                    and p["period_end"] == window["end_at"]})
    if done < limits.get("recorded", {}).get(kind, 0):
        return uncertain("无法复核预览中的圈数")
    if done >= target and not extra:
        return None, f"✓ 今日已完成 {done} 圈，跳过"
    if not done and not complete:
        return uncertain("未能确认今天的出阵次数")
    # 手动接管和全天记录可能指向同一圈，取两个剩余上限的交集。
    runs = min(int(params["runs"]), max(extra, target - done))
    return {**params, "runs": runs}, f"今日已确认 {done} 圈，本次最多 {runs} 圈"

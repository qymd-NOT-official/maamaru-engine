# -*- coding: utf-8 -*-
"""收件箱临期提醒：邮件 30 天保存期到点前喊人，每封邮件每档只喊一次。

数据来自收件箱体检流（touken/flows/inbox_scan.py 的只读扫描）；
提醒出口走事件播报器（QQ 狐之助版 + ntfy 事实版），没配出口就只做记录。
状态落在用户数据目录 state/inbox_watch.json，重启不丢、不重复喊。
"""
from __future__ import annotations

import json
import re
import time
from datetime import datetime

from touken.runtime_paths import CONFIG_DIR, PANEL_CONFIG_PATH, STATUS_DIR, _write_json

INBOX_TTL_DAYS = 30          # 官方规则：邮件发送至收件箱 30 天后过期消失
THRESHOLDS = (3, 1)          # 剩 3 天、剩 1 天各喊一次
_LIST_CAP = 8                # 一条消息最多点名的邮件数，再多折叠成「等 N 封」

STATE_PATH = STATUS_DIR / "inbox_watch.json"
PREFERENCES_PATH = CONFIG_DIR / "inbox_watch.json"
SCAN_OUTPUT_PREFIX = "@@MAAMARU_INBOX_SCAN@@"
SCAN_COMPLETED_EVENT = "inbox.scan_completed"
_DEFAULTS = {"enabled": True, "time": "12:10", "qq": True, "ntfy": True}
_TIME_FORMAT = "%Y-%m-%d %H:%M:%S"


def _valid_time(value) -> bool:
    return isinstance(value, str) and bool(re.fullmatch(r"(?:[01][0-9]|2[0-3]):[0-5][0-9]", value))


def load_preferences() -> dict:
    """新面板设置优先；没保存过时兼容旧 panel.json 的开关和钟点。"""
    try:
        raw = json.loads(PREFERENCES_PATH.read_text(encoding="utf-8"))
    except FileNotFoundError:
        try:
            legacy = json.loads(PANEL_CONFIG_PATH.read_text(encoding="utf-8")).get("inbox_watch", {})
            hour, minute = int(legacy.get("hour", 12)), int(legacy.get("minute", 10))
            raw = {"enabled": legacy.get("enabled", True), "time": f"{hour:02d}:{minute:02d}"}
        except (OSError, ValueError, TypeError, AttributeError):
            raw = {}
    except (OSError, ValueError):
        raw = {}
    if not isinstance(raw, dict):
        raw = {}
    settings = {key: raw[key] if type(raw.get(key)) is bool else _DEFAULTS[key]
                for key in ("enabled", "qq", "ntfy")}
    settings["time"] = raw["time"] if _valid_time(raw.get("time")) else _DEFAULTS["time"]
    return settings


def save_preferences(raw) -> dict:
    if not isinstance(raw, dict) or any(type(raw.get(key)) is not bool
                                       for key in ("enabled", "qq", "ntfy")):
        raise ValueError("请检查自动体检和推送开关")
    if not _valid_time(raw.get("time")):
        raise ValueError("请选择有效的检查时间")
    settings = {key: raw[key] for key in _DEFAULTS}
    _write_json(PREFERENCES_PATH, settings)
    return settings


def load_state(path=STATE_PATH) -> dict:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def _save_state(state: dict, path=STATE_PATH) -> None:
    try:
        _write_json(path, state)
    except Exception as exc:
        print(f"[收件箱体检] 状态写入失败（不影响提醒）: {exc}", flush=True)


def _parse_inbox_at(text: str) -> float | None:
    try:
        return datetime.strptime(text, _TIME_FORMAT).timestamp()
    except (ValueError, TypeError):
        return None


def mail_label(mail: dict) -> str:
    """邮件的称呼：刀剑认刀名，杂物用邮件自带名字，都没有就给个编号。"""
    name = ""
    if str(mail.get("item_type")) == "2":
        from touken.inbox_receipts import sword_catalog
        name = sword_catalog(mail.get("item_id"))
        if name.startswith("unknown:"):
            name = ""
    name = name or str(mail.get("name") or "").strip()
    if not name:
        name = f"邮件#{mail.get('mailbox_id', '?')}"
    try:
        count = int(mail.get("item_num") or 1)
    except (TypeError, ValueError):
        count = 1
    return f"{name}×{count}" if count > 1 else name


def _expires_at(mail: dict) -> float | None:
    inbox_at = _parse_inbox_at(str(mail.get("inbox_at") or ""))
    return inbox_at + INBOX_TTL_DAYS * 86400 if inbox_at is not None else None


def days_left(mail: dict, now: float) -> float | None:
    """距过期还剩几天（不足一天按小数算）；到件时间认不出返回 None。"""
    expires_at = _expires_at(mail)
    return (expires_at - now) / 86400 if expires_at is not None else None


def summarize_scan(mails: list[dict], scanned_at: float) -> dict:
    """保留体检当时最先到期的一封，供本丸动态回看。"""
    nearest = None
    for mail in mails:
        expires_at = _expires_at(mail)
        if expires_at is not None and expires_at > scanned_at and (
                nearest is None or expires_at < nearest["expires_at"]):
            nearest = {"label": mail_label(mail), "expires_at": expires_at}
    return {"pending_count": len(mails), "nearest": nearest}


def legacy_scan_summary(state: dict) -> dict | None:
    """只保留开始逐次记账前的最后一份体检小结。"""
    if "legacy_scan" in state:
        return state["legacy_scan"] if isinstance(state["legacy_scan"], dict) else None
    scanned_at, mails = state.get("scanned_at"), state.get("mails")
    if (isinstance(scanned_at, (int, float)) and isinstance(mails, list)
            and all(isinstance(mail, dict) for mail in mails)):
        return {"scanned_at": scanned_at, **summarize_scan(mails, scanned_at)}
    return None


def due_reminders(mails: list[dict], now: float,
                  reminded: dict) -> dict[int, list[dict]]:
    """按档位归集本次该喊的邮件；只读 reminded，不写。

    一封邮件同时跨过两档（第一次查就只剩 1 天）只进最急的那档，
    较宽的档在调用方一并标记，避免第二天补喊一次废话。
    """
    due: dict[int, list[dict]] = {}
    for mail in mails:
        left = days_left(mail, now)
        if left is None:
            continue
        hit = next((t for t in sorted(THRESHOLDS) if left <= t), None)
        if hit is None:
            continue
        seen = reminded.get(str(mail.get("mailbox_id")), [])
        # 同档或更急的档喊过才跳过；只喊过 3 天档的，剩 1 天时必须再喊
        if any(t <= hit and t in seen for t in THRESHOLDS):
            continue
        due.setdefault(hit, []).append(mail)
    return due


def _name_list(mails: list[dict]) -> str:
    names = [mail_label(m) for m in mails[:_LIST_CAP]]
    extra = len(mails) - len(names)
    text = "、".join(names)
    return f"{text} 等 {len(mails)} 封" if extra > 0 else text


def _messages(threshold: int, mails: list[dict]) -> tuple[str, str]:
    """(QQ 狐之助版, ntfy 事实版)"""
    listing = _name_list(mails)
    if threshold <= 1:
        qq = (f"🚨 急急急！收件箱有 {len(mails)} 封邮件明天前就会消失："
              f"{listing}！主君现在就去领，过期就没了！")
        ntfy = f"收件箱 {len(mails)} 封邮件明天前到期：{listing}"
    else:
        qq = (f"📮 主君主君——收件箱有 {len(mails)} 封邮件 {threshold} 天内到期："
              f"{listing}。记得上线领一下～")
        ntfy = f"收件箱 {len(mails)} 封邮件 {threshold} 天内到期：{listing}"
    return qq, ntfy


def scanned_today(state: dict, now: float | None = None) -> bool:
    """今天（本地日）是否已经体检过——日课顺风车也算数。"""
    ts = state.get("scanned_at")
    if not isinstance(ts, (int, float)):
        return False
    now = time.time() if now is None else now
    return datetime.fromtimestamp(ts).date() == datetime.fromtimestamp(now).date()


def process_scan(mails: list[dict], now: float | None = None,
                 path=STATE_PATH, send: bool = True):
    """体检结果入账 + 临期提醒。产出的每一行是给运行日志看的播报。"""
    now = time.time() if now is None else now
    state = load_state(path)
    reminded = state.get("reminded") if isinstance(state.get("reminded"), dict) else {}
    # 邮箱里已经不在的邮件（领走或过期）清掉档案，同编号新邮件当新邮件算
    live_ids = {str(m.get("mailbox_id")) for m in mails}
    reminded = {k: v for k, v in reminded.items() if k in live_ids}

    due = due_reminders(mails, now, reminded)
    preferences = load_preferences()
    push_enabled = send and (preferences["qq"] or preferences["ntfy"])
    for threshold in sorted(due):
        group = due[threshold]
        qq, ntfy = _messages(threshold, group)
        delivered = False
        if push_enabled:
            try:
                from .broadcaster import get_broadcaster
                bc = get_broadcaster()
                if bc:
                    delivered = bc.announce(qq if preferences["qq"] else None,
                                            ntfy_text=ntfy if preferences["ntfy"] else None,
                                            title="Maamaru Inbox", tags="warning",
                                            priority="high" if threshold <= 1 else "default")
            except Exception as exc:
                print(f"[收件箱体检] 提醒发送失败: {exc}", flush=True)
        if not delivered:
            detail = "推送关闭，仅记录" if not push_enabled else "未送达，下次检查时可重试"
            yield f"[收件箱体检] {ntfy}（{detail}）"
            continue
        yield f"[收件箱体检] {ntfy}，已推送"
        for mail in group:
            seen = reminded.setdefault(str(mail["mailbox_id"]), [])
            for t in THRESHOLDS:
                if t >= threshold and t not in seen:
                    seen.append(t)
    if not due:
        yield "[收件箱体检] 没有需要新提醒的临期邮件"

    state = {"scanned_at": now, "pending_count": len(mails),
             "mails": [{**m, "days_left": (round(left, 1) if (left := days_left(m, now)) is not None else None)}
                       for m in mails],
             "reminded": reminded, "legacy_scan": legacy_scan_summary(state)}
    _save_state(state, path)

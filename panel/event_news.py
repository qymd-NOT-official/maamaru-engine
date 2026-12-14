"""日服官网活动公告。本地只缓存目录信息和识别出的日期，不保存网页。"""
import asyncio
from datetime import datetime, timedelta
import http.client
import json
import logging
import os
from pathlib import Path
import tempfile
import time
import urllib.request

from touken.event_intel import JP_URL, JST, jp_index, jp_detail, read_jp

_LOG = logging.getLogger(__name__)
TTL = 6 * 3600


def _fetch(url):
    for attempt in range(2):
        try:
            with urllib.request.urlopen(url, timeout=8) as response:
                return response.read(2_000_000).decode("utf-8")
        except (OSError, http.client.HTTPException) as exc:
            if attempt:
                raise OSError("日服公告暂时无法读取") from exc
            time.sleep(1)


def save_calendar(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    f = tempfile.NamedTemporaryFile(dir=path.parent, suffix=".tmp", delete=False)
    temp = Path(f.name)
    try:
        with f:
            f.write(json.dumps(data, ensure_ascii=False).encode("utf-8"))
        os.replace(temp, path)
    finally:
        temp.unlink(missing_ok=True)


def refresh_jp(state_dir, fetch=_fetch, now=None):
    path = state_dir / "events_calendar.json"
    now = time.time() if now is None else now
    cache = read_jp(state_dir)
    old = {}
    if cache:
        old = {row["url"]: row for row in cache["data"]["announcements"]
               if isinstance(row, dict) and isinstance(row.get("url"), str)}
        # 旧版备战记录没有经验倍率，只重读缺字段的公告。
        upgrade = False
        for row in old.values():
            if not row.get("stale") and row.get("benefit") == "经验加倍" and "exp_multipliers" not in row:
                row["stale"] = True
                upgrade = True
        if (not upgrade
                and 0 <= now - cache["fetched_at"] < TTL and not cache.get("partial")):
            return True
    today = datetime.fromtimestamp(now, JST).date()
    cutoff = (today - timedelta(days=40)).isoformat()
    posts = jp_index(fetch(JP_URL))
    partial = False
    if posts[-1]["published"] >= cutoff:
        try:
            posts.extend(jp_index(fetch(JP_URL + "page/2/")))
        except (ValueError, OSError):
            partial = True
    rows = {}
    for post in posts:
        url = post["url"]
        title = post["title"]
        if url in rows or post["published"] < cutoff:
            continue
        if "催物" not in title and "キャンペーン" not in title:
            continue
        previous = old.get(url, {})
        if (previous.get("title") == title and previous.get("published") == post["published"]
                and not previous.get("stale") and (0 <= now - previous.get("checked_at", 0) < TTL
                or (previous.get("end_date") or "9999") < today.isoformat())):
            rows[url] = previous
            continue
        try:
            rows[url] = {**jp_detail(post, fetch(url)), "checked_at": now}
        except (ValueError, OSError):
            partial = True
            if previous:
                rows[url] = {**previous, "stale": True}
    # 翻到更早页的公告不能在活动结束前直接消失。
    for url, row in old.items():
        if row.get("end_date", "") >= today.isoformat():
            rows.setdefault(url, {**row, "stale": True})
    save_calendar(path, {"fetched_at": now, "partial": partial, "data": {
        "source": JP_URL, "announcements": list(rows.values())}})
    return not partial


async def run(refresh):
    """面板活跃时按缓存周期检查，失败后延迟重试。"""
    while True:
        try:
            ok = await asyncio.to_thread(refresh)
        except Exception:
            _LOG.warning("活动情报更新失败，保留本地记录", exc_info=True)
            ok = False
        await asyncio.sleep(TTL if ok else 1800)

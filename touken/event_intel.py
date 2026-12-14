"""两服活动情报。只给规划提供建议，不参与任务调度。"""
from datetime import datetime, timedelta, timezone
import html
import json
import re
import unicodedata

from . import event_briefing, event_timeline

JP_URL = "https://www.toukenranbu.jp/game-topics/"
JST = timezone(timedelta(hours=9))
_DATE = r"(?:(\d{4})年)?(\d{1,2})月(\d{1,2})日(?:\([月火水木金土日]\))?"
_CLOCK = r"(\d{1,2}:\d{2}|メンテナンス(?:終了|開始)時?)"
_PERIOD = re.compile(r"(?:開催|実施)期間[>】:]?" + _DATE + _CLOCK + r"[~〜]" + _DATE + _CLOCK)


def read_jp(state_dir):
    try:
        cache = json.loads((state_dir / "events_calendar.json").read_text(encoding="utf-8"))
        if (cache["data"]["source"] == JP_URL and isinstance(cache["fetched_at"], (int, float))
                and isinstance(cache["data"]["announcements"], list)):
            return cache
    except (OSError, ValueError, KeyError, TypeError):
        pass
    return None


def _text(value):
    return " ".join(html.unescape(re.sub(r"<[^>]*>", " ", value)).split())


def jp_index(page):
    rows = []
    for item in re.findall(r'<li class="archive-Item">(.*?)</li>', page, re.S):
        post = re.search(r'href="https://www\.toukenranbu\.jp/game-topics/(\d+)/"', item)
        day = re.search(r'class="item-Date">(\d{4}\.\d{2}\.\d{2})<', item)
        title = re.search(r'class="item-Title">(.*?)</p>', item, re.S)
        if post and day and title:
            rows.append({"title": _text(title[1]), "url": JP_URL + post[1] + "/",
                         "published": day[1].replace(".", "-")})
    if not rows:
        raise ValueError("未读到日服公告目录")
    return rows


def _period(text, published):
    matches = set(_PERIOD.findall(text))
    if len(matches) != 1:
        return {}
    sy, sm, sd, sc, ey, em, ed, ec = matches.pop()
    year, month = map(int, published.split("-")[:2])
    year = int(sy) if sy else year + (month == 12 and sm == "1") - (month == 1 and sm == "12")
    try:
        start = datetime(year, int(sm), int(sd), tzinfo=JST)
        end = datetime(int(ey) if ey else year + (int(em) < int(sm)), int(em), int(ed), tzinfo=JST)
        result = {"start_date": start.date().isoformat(), "end_date": end.date().isoformat()}
        if ":" in sc:
            start = start.replace(hour=int(sc[:-3]), minute=int(sc[-2:]))
            result["start_at"] = start.isoformat()
        if ":" in ec:
            # 公告写最后可用的一分钟，时间轴采用右开区间。
            end = end.replace(hour=int(ec[:-3]), minute=int(ec[-2:])) + timedelta(minutes=1)
            result["end_at"] = end.isoformat()
        else:
            end += timedelta(days=1)
    except ValueError:
        return {}
    return result if start < end <= start + timedelta(days=90) else {}


def jp_detail(row, page):
    _, sep, body = page.partition('class="article-Body">')
    if not sep or not body.strip():
        raise ValueError("日服公告正文未确认")
    text = unicodedata.normalize("NFKC", _text(body.split('class="detail-Pagenavi"')[0])).replace(" ", "")
    title = unicodedata.normalize("NFKC", row["title"]).replace(" ", "")
    event = re.search(r'催物「([^」]+)」(?:を)?開催', title)
    prep = re.search(r'催物「([^」]+)」への出陣準備', text[:120])
    if not prep:
        prep = re.match(r'「([^~」]+)~[^」]*直前合宿[^」]*」キャンペーン', text)
    info = {**row, **_period(text, row["published"])}
    if event:
        if any(word in title for word in ("予定", "予告", "延期", "中止")):
            info = row
        return {**info, "kind": "event", "name": event[1]}
    if ("期間限定鍛刀" in title and "開催" in title
            and not any(word in title for word in ("予定", "予告", "延期", "中止", "応援"))):
        return {**info, "kind": "forge", "name": row["title"]}
    if prep:
        summary = text.split("。")[0][:110]
        subjects = {"経験値増量": "经验加倍", "ドロップ率2倍": "指定刀剑掉落率加倍",
                    "冬の直前合宿": "冬季战前集训"}
        benefit = next((v for k, v in subjects.items() if k in summary), "备战活动")
        if "催物任務" in summary:
            benefit += "任务"
        boosts = {}
        for label, target in (("「過去」の合戦場", "普通合战场"), ("検非違使", "检非违使"), ("演練", "演练")):
            match = re.search(label + r"[^。・]{0,30}獲得経験値が([0-9]+)倍", text)
            if match:
                boosts[target] = int(match[1])
        return {**info, "kind": "preparation", "name": prep[1],
                "benefit": benefit, "summary": summary, "exp_multipliers": boosts}
    if "遠征" in title and "小判" in title:
        return {**info, "kind": "bonus", "name": row["title"]}
    return {**row, "kind": "other"}


def jp_timeline(rows, now, fresh):
    local = now.astimezone(JST)
    today = local.date().isoformat()
    timeline = event_timeline.build_timeline({}, [], [], now=local)
    timeline["signals"] = []
    for row in rows:
        if not isinstance(row, dict) or row.get("kind") not in ("event", "bonus", "preparation", "forge"):
            continue
        if not row.get("published") or not row.get("name"):
            continue
        if not row.get("start_date"):
            if row["published"] >= (local - timedelta(days=7)).date().isoformat():
                timeline["unverified" if row["kind"] == "event" else "signals"].append(row)
            continue
        start = datetime.fromisoformat(row["start_at"]) if row.get("start_at") else None
        end = datetime.fromisoformat(row["end_at"]) if row.get("end_at") else None
        if (end and local >= end) or today > row["end_date"]:
            continue
        # 维护结束时刻未知，不能在当天零点宣称已开场。
        uncertain = (not start and today == row["start_date"]) or (not end and today == row["end_date"])
        if row["kind"] != "event":
            started = local >= start if start else today > row["start_date"]
            active = bool(fresh and not row.get("stale") and not uncertain and started)
            timeline["signals"].append({**row, "active": active})
            continue
        if uncertain or not fresh or row.get("stale"):
            group = "unverified"
        elif (start and start <= local) or today > row["start_date"]:
            group = "ongoing"
        elif row["start_date"] <= (local + timedelta(days=event_timeline.UPCOMING_DAYS)).date().isoformat():
            group = "upcoming"
        else:
            group = "later"
        timeline[group].append({**row, "precise": bool(start and end)})
    for group in ("upcoming", "later", "ongoing"):
        timeline[group].sort(key=lambda row: row["end_date" if group == "ongoing" else "start_date"])
    return timeline


def cn_forge_signals(announcements, now):
    """限锻只参与资源建议，不能把应援商店或无明确档期的标题当成限锻。"""
    signals = {}
    for post in announcements:
        for row in post["schedule_candidates"]:
            title = row.get("section_title") or row.get("name") or ""
            if not isinstance(title, str) or not re.search(r"期间限定锻刀|限时锻刀|限锻", title):
                continue
            if re.search(r"应援|商店|礼包|开售|预告|取消|延期|道具", title):
                continue
            try:
                start, end = (datetime.fromisoformat(row[key]) for key in ("start_at", "end_at"))
            except (ValueError, TypeError, KeyError):
                continue
            if start.tzinfo and end.tzinfo and start <= now < end:
                signals[title] = {"kind": "forge", "name": title, "active": True,
                                  "start_at": row["start_at"], "end_at": row["end_at"],
                                  "url": post.get("url")}
    return list(signals.values())


def related_guides(timeline):
    """按活动本名关联攻略。备战线索没有活动本体的档期。"""
    guides = [g for g in event_briefing.load_guide()["entries"] if g["kind"] == "event"]
    result = {}
    for phase in ("ongoing", "upcoming", "later", "unverified", "signals"):
        for row in timeline.get(phase, []):
            name = row.get("name") or ""
            for guide in guides:
                aliases = guide.get("planning", {}).get("match") or [
                    guide["name"].split("（")[0].split(" · ")[0], *guide["aliases"]]
                if not any(alias in name for alias in aliases):
                    continue
                key = guide["id"]
                if key not in row.setdefault("guide_ids", []):
                    row["guide_ids"].append(key)
                result.setdefault(key, {"name": guide["name"], "tips": guide["tips"],
                                        "sources": guide["sources"], "phase": phase,
                                        "recommended_level": guide["recommended_level"]})
    return result

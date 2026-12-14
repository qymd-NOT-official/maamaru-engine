import asyncio
import json
from datetime import datetime, timedelta

import pytest
from fastapi.testclient import TestClient

from panel import event_news, server
from touken import event_intel as intel, event_timeline
from touken.telemetry import TelemetryStore

NOW = datetime(2026, 12, 14, 12, tzinfo=intel.JST)
TITLE = "【催物「戦術強化訓練 ～かぼちゃ大作戦～」開催！】"
INDEX = f"""<li class="archive-Item"><a class="item-Link" href="{intel.JP_URL}123/">
<p class="item-Date">2026.12.14</p><p class="item-Title">{TITLE}</p></a></li>"""
DATE = "＜開催期間＞12月15日(火)メンテナンス終了時～1月5日(火)12:59"


def page(text):
    return '<div class="article-Body"><h4>' + text + '</h4></div>'


def entry(title=TITLE, body=DATE):
    return intel.jp_detail({**intel.jp_index(INDEX)[0], "title": title}, page(body))


def test_jp_rollover_and_maintenance():
    item = entry()
    assert item["end_at"] == "2027-01-05T13:00:00+09:00"
    assert "start_at" not in item
    assert intel.jp_timeline([entry(TITLE.replace("開催！", "開催予定"))], NOW, True)["unverified"]
    assert intel.jp_timeline([item], NOW, True)["upcoming"]
    assert intel.jp_timeline([item], NOW + timedelta(days=1), True)["unverified"]
    assert intel.jp_timeline([item], NOW + timedelta(days=2), True)["ongoing"]
    assert intel.jp_timeline([item], NOW, False)["unverified"]
    assert not intel.jp_timeline([item], datetime.fromisoformat(item["end_at"]), True)["ongoing"]


def test_exact_window_and_ambiguous_dates():
    item = entry(body=DATE.replace("メンテナンス終了時", "09:00"))
    assert item["start_at"] == "2026-12-15T09:00:00+09:00"
    assert intel.jp_timeline([item], datetime.fromisoformat(item["start_at"]), True)["ongoing"]
    for body in ("活动未定", DATE + DATE.replace("12:59", "16:59"), DATE.replace("1月5日", "1月35日")):
        assert intel.jp_timeline([entry(body=body)], NOW, True)["unverified"]


def test_preparation_does_not_open_raid_or_pumpkin():
    row = entry("【キャンペーン情報】", "催物「連隊 戦」への出陣準備として経験値増量。 " + DATE)
    tl = intel.jp_timeline([row], NOW, True)
    assert tl["signals"][0]["name"] == "連隊戦"
    xp = entry("【キャンペーン情報】", "催物「連隊戦」への出陣準備として経験値増量。 " + DATE
               + "・演練で相手部隊と戦闘した際の獲得経験値が3倍・検非違使との戦闘時の獲得経験値が5倍")
    assert xp["exp_multipliers"] == {"演练": 3, "检非违使": 5}
    camp = entry("【キャンペーン情報】", "「連隊戦 ～冬の直前合宿～」キャンペーンとして催物任務を開催。" + DATE)
    assert camp["kind"] == "preparation" and camp["benefit"] == "冬季战前集训任务"
    assert not tl["ongoing"] and not tl["upcoming"]
    assert intel.related_guides(tl)["raid"]["phase"] == "signals"
    chocolate = entry(TITLE.replace("かぼちゃ", "ちよこ"))
    assert "pumpkin" not in intel.related_guides(intel.jp_timeline([chocolate], NOW, True))
    assert entry("【キャンペーン情報】", "景趣の販売 " + DATE)["kind"] == "other"


def test_refresh_cache_stale_and_recovery(tmp_path):
    path = tmp_path / "events_calendar.json"
    now = NOW.timestamp()
    def fetch(url):
        return INDEX if url.endswith("/") and not url.endswith("123/") else page(DATE)
    assert event_news.refresh_jp(tmp_path, fetch, now)
    before = path.read_bytes()
    assert event_news.refresh_jp(tmp_path, lambda url: pytest.fail(url), now + 1)
    def offline(url):
        raise OSError()
    with pytest.raises(OSError):
        event_news.refresh_jp(tmp_path, offline, now + event_news.TTL)
    assert path.read_bytes() == before
    def failed_detail(url):
        return offline(url) if url.endswith("123/") else INDEX
    assert not event_news.refresh_jp(tmp_path, failed_detail, now + event_news.TTL)
    cache = json.loads(path.read_text(encoding="utf-8"))
    assert cache["partial"]
    assert intel.jp_timeline(cache["data"]["announcements"], NOW, True)["unverified"]
    assert event_news.refresh_jp(tmp_path, fetch, now + event_news.TTL + 1)
    assert not json.loads(path.read_text(encoding="utf-8"))["partial"]


def test_previous_card_does_not_mask_new_cn_announcement():
    cand = {"name": "联队战", "start_at": "2026-12-15T10:00:00+08:00",
            "end_at": "2027-01-03T05:00:00+08:00"}
    cards = {"联队战": {"start_date": "2026-06-01", "end_date": "2026-06-15"}}
    tl = event_timeline.build_timeline(cards, [], [{"schedule_candidates": [cand]}], now=NOW)
    assert intel.related_guides(tl)["raid"]["phase"] == "unverified"


def test_cn_uses_section_not_announcement_for_missing_name():
    candidates = [{"name": None, "section_title": "南瓜大作战活动开启"},
                  {"name": None, "section_title": "南瓜大作战便利道具开售"}]
    ann = {"title": "巧克力大作战", "schedule_candidates": candidates}
    tl = event_timeline.build_timeline({}, [], [ann], now=NOW)
    assert len(tl["unverified"]) == 1
    assert intel.related_guides(tl)["pumpkin"]["phase"] == "unverified"


def test_both_event_difficulties_can_be_recommended():
    tl = {"ongoing": [{"name": "对百鬼夜行迎击作战"}]}
    assert set(intel.related_guides(tl)) == {"hyakki-low-c", "hyakki-high-strong-c"}


def test_news_clock_uses_current_server_and_stops(monkeypatch):
    async def one_tick(delay):
        assert delay == 1800
        raise asyncio.CancelledError
    monkeypatch.setattr(event_news.asyncio, "sleep", one_tick)
    monkeypatch.setattr(server, "_load_events_calendar", lambda: pytest.fail("不读国服"))
    monkeypatch.setattr(event_news, "refresh_jp", lambda directory: False)
    token = server._server_mode.set((False, True))
    try:
        with pytest.raises(asyncio.CancelledError):
            asyncio.run(event_news.run(server._refresh_event_news))
    finally:
        server._server_mode.reset(token)


def test_jp_advice_only_for_confirmed_window(tmp_path, monkeypatch):
    db = TelemetryStore(tmp_path / "jp.db")
    monkeypatch.setattr(server, "JP_DATA_DIR", tmp_path)
    monkeypatch.setattr(server, "_telemetry_store_for", lambda s: db if s == "jp" else pytest.fail(s))
    monkeypatch.setattr(server, "_load_panel_settings", lambda s: {})
    monkeypatch.setattr(server, "_load_events_calendar", lambda: pytest.fail("不能联网"))
    from touken import jp_planning
    report = jp_planning.report
    monkeypatch.setattr(jp_planning, "report", lambda *a: report(*a, now=NOW))
    path = tmp_path / "state" / "events_calendar.json"
    cache = {"fetched_at": NOW.timestamp(), "data": {"source": intel.JP_URL, "announcements": [entry()]}}
    event_news.save_calendar(path, cache)
    client = TestClient(server.app)
    url = "/api/planning/events?server=jp"
    try:
        before = path.read_bytes()
        assert client.get("/api/events?server=jp").json()["source"] == intel.JP_URL
        assert "signals" in client.get("/api/events/timeline?server=jp").json()
        data = client.get(url).json()
        assert data["advice_only"] and data["server"] == "jp"
        plan = data["guides"]["pumpkin"]["advice"]
        assert plan["period"]["phase"] == "upcoming"
        assert plan["budget"]["source"] == "script" and plan["budget"]["updates"] == 4
        assert path.read_bytes() == before
        cache["fetched_at"] -= event_news.TTL
        event_news.save_calendar(path, cache)
        assert "advice" not in client.get(url).json()["guides"]["pumpkin"]
        assert client.get("/api/planning/events?server=other").status_code == 400
    finally:
        db.close()

from datetime import datetime

import pytest
from fastapi.testclient import TestClient

from panel import event_news, server
from touken import event_intel as intel, raid_planning as raid

NOW = datetime(2026, 12, 14, 20, tzinfo=intel.JST)


def snapshot(rows=(), timeline=None, now=NOW):
    return {"server": "jp", "generated_at": now.timestamp(),
            "calendar": {"announcements": {"fresh": True}, "timeline": timeline or {}},
            "resources": {"小判": {"fresh": True, "count": 5000}}, "koban_budgets": [],
            "swords": {"fresh": True, "entries": rows},
            "home": {k: {"fresh": True, "value": []} for k in ("parties", "repair", "kiwame_return")}}


def sword(i, kind="短刀", level=95, **kw):
    return {"name_zh": f"刀{i}", "sword_catalog_id": str(i), "observation_id": str(i),
            "sword_type": kind, "level": level, "form_status": "normal", "fatigue": 80,
            "survival": 31, "survival_max": 33, "fresh": True, **kw}


def signal():
    return {"name": "連隊戦", "kind": "preparation", "published": "2026-12-08",
            "start_date": "2026-12-08", "end_date": "2026-12-15",
            "end_at": "2026-12-15T13:00:00+09:00",
            "exp_multipliers": {"演练": 3, "检非违使": 5, "普通合战场": 2}}


def test_boosts_are_not_raid_dates_or_run_targets(monkeypatch):
    data = snapshot(timeline=intel.jp_timeline([signal()], NOW, True))
    monkeypatch.setattr(server, "api_planning_snapshot", lambda name: data)
    monkeypatch.setattr(server, "_load_panel_settings", lambda s: pytest.fail("不能用单次出阵计划"))
    client = TestClient(server.app)
    report = client.get("/api/planning/events?server=jp").json()["guides"]["raid"]["advice"]
    assert report["period"] == {"phase": "preparation", "event": None}
    assert [a["multiplier"] for a in report["boosts"][0]["actions"]] == [3, 2, 5]
    assert report["budget"]["target_runs"] is None
    assert report["budget"]["future_refills"] is None
    assert all(r["cost_if_timely"] is None for r in report["budget"]["scenarios"])
    url = "/api/planning/raid?server=jp"
    assert client.get(url + "&tickets=-1").status_code == 422
    assert client.post(url).status_code == 405
    assert client.get(url + "&runs=0").json()["budget"]["scenarios"][0]["cost_max"] == 0


@pytest.mark.parametrize("time", ["2026-12-07T23:00", "2026-12-08T01:00", "2026-12-15T13:00"])
def test_not_yet_active_or_closed(time):
    now = datetime.fromisoformat(time).replace(tzinfo=intel.JST)
    data = snapshot(timeline=intel.jp_timeline([signal()], now, True), now=now)
    assert raid.plan(data)["boosts"] == []


def test_no_unverified_boost():
    for item in (dict(signal(), stale=True), dict(signal(), name="かぼちゃ大作戦")):
        assert raid.plan(snapshot(timeline=intel.jp_timeline([item], NOW, True)))["boosts"] == []
    assert not raid.plan(snapshot(timeline=intel.jp_timeline([signal()], NOW, False)))["boosts"]


def test_budget_uses_server_reset_clock_and_separate_reserves():
    event = {"name": "連隊戦", "start_at": "2026-12-15T05:00:00+09:00",
             "end_at": "2026-12-16T05:00:00+09:00"}
    data = snapshot(timeline={"upcoming": [event]})
    data["koban_budgets"] = [{"event": "連隊戦", "amount": 500}, {"event": "江户城", "amount": 1500}]
    plan = raid.plan(data, runs=20, reserve=500)["budget"]
    assert plan["tickets"] == 6 and plan["future_refills"] == 3
    assert plan["scenarios"][0] == {"runs": 20, "cost_max": 4200, "cost_if_timely": 3300,
                                    "shortfall_at_max": 1200, "forecast": None}
    assert "仍差300小判" in plan["notes"][-1]
    assert "无需" in raid.plan(data, runs=10)["budget"]["notes"][-1]
    data["server"] = "cn"
    assert raid.plan(data, runs=20)["budget"]["future_refills"] == 6


def test_running_event_no_second_opening_gift():
    event = {"name": "連隊戦", "end_at": "2026-12-15T16:00:00+09:00"}
    data = snapshot(timeline={"ongoing": [event]})
    data["resources"]["小判"]["count"] = None
    plan = raid.plan(data, runs=5)["budget"]
    assert plan["tickets"] is None and plan["scenarios"][0]["shortfall_at_max"] is None
    assert raid.plan(data, runs=5, tickets=1)["budget"]["scenarios"][0]["cost_if_timely"] == 300


def test_partial_day_team_and_priority():
    rows = [sword(i) for i in range(5)] + [sword(5, level=56), sword(6, "太刀", 60),
            sword(7, "太刀", 99), sword(8, survival=1), sword(9, "太刀", 1),
            sword(10, "太刀", 98, sword_catalog_id="6"), sword(11, "太刀", 60)]
    data = snapshot(rows)
    data["home"]["repair"]["value"] = [{"name": "刀11"}]
    data["swords"]["fresh"] = False
    f = raid.plan(data)["formation"]
    assert len(f["teams"]) == 1 and len(f["alternates"]) == 2
    members = f["teams"][0]["members"] + f["alternates"]
    assert len({r["observation_id"] for r in members}) == 8
    assert f["train_first"][0]["name"] == "刀5"
    assert all(r["level"] < 99 for r in f["train_first"])
    assert "仅" in "".join(f["notes"]) or "参考" in "".join(f["notes"])


def test_two_full_teams_and_no_fatigued_training():
    data = snapshot([sword(i) for i in range(6)] + [sword(i, "太刀") for i in range(6, 11)]
                    + [sword(11, "太刀", 60, fatigue=10)])
    f = raid.plan(data)["formation"]
    assert [t["role"] for t in f["teams"]] == ["夜战", "昼战"]
    assert all(r["name"] != "刀11" for r in f["train_first"])


def test_old_xp_cache_refetch_only_missing_details(tmp_path):
    url = intel.JP_URL + "10/"
    row = dict(signal(), url=url, title="【キャンペーン情報】", benefit="经验加倍", checked_at=NOW.timestamp())
    del row["exp_multipliers"]
    event_news.save_calendar(tmp_path / "events_calendar.json", {"fetched_at": NOW.timestamp(),
        "data": {"source": intel.JP_URL, "announcements": [row]}})
    def fetch(path):
        if path == url:
            return ('<div class="article-Body">催物「連隊戦」への出陣準備として経験値増量。'
                    '＜開催期間＞12月8日(火)メンテナンス終了時～12月15日(火)12:59'
                    '・演練で相手部隊と戦闘した際の獲得経験値が3倍</div>')
        return (f'<li class="archive-Item"><a href="{url}"><p class="item-Date">2026.12.08</p>'
                '<p class="item-Title">【キャンペーン情報】</p></a></li>')
    assert event_news.refresh_jp(tmp_path, fetch, NOW.timestamp())
    assert intel.read_jp(tmp_path)["data"]["announcements"][0]["exp_multipliers"] == {"演练": 3}

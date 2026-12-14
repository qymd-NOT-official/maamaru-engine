from copy import deepcopy
from datetime import datetime, timedelta

from fastapi.testclient import TestClient
import pytest

from panel import server
from touken import daily_advice, event_intel

NOW = datetime.fromisoformat("2026-12-15T01:00:00+08:00")


def data(server_name="cn"):
    return {"server": server_name, "generated_at": NOW.timestamp(), "freshness_seconds": 600,
            "calendar": {"announcements": {"fresh": True}, "timeline": {}},
            "resources": {key: {"count": 8000, "fresh": True} for key in ("小判", "玉钢", "砥石")},
            "koban_budgets": [], "goals": [], "swords": {"fresh": True, "entries": []},
            "home": {key: {"fresh": True, "value": []} for key in ("repair", "parties", "kiwame_return")}}


def event(name, hours=72, **kwargs):
    return {"name": name, "end_at": (NOW + timedelta(hours=hours)).isoformat(), **kwargs}


def test_decision_timed_boost_then_resource_then_event(monkeypatch):
    d = data("jp")
    d["calendar"]["timeline"] = {
        "signals": [event("連隊戦", 6, active=True, kind="preparation", exp_multipliers={"演练": 3})],
        "ongoing": [event("かぼちゃ大作戦")]}
    d["koban_budgets"] = [{"event": "南瓜", "amount": 5000}, {"event": "联队战", "amount": 4000}]
    original = deepcopy(d)
    monkeypatch.setattr(server, "api_planning_snapshot", lambda s: d)
    monkeypatch.setattr(server, "_load_panel_settings", lambda *a: pytest.fail("不读单次挂机设置"))
    client = TestClient(server.app)
    url = "/api/planning/today?server=jp"
    answer = client.get(url).json()
    assert answer["server"] == "jp" and answer["advice_only"]
    assert answer["primary"]["kind"] == "training"
    assert [x["kind"] for x in answer["next"]] == ["expedition", "event"]
    assert answer["next"][0]["shortfall"] == 1000
    assert d == original
    assert client.post(url).status_code == 405
    d["generated_at"] += 6 * 3600
    assert client.get(url).json()["primary"]["kind"] == "expedition"


def test_manual_budget_preserved_without_assuming_default_collection_goal():
    d = data()
    d["calendar"]["timeline"]["ongoing"] = [event("联队战", budget={})]
    d["koban_budgets"] = [{"event": "联队战", "amount": 30000, "manual_amount": 3000,
                            "source": "estimated"}]
    d["goals"] = [{"kind": "resource", "resource": "小判", "target": n} for n in (4000, 6000)]
    result = daily_advice.decide(d)
    assert result["resources"]["reserved_koban"] == 3000
    assert result["primary"]["shortfall"] == 1000
    budget = d["calendar"]["timeline"]["ongoing"][0]["budget"]
    budget.update(tama_target_custom=True, tama_observed_at=NOW.timestamp())
    assert daily_advice.decide(d)["primary"]["shortfall"] == 28000
    d["resources"]["小判"]["fresh"] = False
    result = daily_advice.decide(d)
    assert result["resources"]["needs_update"] == ["小判"]
    assert result["primary"]["kind"] == "event"


def test_no_cost_from_script_and_no_default_purchase():
    d = data()
    d["calendar"]["timeline"]["ongoing"] = [event("南瓜大作战"), event("百鬼夜行", 5)]
    d["resources"]["小判"]["count"] = 0
    result = daily_advice.decide(d)
    assert result["primary"]["urgent"] and result["primary"]["event"] == "百鬼夜行"
    assert not result["resources"]["shortfalls"]
    assert result["next"][0]["team"]["members"] == []


def test_refill_excludes_end_and_does_not_assume_spare_tickets():
    d = data()
    row = event("对百鬼夜行迎击作战", 4, refill={"refill_hours": [5, 17], "refill_amount": 3, "ticket_cap": 6})
    d["calendar"]["timeline"]["ongoing"] = [row]
    assert daily_advice.decide(d)["primary"]["refill"] is None
    row.update(event(row["name"], 30))
    assert daily_advice.decide(d)["primary"]["refill"]["at"] == "2026-12-15T05:00:00+08:00"
    d["generated_at"] += 4 * 3600
    assert daily_advice.decide(d)["primary"]["refill"]["at"] == "2026-12-15T17:00:00+08:00"


def test_forge_and_material_shortfall():
    d = data()
    row = {"section_title": "鬼丸国纲 期间限定锻刀", "start_at": NOW.isoformat(),
           "end_at": (NOW + timedelta(hours=8)).isoformat()}
    posts = [{"schedule_candidates": [row, dict(row, section_title="限锻应援开售"), row]}]
    signals = event_intel.cn_forge_signals(posts, NOW)
    assert len(signals) == 1
    assert not event_intel.cn_forge_signals(posts, NOW + timedelta(hours=8))
    d["calendar"]["timeline"]["signals"] = signals
    d["goals"] = [{"kind": "resource", "resource": "玉钢", "target": 10000}]
    result = daily_advice.decide(d)
    assert "玉钢" in result["primary"]["reason"]
    assert result["next"][0]["resource"] == "玉钢"
    d["calendar"]["announcements"]["fresh"] = False
    assert daily_advice.decide(d)["primary"]["resource"] == "玉钢"


def test_jp_forge_and_no_calendar():
    post = {"title": "期間限定鍛刀キャンペーン開催！", "published": "2026-12-14"}
    row = event_intel.jp_detail(post, '<div class="article-Body">開催期間12月14日10:00～12月15日10:00</div>')
    d = data("jp")
    d["calendar"]["timeline"] = event_intel.jp_timeline([row], NOW, True)
    assert daily_advice.decide(d)["primary"]["kind"] == "forge"
    d["calendar"] = None
    assert daily_advice.decide(d)["primary"] is None


def test_overlapping_events_reprioritize_with_fresh_stock_and_player_progress():
    d = data()
    d["goals"] = [{"kind": "resource", "resource": "砥石", "target": 9000}]
    d["koban_budgets"] = [{"event": "南瓜", "amount": 10000, "source": "manual"}]
    budget = {"tama_target_custom": True, "tama_remaining": 55, "tama_observed_at": NOW.timestamp()}
    timeline = d["calendar"]["timeline"]
    timeline["ongoing"] = [event("联队战", 5, budget=budget), event("南瓜大作战", 8)]
    timeline["signals"] = [event("限时锻刀", 2, kind="forge", active=True)]
    result = daily_advice.decide(d)
    assert result["primary"]["kind"] == "forge"
    assert [a["event"] for a in result["next"]] == ["联队战", "南瓜大作战"]
    assert "暂缓" in result["next"][0]["reason"]
    assert result["deferred"][0]["resource"] == "小判"
    budget["tama_remaining"] = 0
    d["resources"]["小判"]["count"] = 12000
    result = daily_advice.decide(d)
    assert result["next"][0]["event"] == "南瓜大作战"
    assert result["next"][1]["resource"] == "砥石"
    assert "暂缓" not in result["next"][0]["reason"]
    assert any("已达到" in line for line in result["notes"])
    assert any("无需" in line for line in result["notes"])

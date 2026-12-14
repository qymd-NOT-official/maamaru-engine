from datetime import datetime

from fastapi.testclient import TestClient
import pytest

from panel import server
from touken import pumpkin_planning as pumpkin


def snapshot(region="cn", rows=(), koban=1000):
    return {
        "server": region, "generated_at": datetime.fromisoformat("2026-10-01T11:00:00+08:00").timestamp(),
        "calendar": None, "resources": {"小判": {"count": koban, "fresh": True}},
        "koban_budgets": [], "swords": {"entries": rows, "fresh": True},
        "home": {k: {"value": [], "fresh": True} for k in ("parties", "repair", "kiwame_return")},
    }


def sword(i, kind="短刀", level=55, **kw):
    return {"observation_id": str(i), "sword_catalog_id": str(i), "name_zh": f"候选{i}",
            "level": level, "form_status": "normal", "survival": 31, "survival_max": 33,
            "sword_type": kind, "tou_level": 2, "fresh": True, "fatigue": 60, **kw}


def test_preview_unknown_tokens_and_no_other_server_routes():
    data = snapshot()
    data["koban_budgets"] = [{"event": "江户城", "amount": 200},
                             {"event": "南瓜大作战", "amount": 900}]
    plan = pumpkin.plan(data, updates=2, reserve=100)
    assert plan["period"]["phase"] == "preview"
    b = plan["budget"]
    assert (b["cost_min"], b["cost_max"], b["usable"]) == (0, 1800, 700)
    assert (b["shortfall_at_min"], b["shortfall_at_max"]) == (0, 1100)
    assert b["routes_if_all_great_success"][0]["code"] == "B1"
    assert b["routes_if_all_great_success"][0]["great_successes_needed"] == 6
    jp = pumpkin.plan(snapshot("jp"), updates=2, tokens=0)["budget"]
    assert jp["routes_if_all_great_success"] == []
    assert jp["cost_min"] == jp["cost_max"] == 1800


def test_unknown_stock_and_zero_spend():
    b = pumpkin.plan(snapshot(koban=None), updates=4, tokens=1)["budget"]
    assert b["shortfall_at_max"] is None and b["cost_max"] == 2700
    assert pumpkin.plan(snapshot(koban=0), updates=0)["budget"]["shortfall_at_max"] == 0


def test_precise_resets_use_server_clock_and_exclude_end():
    data = snapshot("jp")
    event = {"name": "戦術強化訓練 ～かぼちゃ大作戦～",
             "start_at": "2026-10-02T16:00:00+09:00", "end_at": "2026-10-05T04:00:00+08:00"}
    data["calendar"] = {"timeline": {"upcoming": [event]}}
    immediate = pumpkin.plan(data, updates=10)["budget"]
    assert immediate["future_resets"] == 2
    assert immediate["cost_min"] == immediate["cost_max"] == 5400
    spread = pumpkin.plan(data, updates=10, spread=True)["budget"]
    assert spread["cost_min"] == 1800 and spread["cost_max"] == 5400
    data["server"] = "cn"
    assert pumpkin.plan(data, updates=10)["budget"]["available_tokens"] is None
    data["server"] = "jp"
    data["calendar"]["timeline"] = {"ongoing": [event]}
    data["generated_at"] = datetime.fromisoformat("2026-10-03T05:00:00+09:00").timestamp()
    ongoing = pumpkin.plan(data, updates=10)["budget"]
    assert ongoing["available_tokens"] is None and ongoing["future_resets"] == 1


def test_unconfirmed_dates_and_chocolate_are_not_pumpkin_windows():
    data = snapshot("jp")
    data["calendar"] = {"timeline": {
        "ongoing": [{"name": "战术强化训练～巧克力大作战～"}],
        "unverified": [{"name": "南瓜大作战", "start_at": "2026-10-02T05:00:00+09:00"}]}}
    plan = pumpkin.plan(data, updates=4, spread=True)
    assert plan["period"]["phase"] == "unverified"
    assert plan["budget"]["future_resets"] is None and plan["budget"]["cost_max"] == 3600


def test_team_constraints_and_duplicate_identity(monkeypatch):
    monkeypatch.setattr(pumpkin.sword_db, "all_swords", lambda: {"2": {"school": "粟田口"}})
    rows = [sword(1), sword(2, "胁差"), sword(3, "打刀"), sword(4, "太刀"),
            sword(5), sword(6), sword(7, level=80, human={"favorite": True}),
            sword(8, "太刀", level=99), sword(9, level=49), sword(10, survival=1),
            sword(11, "胁差", sword_catalog_id="2", level=51), sword(12, level=50),
            sword(13, level=50), sword(14, level=50, form_status="unknown")]
    data = snapshot(rows=rows)
    data["home"]["parties"]["value"] = [{"finished_at": "later", "members": [{"name": "候选12"}]}]
    data["home"]["repair"]["value"] = [{"name": "候选13·Lv50"}]
    team = pumpkin.plan(data, updates=1)["beginner"]
    ids = {m["observation_id"] for m in team["members"]}
    assert len(ids) == 6 and {"11", "3", "4", "7"} <= ids
    assert not ids.intersection({"2", "8", "9", "10", "12", "13", "14"})
    assert not team["missing"] and all(m["reasons"] for m in team["members"])


def test_not_enough_trainees_does_not_fill_with_level_99():
    data = snapshot(rows=[sword(1, "胁差", 37, form_status="kiwame"), sword(2, "打刀", 99)])
    team = pumpkin.plan(data, updates=1)["beginner"]
    assert len(team["members"]) == 1
    assert "二刀开眼" in team["missing"] and "初始合计30级" in team["missing"]


@pytest.mark.parametrize("region,expected", [("cn", 12), ("jp", 0)])
def test_endpoint_is_read_only_and_uses_own_script(monkeypatch, region, expected):
    data = snapshot(region)
    monkeypatch.setattr(server, "api_planning_snapshot", lambda s: data)
    monkeypatch.setattr(server, "_load_panel_settings", lambda s: {
        "params": {"pumpkin": {"runs": 12}, "jp-pumpkin": {"max_skips": 0}}})
    client = TestClient(server.app)
    url = "/api/planning/pumpkin?server=" + region
    result = client.get(url).json()
    assert result["advice_only"] and result["budget"]["updates"] == expected
    assert client.get(url + "&updates=2&tokens=1").json()["budget"]["cost_max"] == 900
    assert client.get(url + "&tokens=-1").status_code == 422
    assert client.post(url).status_code == 405


def test_forecast_counts_whole_days_and_requires_current_stock():
    data = snapshot()
    data["calendar"] = {"timeline": {"upcoming": [
        {"name": "南瓜大作战", "start_at": "2026-10-04T10:00:00+08:00"}]}}
    stock = data["resources"]["小判"]
    stock.update(daily_net=500, days_observed=4)
    b = pumpkin.plan(data, updates=2, tokens=0, reserve=200)["budget"]
    assert b["shortfall_at_max"] == 1000
    assert b["forecast"] == {"days": 2, "expected_koban": 2000, "shortfall_at_max": 0}
    assert b["routes_if_all_great_success"] == []
    stock["fresh"] = False
    assert pumpkin.plan(data, updates=2)["budget"]["forecast"] is None
    stock.update(fresh=True, daily_net=None)
    assert pumpkin.plan(data, updates=2)["budget"]["forecast"] is None

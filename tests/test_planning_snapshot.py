import json
import time
from datetime import datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient

from panel import server
from touken import advisor, event_history, game_sword_archive, jp_planning
from touken.telemetry import TelemetryStore

TZ = timezone(timedelta(hours=8))


@pytest.fixture
def stores(tmp_path, monkeypatch):
    cn = TelemetryStore(tmp_path / "cn.db")
    jp = TelemetryStore(tmp_path / "jp.db")
    state = tmp_path / "cn"
    state.mkdir()
    monkeypatch.setattr(server, "STATUS_DIR", state)
    monkeypatch.setattr(server, "JP_DATA_DIR", tmp_path / "jp")
    monkeypatch.setattr(server, "_CONFIG_PATH", tmp_path / "no-config")
    monkeypatch.setattr(server, "_telemetry_store_for", lambda s: jp if s == "jp" else cn)
    monkeypatch.setattr(server, "_load_events_calendar", lambda: pytest.fail("不可刷新日历"))
    monkeypatch.setattr(event_history, "archive_if_finished", lambda *a, **kw: pytest.fail("不可归档"))
    monkeypatch.setattr(cn, "bind_sword_annotation_serials", lambda rows: pytest.fail("不可写标注"))
    yield cn, jp
    cn.close()
    jp.close()


def record(store, ts, kind, **data):
    store._conn().execute("INSERT INTO events(ts,script,event_type,payload) VALUES(?,?,?,?)",
                          (ts, "jp_listener", kind, json.dumps(data)))
    store._conn().commit()


def test_empty_snapshot_and_bad_server(stores):
    client = TestClient(server.app)
    assert client.get("/api/planning/snapshot?server=other").status_code == 400
    assert client.get("/api/planning/today?server=other").status_code == 400
    for name in ("cn", "jp"):
        today = client.get("/api/planning/today?server=" + name).json()
        assert today["server"] == name and today["advice_only"]
        assert not today["resources"]["shortfalls"]
        data = client.get("/api/planning/snapshot?server=" + name).json()
        assert data["server"] == name
        assert data["resources"]["小判"] == {
            "count": None, "observed_at": None, "fresh": False, "daily_net": None, "days_observed": 0}
        assert data["home"]["parties"]["value"] is None
        assert not data["swords"]["known"]
        assert data["goals"] == []
        assert ("jp-pumpkin" in data["registered_scripts"]) == (name == "jp")
        assert ("pumpkin" in data["registered_scripts"]) == (name == "cn")
        assert (data["calendar"] is None) == (name == "jp")


def test_partial_updates_keep_individual_times_and_unknown_party(stores):
    _, jp = stores
    now = int(time.time()) - 1
    old = now - 86400
    stamp = datetime.fromtimestamp(now, TZ).strftime("%Y-%m-%d %H:%M:%S")
    record(jp, old, "training.captured", roster_scope="full", swords=[
        {"serial_id": i, "sword_id": 3, "level": 1} for i in (1, 2)])
    record(jp, now, "training.captured", roster_scope="partial",
           swords=[{"serial_id": 1, "sword_id": 3, "level": 9}])
    record(jp, now, "home.observed", parties_observed_at=stamp,
           parties=[{"party_no": 2, "members": [], "finished_at": None}],
           repair_observed_at=stamp, repair=[])
    record(jp, old, "inventory.captured", resources={"木炭": 12})
    record(jp, now, "inventory.captured", resources={"小判": 0})
    jp._conn().execute("PRAGMA query_only=ON")
    data = server.api_planning_snapshot("jp")
    assert data["swords"]["complete"] and not data["swords"]["fresh"]
    rows = {r["serial_id"]: r for r in data["swords"]["entries"]}
    assert rows[1]["level"] == 9 and rows[1]["fresh"]
    assert rows[2]["observed_at"] == old and not rows[2]["fresh"]
    assert rows[1]["locked"] is None and rows[1]["survival"] is None
    assert data["home"]["parties"]["value"][0]["members"] is None
    assert data["home"]["repair"] == {"value": [], "fresh": True, "observed_at": now}
    assert data["resources"]["小判"]["count"] == 0
    assert data["resources"]["木炭"]["count"] == 12
    assert not data["resources"]["木炭"]["fresh"]
    assert data["boxed_koban"] is None


def test_snapshot_reads_cn_cache_without_changing_files(stores, tmp_path):
    cn, _ = stores
    state = server.STATUS_DIR
    ts = int(time.time()) - 86400
    (state / "events_calendar.json").write_text(json.dumps({
        "fetched_at": ts, "data": {"announcements": [
            {"title": "测试公告", "schedule_candidates": [
                {"name": "南瓜大作战", "start_at": "2099-12-01T00:00:00+08:00"}]}]}}))
    game_sword_archive.archive_path(cn).write_text(json.dumps({
        "schema": 1, "complete_at": ts,
        "swords": {"7": {"serial_id": 7, "sword_id": 3, "observed_at": ts, "level": 50}}}))
    path = state / advisor.GOALS_FILENAME
    path.write_text(json.dumps([{"id": 1, "resource": "小判", "target": 1200,
                                 "deadline": "2020-01-01"}]))
    advisor.add_goal(path, resource="玉钢", target=600, goal_mode="amount_target")

    def files():
        return {p: p.read_bytes() for p in tmp_path.rglob("*.json")}

    before = files()
    cn._conn().execute("PRAGMA query_only=ON")
    data = server.api_planning_snapshot()
    assert files() == before
    assert data["calendar"]["announcements"] == {"observed_at": ts, "fresh": False}
    assert data["calendar"]["timeline"]["unverified"][0]["announcement"] == "测试公告"
    assert data["swords"]["entries"][0]["serial_id"] == 7
    assert [g["resource"] for g in data["goals"]] == ["玉钢"]
    assert len(advisor.load_goals(path)) == 2


def test_jp_rate_uses_observed_days_only(stores, tmp_path):
    _, jp = stores
    now = datetime(2026, 12, 14, 12, tzinfo=TZ)
    ts = (now - timedelta(days=3)).timestamp()
    record(jp, ts, "inventory.captured", resources={"小判": 100})
    record(jp, ts + 60, "inventory.captured", resources={"小判": 300})
    plan = jp_planning.report(jp, tmp_path / "goals.json", now=now)
    assert plan["rates"]["小判"] == {"daily": 200, "days_observed": 1}
    assert plan["rates"]["木炭"]["daily"] is None

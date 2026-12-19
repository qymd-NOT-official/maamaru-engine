from datetime import datetime
import json

from panel import daily_chores
from touken.sword_receipts import build_receipts, write_receipts
from touken.telemetry import TelemetryStore

RESET = datetime.fromisoformat("2026-12-19T04:00:00+08:00").timestamp()


def read(store, *keys, offset=100):
    return daily_chores.preview([dict(type=k) for k in keys], {}, now=RESET + offset, path=store.db_path)


def insert(store, rows):
    with store._conn() as db:
        db.executemany("INSERT INTO events(ts, event_type, payload) VALUES(?,?,?)",
                       [(RESET + t, kind, json.dumps(payload)) for t, kind, payload in rows])


def test_wins_and_forge_results(tmp_path):
    store = TelemetryStore(tmp_path / "test.db")
    insert(store, [
        (-1, "forge.started", dict(slot=2, count=1)),
        (0, "forge.collected", dict(slot=2)),
        (1, "practice.result", dict(won=True, dry_run=True)),
        (2, "practice.result", dict(won=False, wins=2)),
        (3, "practice.result", dict(won=True, wins=3)),
        (4, "daily.observed", dict(action="practice")),
        (5, "task_rewards.claimed", dict(tab="日课")),
        (6, "naihanka.gains", dict(gains=[])),
        (7, "dismantle.completed", dict(serial_ids=[1])),
        (8, "synthesize.completed", dict(confirmed=False)),
        (9, "signin.claimed", dict(evidence="reward_detail")),
        (10, "free_gift.claimed", dict(evidence="sold_out")),
    ])
    assert read(store, "forge", "practice", "naihanka", "dismantle", "synthesize", "signin", "free_gift") == [
        "点火未确认 · 收刀 1 振", "已确认 1 胜 · 目标 3 胜", "尚未确认",
        "已确认完成", "尚未确认", "已领取", "已领取"]
    insert(store, [
        (11, "forge.started", dict(slot=1, count=1)),
        (12, "forge.started", dict(slot_no=1, receipt_key="sync")),
        (13, "forge.tenren", dict(batch=1)),
        (14, "forge.collected", dict(endpoint="/forge/fastmultiple", receipt_key="batch", swords=[{}]*10)),
        (15, "synthesize.completed", dict(confirmed=True)),
    ])
    assert read(store, "forge", "synthesize") == ["点火 11 振 · 收刀 11 振", "已确认完成"]
    assert daily_chores.forge_target(dict(times=2, forge_limited="true", ten_batches=3)) == 30
    assert read(store, "forge", offset=86400) == ["点火未确认 · 收刀未确认"]


def ev(ep, sec, request=False, **payload):
    return dict(endpoint=ep, direction="C->S" if request else "S->C", status=200,
                payload={"status": 0, "now_time": RESET + sec, **payload})


def test_manual_actions_only_on_confirmed_results(tmp_path):
    store = TelemetryStore(tmp_path / "test.db")
    compose = "/composition/compose"
    dismantle = "/sword/dismantle_many"
    battle = "/battle/practicebattle"
    req = ev(compose, 1, True, base_id="123", material_id="456")
    good = ev(compose, 2, sword={"serial_id": 123})
    assert not build_receipts([req, ev(compose, 2, sword={"serial_id": 777})])
    assert not build_receipts([req, req, good])
    assert not build_receipts([ev(dismantle, 1, True, serial_ids="23"), ev(dismantle, 2, status=1)])
    events = [req, good, ev(dismantle, 3, True, serial_ids="23,25"), ev(dismantle, 4),
              ev(battle, 5, result={"rank": 2}), ev(battle, 6, result={"rank": 999}),
              ev("/duty/start", -60, duty={"finished_at": "2026-12-19 08:00:00"})]
    receipts = build_receipts(events)
    assert len(receipts) == 4
    assert "material_id" not in str(receipts)
    assert write_receipts(store, receipts)["written"] == 4
    assert write_receipts(store, receipts)["written"] == 0
    assert read(store, "synthesize", "dismantle", "practice", "naihanka") == [
        "已确认完成", "已确认完成", "已确认 1 胜 · 目标 3 胜", "内番中 · 12/19 08:00 结束"]
    assert read(store, "naihanka", offset=14400) == ["上次内番已到期，待核对"]
    write_receipts(store, build_receipts([ev("/duty/complete", 42)]))
    assert read(store, "naihanka") == ["尚未确认"]


def test_missing_store_not_created(tmp_path):
    path = tmp_path / "absent.db"
    assert daily_chores.preview([{"type": "forge"}], {}, path=path) == ["暂时读不到本地记录"]
    assert not path.exists()

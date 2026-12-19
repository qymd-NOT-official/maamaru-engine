from types import SimpleNamespace
from unittest.mock import Mock

import numpy as np

from panel import delegation, delegation_limits as limits
from test_daily_chores import ev, read, RESET
from touken.flows.daily_task_check import pending
from touken.sword_receipts import build_receipts, write_receipts
from touken.telemetry import TelemetryStore


def test_signin_and_direct_duty_start(tmp_path):
    store = TelemetryStore(tmp_path / "test.db")
    rows = [ev("/sign/info", 1, is_sign_today=0, last_time=RESET-3600),
            ev("/sign", 2, sign_lasttime=int(RESET+2)),
            ev("/sign/info", 3, is_sign_today=1, last_time=int(RESET+2)),
            ev("/duty/start", 4, finished_at="2026-12-20 04:00:04", item_use_status=0)]
    assert not build_receipts(rows[:1])
    assert write_receipts(store, build_receipts(rows))["written"] == 2
    assert read(store, "signin", "naihanka") == ["已领取", "内番中 · 12/20 04:00 结束"]
    assert read(store, "signin", offset=86400) == ["尚未确认"]


def test_short_history_checks_once(monkeypatch):
    rows = [ev("/login/start", 100)]
    monkeypatch.setattr(limits, "available_events", lambda _: rows)
    check = Mock(return_value=dict(forge=2, dismantle=0, synthesize=0))
    monkeypatch.setattr("touken.flows.daily_task_check.inspect_daily", check)
    agent = SimpleNamespace()
    def run(kind, **params):
        return limits.adjust(agent, kind, params, dict(day=RESET), now=RESET+400)
    assert run("forge", times=3)[0] == dict(times=1)
    assert run("dismantle")[0] == {}
    rows.append(ev("/composition/compose", 200, True, base_id=1, material_id="2"))
    assert run("synthesize")[0] is None
    rows.append(ev("/composition/compose", 201, sword=dict(serial_id=1)))
    assert run("synthesize")[1].startswith("✓")
    assert run("forge", times=3)[0] is None
    assert run("forge", times=4)[0] is None
    assert run("forge", forge_limited="true")[0] is None
    check.assert_called_once_with(agent)


def test_free_ticket_budget(monkeypatch):
    window = dict(event_key="a", start_at=RESET-1, end_at=RESET+90000)
    monkeypatch.setattr(delegation, "current_event", lambda: ("hyakki", "a"))
    monkeypatch.setattr(delegation, "_event_sources", lambda: ({}, []))
    monkeypatch.setattr(delegation.scheduled_gameplay, "event_window", lambda *args: window)
    budget = dict(day=RESET, target=6, event=["hyakki", "a"])
    ticket = dict(consumable_id=6005, num="2")
    cost = dict(rest=4, purchased=0)
    raid = dict(raid=dict(time=2), event_id=5, cost=cost, **window)
    rows = [ev("/sally", 100, event={"5": raid}, parallel_past=dict(tegata_item={"6005": ticket}))]
    monkeypatch.setattr(limits, "available_events", lambda _: rows)
    def run(kind, n):
        return limits.adjust(None, kind, dict(runs=n), budget, now=RESET+400)[0]
    assert run("yosari", 3) == dict(runs=2, auto_refill=False)
    assert run("hyakki", 6) == dict(runs=4, auto_refill=False)
    assert run("hyakki", 1)["runs"] == 1
    ticket["num"] = "0"
    cost["purchased"] = 1
    assert run("yosari", 3) is run("hyakki", 6) is None
    cost["purchased"] = 0
    raid["start_at"] -= 1
    assert run("hyakki", 6) is None


def test_matching_title_and_counter_or_empty_panel(monkeypatch):
    lines = [("进行3次「锻刀」", 335, 332, .99), ("1", 967, 351, .99), ("3", 968, 390, .99),
             ("进行1次「刀解」", 335, 453, .99), ("进行1次「合成」", 336, 575, .99)]
    monkeypatch.setattr("touken.cn_ocr.read_region", lambda *args: lines)
    frame = np.full((720, 1280, 3), 218, dtype=np.uint8)
    frame[154:173, 36:64] = 189
    frame[120:138, 137:155] = 255
    assert pending(frame) == dict(forge=1, dismantle=0, synthesize=0)
    lines.pop(2)
    frame[470:490, 950:985] = 0
    assert pending(frame) == dict(synthesize=0)
    frame[125, 143] = 0
    assert not pending(frame)

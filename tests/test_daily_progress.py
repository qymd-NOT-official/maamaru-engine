import json
import sqlite3
from datetime import datetime

from panel import daily_progress, delegation
from touken.sword_receipts import build_receipts, write_receipts
from touken.telemetry import TelemetryStore

RESET = datetime.fromisoformat("2026-12-18T04:00:00+08:00").timestamp()
YOSARI = [{"type": "yosari", "params": {"map_no": 4}}]
HYAKKI = [{"type": "hyakki", "params": {"runs": 2}}]


def ledger(tmp_path, rows):
    path = tmp_path / "test.db"
    with sqlite3.connect(path) as db:
        db.execute("CREATE TABLE events(ts REAL, event_type TEXT, payload TEXT)")
        db.executemany("INSERT INTO events VALUES(?,?,?)", [
            (RESET + seconds, kind, json.dumps(payload)) for seconds, kind, payload in rows])
    db.close()
    return path


def test_same_round_and_game_day(tmp_path):
    script = dict(mode="yosari", chapter=1, map_no=4, outcome="completed")
    synced = dict(node="1-4", completed=True, started=RESET - 50)
    rows = [(-1, "sortie.completed", script), (0, "training.yosari", synced),
            (0, "training.yosari", synced), (20, "sortie.completed", script),
            (21, "sortie.completed", dict(script, mode="normal")),
            (22, "training.yosari", dict(synced, started=RESET, completed=False)),
            (23, "training.yosari", dict(synced, started=RESET, node="1-3")),
            (24, "training.yosari", None),
            (60, "training.yosari", dict(synced, started=RESET + 25))]
    path = ledger(tmp_path, rows + [(i, "battle.completed", {}) for i in range(3)])
    def at(seconds):
        return daily_progress.preview(YOSARI, path=path, now=RESET + seconds)[0]
    assert at(-1)["confirmed"] == 1
    assert at(30) == dict(label="异去 1-4", confirmed=1, target=3, remainingMax=2,
                          basis="整圈结算", last="04:00")
    assert at(61)["confirmed"] == 2
    assert at(86400)["confirmed"] is None


def test_delayed_script_receipt_after_reset(tmp_path):
    path = ledger(tmp_path, [
        (-2, "training.yosari", dict(node="1-4", completed=True, started=RESET - 90)),
        (15, "sortie.completed", dict(mode="yosari", chapter=1, map_no=4, outcome="completed")),
        (150, "sortie.completed", dict(mode="yosari", chapter=1, map_no=4, outcome="completed")),
    ])
    assert daily_progress.preview(YOSARI, path=path, now=RESET + 20)[0]["confirmed"] is None
    assert daily_progress.preview(YOSARI, path=path, now=RESET + 160)[0]["confirmed"] == 1


def test_missing_is_unknown_and_no_write(tmp_path):
    path = tmp_path / "absent.db"
    row, = daily_progress.preview(YOSARI, path=path)
    assert row["confirmed"] is row["remainingMax"] is row["last"] is None
    assert not path.exists()


def event(ep, seconds, **payload):
    return dict(direction="S->C", endpoint=ep, status=200,
                payload=dict(status=0, now_time=RESET + seconds, **payload))


def test_activity_sync_and_period(tmp_path, monkeypatch):
    window = dict(start_at=RESET + 10, end_at=RESET + 86400)
    monkeypatch.setattr(delegation, "_event_sources", lambda: ({}, []))
    monkeypatch.setattr(delegation.scheduled_gameplay, "event_window", lambda *a: window)
    card = dict(event_id=5, raid={"time": 2}, **window)
    events = [event("/sally", 11, event={"5": card}), event("/sally/raid_sally", 12),
              event("/battle/battle", 13, result={"exp": 1}), event("/sally/eventreturn", 14)]
    def settled(seq):
        return [r for r in build_receipts(seq) if r["event_type"] == "hyakki.settled"]
    assert not settled(events[1:])
    assert not settled(events[:2] + events[3:])
    assert not settled(events[:3] + [event("/sally/sally", 14), events[-1]])
    assert not settled(events[:2] + [dict(events[2], status=500), events[-1]])
    receipts = settled(events + events[-1:])
    assert len(receipts) == 1
    path = tmp_path / "activity.db"
    store = TelemetryStore(path)
    assert write_receipts(store, receipts)["written"] == 1
    assert write_receipts(store, receipts)["written"] == 0
    def read():
        return daily_progress.preview(HYAKKI, path=path, now=RESET + 100)[0]
    assert read()["confirmed"] == 1
    window["start_at"] += 1
    assert read()["confirmed"] is None


def test_script_results_ignore_previous_period_and_kills(tmp_path, monkeypatch):
    monkeypatch.setattr(delegation, "_event_sources", lambda: ({}, []))
    monkeypatch.setattr(delegation.scheduled_gameplay, "event_window",
                        lambda *a: dict(start_at=RESET + 10, end_at=RESET + 86400))
    path = ledger(tmp_path, [(t, "hyakki.round_completed", dict(route="低", kills=18))
                             for t in (9, 11, 11, 15, 16, 17, 18, 19, 20)])
    row, = daily_progress.preview(HYAKKI, path=path, now=RESET + 17)
    assert (row["target"], row["confirmed"], row["remainingMax"]) == (6, 4, 2)
    assert daily_progress.preview(HYAKKI, path=path, now=RESET + 20)[0]["remainingMax"] == 0
    assert HYAKKI[0]["params"]["runs"] == 2

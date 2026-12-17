from copy import deepcopy

import pytest

from touken.sword_receipts import build_receipts, write_receipts
from touken.telemetry import TelemetryStore
from touken.training_history import recent


def event(ep, at, request=False, **payload):
    return dict(endpoint=ep, direction="C->S" if request else "S->C", status=200,
                payload=dict(status=0, now_time=at, **payload))


def sortie():
    start = "/sally/parallelpastsally"
    rows = [event(start, 1, True, party_no="4", episode_id="1", field_id="4"),
            event(start, 2)]
    for n in range(3):
        last = n == 2
        rows.append(event("/sally/parallelpastforward", n*10+3, is_finish=last, square_id=n+1))
        team = {str(i): dict(serial_id=str(i), sword_id=i, level=99 if i < 6 else 41,
                             hp_max=45, init_hp=45, hp=45, horse_serial_id=None,
                             equip_id1=30, equip_id2=30, equip_id3=0, init_soldier1=6, init_soldier2=6,
                             soldier1=6, soldier2=6, get_exp=9600 if last else 3240)
                for i in range(1, 7)}
        rows.append(event("/battle/battle", n*10+4, player=dict(party=team), finish=dict(is_finish=last),
                          result=dict(enemy=dict(life=0), player=dict(party=dict(party_no=4, slot=deepcopy(team))))))
    return rows


def receipts(rows):
    return [r for r in build_receipts(rows) if r["event_type"] == "training.yosari"]


def test_whole_round_once(tmp_path):
    store = TelemetryStore(tmp_path / "test.db")
    rows = sortie()
    assert recent(store.db_path) == []
    assert write_receipts(store, receipts(rows))["written"] == 1
    assert write_receipts(store, receipts(rows))["written"] == 0
    run, = recent(store.db_path)
    assert run["node"] == "1-4" and run["team"] == 4 and run["clean"] and run["completed"]
    assert run["members"][-1]["exp"] == 16080 and run["battles"] == 3


@pytest.mark.parametrize("error", ["start", "mixed", "team", "unfinished", "interrupted", "missing"])
def test_unconfirmed_never_counts_as_clean(error):
    rows = sortie()
    party = rows[-1]["payload"]["result"]["player"]["party"]
    if error == "start":
        rows[1]["payload"]["status"] = 1
    elif error == "mixed":
        party["slot"]["6"]["serial_id"] = "66"
    elif error == "team":
        party["party_no"] = 3
    elif error == "unfinished":
        rows.pop()
    elif error == "interrupted":
        rows.insert(-1, event("/sally/sally", 23, True))
    else:
        del party["slot"]["1"]["hp"]
    assert not receipts(rows)


def test_damage_on_early_battle_and_retreat():
    rows = sortie()
    member = rows[3]["payload"]["result"]["player"]["party"]["slot"]["6"]
    member.update(hp=44, soldier2=2)
    for events in [rows, rows[:4] + [event("/home", 8, True)]]:
        receipt, = receipts(events)
        run = receipt["payload"]
        assert not run["clean"] and run["completed"] == (events is rows)
        assert run["members"][-1]["damage"] == 1
        assert run["members"][-1]["troop_loss"] == 4

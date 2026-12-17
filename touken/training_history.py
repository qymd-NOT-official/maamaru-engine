"""Local evidence for training suggestions, separate from sortie counters."""
from contextlib import closing
import json
import math
import sqlite3

from .game_state import successful_body
from .runtime_paths import LOG_DIR
from .youzu_log import _event_epoch

_START = "/sally/parallelpastsally"
_FORWARD = "/sally/parallelpastforward"
_STARTUP = "/sally/parallelpaststartup"
_BATTLE = "/battle/battle"


def _positive(value):
    n = int(value)
    if n <= 0:
        raise ValueError
    return n


def _battle(run, body):
    party = body["player"]["party"]
    end = body["result"]["player"]["party"]
    if int(end["party_no"]) != run["team"] or len(party) != 6 or len(end["slot"]) != 6:
        raise ValueError
    members = run["members"]
    for pos in range(6):
        start, finish = party[str(pos + 1)], end["slot"][str(pos + 1)]
        serial = str(_positive(start["serial_id"]))
        sword = _positive(start["sword_id"])
        if serial != str(finish["serial_id"]) or sword != int(finish["sword_id"]):
            raise ValueError
        gear = [int(start[f"equip_id{i}"]) for i in range(1, 4)]
        horse = int(start["horse_serial_id"] or 0)
        if not run["battles"]:
            members.append(dict(serial=serial, sword_id=sword, level=_positive(start["level"]),
                                gear=gear, horse=horse, exp=0, damage=0, troop_loss=0))
        m = members[pos]
        if (serial, sword, gear, horse) != (m["serial"], m["sword_id"], m["gear"], m["horse"]):
            raise ValueError
        hp = _positive(start["init_hp"])
        if hp != _positive(start["hp_max"]):
            run["clean"] = False
        m["damage"] += max(0, hp - int(finish["hp"]))
        m["exp"] += int(finish["get_exp"])
        for i, equip in enumerate(gear, 1):
            if equip:
                initial = _positive(start[f"init_soldier{i}"])
                remaining = int(finish[f"soldier{i}"]) if int(finish[f"equip_id{i}"] or 0) == equip else 0
                m["troop_loss"] += max(0, initial - remaining)
        if m["damage"] or m["troop_loss"]:
            run["clean"] = False
    if len({m["serial"] for m in members}) != 6:
        raise ValueError
    run["battles"] += 1
    if int(body["result"]["enemy"]["life"]) != 0:
        run["clean"] = False


def observations(events):
    """Only associate confirmed departures, matching movement and battle results."""
    pending = run = None
    for event in events:
        ep = event.get("endpoint") or ""
        try:
            if event.get("direction") == "C->S":
                if ep == "/home" or (ep.startswith("/sally") and ep not in (_FORWARD, _STARTUP)):
                    if run and run["battles"] and not run["clean"]:
                        yield run["last_battle"], run
                    run = None
                    pending = event["payload"] if ep == _START else None
                continue
            body = successful_body(event)
            if ep == _START:
                req, pending, run = pending, None, None
                if req and body:
                    run = dict(node=f"{_positive(req['episode_id'])}-{_positive(req['field_id'])}",
                               team=_positive(req["party_no"]), started=_event_epoch(event),
                               members=[], battles=0, clean=True, completed=False, squares=[])
                continue
            if run is None or ep not in (_FORWARD, _STARTUP, _BATTLE):
                continue
            if not body:
                run = None
                continue
            if ep == _STARTUP:
                run["ticket"] = body.get("parallel_past_tegata_id")
            elif ep == _FORWARD:
                run["squares"].append(_positive(body["square_id"]))
                run["last"] = body["is_finish"]
            else:
                ts = _event_epoch(event)
                if not math.isfinite(ts) or not 0 <= ts - run["started"] <= 7200:
                    raise ValueError
                if type(run["last"]) is not bool or run.pop("last") is not body["finish"]["is_finish"]:
                    raise ValueError
                _battle(run, body)
                run["last_battle"] = ts
                if body["finish"]["is_finish"] is True:
                    run["completed"] = True
                    yield ts, run
                    run = None
        except (KeyError, ValueError, TypeError, AttributeError, OverflowError, IndexError):
            pending = run = None


def recent(path=None):
    path = path or LOG_DIR / "telemetry.db"
    try:
        with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True, timeout=0.05)) as db:
            rows = db.execute("SELECT payload FROM events WHERE event_type='training.yosari' "
                              "ORDER BY ts DESC, id DESC LIMIT 200")
            return [json.loads(row[0]) for row in rows]
    except (sqlite3.Error, ValueError, TypeError):
        return []

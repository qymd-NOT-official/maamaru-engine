from copy import deepcopy
from unittest.mock import Mock

import pytest
from PIL import Image

from touken import jp_dismantle as flow, jp_daily, jp_sally

CATALOG, INFO, _ = flow.sword_db.find_game_sword(3)


def board():
    member = dict(serial_id=11, sword_id=3, protect=0, status=0, role_id=0, evol_num=0,
                  level=1, ranbu_level=1, exp=0, ranbu_exp=0, hp=50, hp_max=50,
                  horse_serial_id=None, item_id=None, artifact_serial_id1=None,
                  artifact_serial_id2=None, **{f"equip_serial_id{i}": None for i in range(1, 5)})
    return {"party": {"1": {"status": 1, "slot": {"1": {"serial_id": 12}}}},
            "sword": {"11": member, "12": dict(member, serial_id=12, protect=1)}}


@pytest.mark.parametrize("change", [
    {"protect": 1}, {"role_id": 1}, {"status": 1}, {"evol_num": 1},
    {"level": 2}, {"ranbu_level": 2}, {"exp": 1}, {"ranbu_exp": 1},
    {"horse_serial_id": 8}, {"item_id": 4}, {"artifact_serial_id2": 5},
    {"equip_serial_id1": 3}, {"hp": 3}, {"sword_id": 4},
])
def test_protect_members(change):
    data = board()
    assert flow.candidates(data, {CATALOG})[INFO["name"]][0] == "11"
    data["sword"]["11"].update(change)
    assert not flow.candidates(data, {CATALOG})


def test_no_whitelist_no_locked_spare_duplicate_or_assigned():
    data = board()
    assert not flow.candidates(data, set())
    data["party"]["1"]["slot"]["1"]["serial_id"] = 11
    assert not flow.candidates(data, {CATALOG})
    data["party"]["1"]["slot"].clear()
    data["sword"]["13"] = dict(data["sword"]["11"], serial_id=13)
    assert not flow.candidates(data, {CATALOG})
    del data["sword"]["13"], data["sword"]["12"]
    assert not flow.candidates(data, {CATALOG})
    del data["sword"]["11"]["protect"]
    with pytest.raises(flow.SallyStop):
        flow.candidates(data, {CATALOG})


def test_verify_exactly_one_and_unchanged_team():
    data = board()
    fresh = deepcopy(data)
    with pytest.raises(flow.SallyStop):
        flow.verify(data, fresh, "11")
    del fresh["sword"]["11"]
    flow.verify(data, fresh, "11")
    fresh["party"]["1"]["slot"].clear()
    with pytest.raises(flow.SallyStop):
        flow.verify(data, fresh, "11")


def test_mismatch_second_frame_never_clicks(monkeypatch, tmp_path):
    monkeypatch.setattr(flow, "STATE", tmp_path / "day.json")
    monkeypatch.setattr(flow.time, "sleep", lambda _: None)
    monkeypatch.setattr(flow, "label", Mock(side_effect=[True]*6 + [False]))
    nav = Mock()
    nav.device.screenshot.return_value = Image.new("RGB", (1508, 1003))
    with pytest.raises(flow.SallyStop):
        flow.confirm_one(nav, "小夜左文字")
    nav.device.click.assert_not_called()
    assert not flow.STATE.exists()


def test_daily_default_preview_and_skip(monkeypatch, tmp_path):
    monkeypatch.setattr(flow, "STATE", tmp_path / "day.json")
    monkeypatch.setattr(jp_daily, "_record", Mock())
    monkeypatch.setattr(jp_daily, "_home", Mock())
    dispatch = Mock(return_value=[])
    list(jp_daily.run(None, {"steps": ["刀解"]}, dispatch))
    dispatch.assert_called_once_with("jp-dismantle", None, {"action": "preview"})
    assert "刀解" not in jp_daily.DEFAULT_STEPS
    flow.remember("pending", "小夜左文字")
    with pytest.raises(flow.FlowAborted):
        list(flow.run_script(None, {"action": "one"}))
    flow.STATE.write_text('{"date":"2020-01-01","status":"pending"}', encoding="utf8")
    assert not flow.done_today()
    flow.remember("done", "小夜左文字")
    assert "跳过" in list(flow.run_script(None, {"action": "one"}))[0]


def test_preview_does_not_click_and_execution_verifies(monkeypatch, tmp_path):
    monkeypatch.setattr(flow, "STATE", tmp_path / "day.json")
    monkeypatch.setattr(flow.time, "sleep", lambda _: None)
    monkeypatch.setattr(flow, "whitelist", lambda _: {CATALOG})
    for key in ("enter", "leave", "open_confirmation", "wait_label"):
        monkeypatch.setattr(flow, key, Mock())
    monkeypatch.setattr(flow, "label", lambda *_: True)
    nav = Mock()
    nav.device.screenshot.return_value = Image.new("RGB", (1508, 1003))
    monkeypatch.setattr(flow, "visible", lambda *_: (INFO["name"], 330))
    fresh = board()
    del fresh["sword"]["11"]
    monkeypatch.setattr(flow.jp_formation_preset, "_refresh", Mock(side_effect=[board(), board(), fresh]))
    assert "未勾选" in flow.execute(nav, None, None, True)
    nav.device.click.assert_not_called()
    assert "已刀解" in flow.execute(nav, None, None, False)
    assert nav.device.click.call_count == 2
    assert flow.done_today()


def test_unknown_frame_while_opening_directory(monkeypatch):
    nav = jp_sally.JpNavigator(Mock(), poll=0)
    nav.device.screenshot.return_value = Image.new("RGB", (64, 64))
    monkeypatch.setattr(nav, "classify", Mock(side_effect=["unknown", "directory"]))
    monkeypatch.setattr(nav, "_reload_updated_data", lambda _: False)
    assert nav._wait({"directory"}, 2, {"unknown"}, "目录") == "directory"

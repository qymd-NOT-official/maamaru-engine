"""锻刀数量、加速符开关与刀位处理。"""
from unittest.mock import Mock

import pytest

from panel import server, workflow
from panel.task_parameters import forge_params
from test_smith_ocr import _ForgeHost, _LimitedForgeMaa, _TenrenHost, _TenrenMaa
from touken.flows.smith import SmithMixin


@pytest.fixture(autouse=True)
def no_sleep(monkeypatch):
    monkeypatch.setattr("touken.flows.smith.time.sleep", lambda *_: None)


@pytest.mark.parametrize("ten,fast,amount", [
    (False, False, 4), (False, True, 4), (True, False, 2), (True, True, 20),
])
def test_route_separates_counts_and_switches(ten, fast, amount):
    agent = Mock()
    agent.forge_stream.return_value = agent.limited_forge_stream.return_value = []
    params = dict(forge_limited=str(ten).lower(), times=4, ten_batches=2,
                  single_speedup=fast if not ten else not fast,
                  ten_speedup=fast if ten else not fast, capacity_action="sugar")
    list(workflow.NODE_REGISTRY["forge"]["run"](agent, params, ""))
    if fast:
        agent.forge_stream.assert_not_called()
        args = agent.limited_forge_stream.call_args.kwargs
        assert args["total"] == amount
        assert args["batch_size"] == (10 if ten else 1)
    else:
        agent.limited_forge_stream.assert_not_called()
        args = agent.forge_stream.call_args.kwargs
        assert args["times"] == amount and args["ten"] is ten
    assert args["capacity_action"] == "sugar"


@pytest.mark.parametrize("times,groups", [(3, 1), (11, 2), ("50", 5), (200, 20)])
def test_old_ten_saved_settings_and_workflow_are_read_only(monkeypatch, times, groups):
    import asyncio
    old = dict(forge_limited="true", times=times)
    preset = {"nodes": [{"type": "forge", "params": old}]}
    monkeypatch.setattr(server, "_load_panel_settings", lambda _: {"params": {"forge": old}})
    projected = asyncio.run(server.api_get_saved_settings())["params"]["forge"]
    assert workflow.present_preset(preset)["nodes"][0]["params"] == projected
    assert projected["ten_batches"] == groups and projected["ten_speedup"] is True
    assert projected["times"] == 3 and forge_params(projected) == projected
    assert old == dict(forge_limited="true", times=times)


def test_full_stops_by_default_and_unconfirmed_collection_cannot_clear():
    for result in (False, None):
        host = _ForgeHost()
        host._collect_slot = lambda _: (result, None)
        host.dismantle_stream = Mock()
        messages = list(host.forge_stream(times=1, capacity_action="stop" if result is False else "dismantle"))
        host.dismantle_stream.assert_not_called()
        assert not host.ignited and any("✗" in m for m in messages)


@pytest.mark.parametrize("preview", [[], ["30", "20"], ["30?", "29"]])
def test_unknown_or_wrong_preview_never_fires(preview):
    host = SmithMixin()
    host.device = _LimitedForgeMaa(False)
    original = host.device.ocr_all
    host.device.ocr_all = lambda roi: ([(x, None) for x in preview]
                                      if roi.to_list()[0] == 1150 else original(roi))
    assert not host._start_forge(205)
    assert (1146, 608) not in host.device.clicked


def test_timed_ten_turns_off_previous_speedup_and_charges_no_speedup(monkeypatch):
    device = _TenrenMaa()
    device.speedup = True
    host = _TenrenHost(device)
    original = device.click
    def click(pt):
        if (pt.x, pt.y) == host._TENREN_FIRE:
            assert not device.speedup
            device.fired += 1
            device.screen = "status"
        else:
            original(pt)
    device.click = click
    monkeypatch.setattr("touken.game_state.confirm_operation", lambda *a, **k: True)
    list(host.forge_stream(times=1, ten=True))
    assert device.fired == 1
    assert ("委托符", -9) in host.changes and ("木炭", -7000) in host.changes
    assert not any(name == "加速符" for name, _ in host.changes)


def test_fast_single_counts_one_and_stops_on_hit(monkeypatch):
    device = _TenrenMaa()
    host = _TenrenHost(device)
    original_click, original_read, original_ocr = device.click, device.ocr_all, device.ocr
    def click(pt):
        if (pt.x, pt.y) == (1190, 395):
            device.speedup = not device.speedup
        elif pt.x == 850:
            device.screen = "recipe"
        elif (pt.x, pt.y) == (1146, 608):
            assert device.speedup
            device.fired += 1
            device.cap += 1
            device.screen = "status"
        else:
            original_click(pt)
    def read(roi):
        if roi.to_list()[0] == 1150 and device.speedup:
            return [("420", None), ("419", None)]
        return original_read(roi)
    def confirm(device, boundary, operation):
        assert boundary["forge_count"] == 1
        boundary["result_body"] = {"sword": [{"sword_id": 3}]}
        return True
    device.click, device.ocr_all = click, read
    device.ocr = lambda name, *a, **k: None if name == "节省" else original_ocr(name, *a, **k)
    monkeypatch.setattr("touken.game_state.confirm_operation", confirm)
    monkeypatch.setattr("touken.notify.notify", Mock())
    list(host.limited_forge_stream(total=3, batch_size=1, watch_names=["三日月宗近"]))
    assert device.fired == 1
    assert ("委托符", -1) in host.changes and ("加速符", -1) in host.changes
    assert ("木炭", -700) in host.changes


def test_editing_old_daily_single_as_ten_does_not_enable_speedup():
    node = {"type": "forge", "params": {"times": 50}}
    preset = workflow.present_preset({"nodes": [node], "daily_ui": {"rows": [
        {"nodes": [{"type": "forge", "params": {"times": 50}}]}]}})
    params = preset["daily_ui"]["rows"][0]["nodes"][0]["params"]
    assert preset["nodes"][0]["params"] == params
    params["forge_limited"] = "true"
    agent = Mock()
    agent.forge_stream.return_value = []
    list(workflow.NODE_REGISTRY["forge"]["run"](agent, params, ""))
    agent.limited_forge_stream.assert_not_called()
    assert agent.forge_stream.call_args.kwargs["times"] == 1
    assert node["params"] == {"times": 50}


@pytest.mark.parametrize("size", [1, 10])
@pytest.mark.parametrize("fast", [True, False])
def test_event_missing_never_spends_or_clears(size, fast):
    device = _TenrenMaa(cap=200)
    host = _TenrenHost(device)
    host._enter_fast_forge = Mock(return_value=True)
    host._collect_slot = Mock()
    if fast:
        stream = host.limited_forge_stream(total=size, batch_size=size, event_recipe=True,
                                           capacity_action="dismantle")
    else:
        stream = host.forge_stream(times=1, ten=size == 10, event_recipe=True,
                                   capacity_action="dismantle")
    assert any("未确认限锻配方" in line for line in list(stream))
    assert not device.fired and not host.dismantled
    host._collect_slot.assert_not_called()


@pytest.mark.parametrize("checked", [True, False])
def test_event_checkbox_and_recipe_readback(checked):
    import cv2
    import numpy as np
    from touken.device_adapter import Point
    host = SmithMixin()
    host.device = Mock()
    image = np.full((720, 1280, 3), 255, np.uint8)
    cv2.rectangle(image, (287, 187), (313, 213), (0, 0, 0), 1)
    def mark(pt):
        assert pt == Point(300, 200)
        cv2.line(image, (294, 201), (300, 207), (0, 0, 220), 3)
        cv2.line(image, (300, 207), (308, 193), (0, 0, 220), 3)
    if checked:
        mark(Point(300, 200))
    host.device.screenshot.return_value = image
    host.device.click.side_effect = mark
    host.device.ocr_all.side_effect = lambda roi: (
        [("使用限锻配方", Point(398, 200))] if roi.to_list()[0] == 55 else [("850", None)])
    host._ensure_speedup = Mock(return_value=True)
    host._apply_recipe = Mock()
    recipe = [700]*4
    assert host._prepare_forge(recipe, True, False, 1)
    assert recipe == [850]*4
    assert host.device.click.call_count == int(not checked)
    host._apply_recipe.assert_not_called()


def test_event_setting_discards_hidden_recipe_and_refuses_failed_toggle():
    agent = Mock()
    agent.forge_stream.return_value = []
    list(server._build_forge(agent, "", {"event_recipe": True, "recipe_charcoal": 100}))
    assert agent.forge_stream.call_args.kwargs["recipe"] is None
    assert agent.forge_stream.call_args.kwargs["event_recipe"] is True
    host = SmithMixin()
    host.device = Mock()
    host._event_recipe_control = Mock(return_value=((200, 300), False))
    assert not host._prepare_forge([700]*4, True, False, 1)
    host.device.click.assert_called_once()

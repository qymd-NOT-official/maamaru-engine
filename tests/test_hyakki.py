from unittest.mock import Mock

import pytest

from touken.flow_control import FlowAborted
from touken.flows import hyakki, kyouka


@pytest.fixture
def agent(monkeypatch):
    monkeypatch.setattr(kyouka.time, "sleep", lambda _: None)
    instance = hyakki.HyakkiMixin()
    instance.config = {"kyouka": {"confirm_ui": {"ocr": True},
                                  "confirm_button": {"template": "confirm.png"}}}
    instance.device = Mock()
    instance._click_point = Mock()
    instance._hyakki_route_page = Mock(return_value=True)
    instance._hyakki_enemy_page = Mock(return_value=False)
    instance._hyakki_wait_page = Mock(return_value=True)
    instance._wait_for_team_select = Mock(return_value=True)
    instance._expedition_takeover_requested = Mock(return_value=False)
    instance.set_progress = Mock()
    instance._record_ticket_refill = Mock()
    return instance


@pytest.mark.parametrize("confirm", [False, True])
def test_purchased_reserve_is_available_even_without_free_tokens(agent, monkeypatch, confirm):
    agent._kyouka_count_lit_tokens = Mock(return_value=0)
    read = Mock(return_value=2)
    monkeypatch.setattr(hyakki, "_ocr_int", read)

    assert agent._hyakki_tokens({}, confirm=confirm) == 2
    read.assert_called_once_with(
        agent.device, hyakki._CONFIRM_RESERVE_ROI if confirm else hyakki._RESERVE_ROI)


def test_existing_reserve_does_not_trigger_purchase_and_rotation_uses_safe_departure(agent):
    agent._hyakki_tokens = Mock(return_value=1)
    agent._kyouka_refill_stream = Mock()

    def blocked_departure(*args, **kwargs):
        yield "出阵前验伤"
        return False, False

    agent._safe_depart_stream = Mock(side_effect=blocked_departure)
    with pytest.raises(FlowAborted, match="安全检查"):
        list(agent.hyakki_stream(auto_refill=True, rotate_captain=True,
                                 rotate_captain_margin=5, stop_on_fatigue=False))
    agent._kyouka_refill_stream.assert_not_called()
    assert agent._safe_depart_stream.call_args.args[1] == 1
    assert agent._safe_depart_stream.call_args.kwargs["rotate_captain"] is True
    assert agent._safe_depart_stream.call_args.kwargs["rotate_captain_margin"] == 5


def test_empty_wallet_stops_when_refill_is_disabled(agent):
    agent._hyakki_tokens = Mock(return_value=0)
    agent._kyouka_refill_stream = Mock()

    assert "令牌用完" in list(agent.hyakki_stream(auto_refill=False))[-1]
    agent._kyouka_refill_stream.assert_not_called()
    agent._click_point.assert_not_called()


def test_daily_report_marks_no_tickets_as_skipped(agent):
    from panel import server

    agent._hyakki_tokens = Mock(return_value=0)
    stream = server._workflow._run_node(
        server._workflow.NODE_REGISTRY["hyakki"], agent, {"runs": 1}, "unused")
    with pytest.raises(StopIteration) as finished:
        while True:
            next(stream)
    assert finished.value.value == (True, "⏭ 通行令牌用完了，实际出阵 0 局")


def test_daily_notification_mentions_skipped_hyakki(monkeypatch):
    from touken import notify

    send = Mock(return_value=True)
    monkeypatch.setattr(notify, "notify", send)
    assert notify.notify_daily_report({
        "all_green": True,
        "steps": [{"name": "签到", "status": "✓"},
                  {"name": "百鬼夜行", "status": "⏭ 通行令牌用完了，实际出阵 0 局"}],
    })
    text = send.call_args.args[0]
    assert "百鬼夜行: ⏭" in text
    assert "全部步骤 ✓" not in text


def test_auto_refill_buys_as_needed_until_requested_rounds_finish(agent):
    def successful_step(result):
        yield from ()
        return result

    agent._hyakki_tokens = Mock(side_effect=[0, 1, 1] * 4)
    agent._kyouka_refill_stream = Mock(side_effect=lambda *args, **kwargs: successful_step(True))
    agent._safe_depart_stream = Mock(side_effect=lambda *args, **kwargs: successful_step((True, False)))
    agent._match_departure_prompt = Mock(return_value=True)
    agent._confirm_departure = Mock(return_value=True)
    agent._kyouka_wait_battle_result = Mock(side_effect=lambda cfg: successful_step(True))
    agent._kyouka_read_result = Mock(return_value=(None, None))
    agent._kyouka_tap_until = Mock(return_value=True)
    agent.record_event = Mock()

    messages = list(agent.hyakki_stream(max_rounds=4, auto_refill=True, stop_on_fatigue=False))

    assert "全部 4 局跑完" in messages[-1]
    assert agent._kyouka_refill_stream.call_count == 4
    assert agent._record_ticket_refill.call_count == 4
    assert agent.record_event.call_count == 4


@pytest.mark.parametrize("quantity,price,paid", [(1, 300, True), (2, 600, False), (1, 500, False)])
def test_refill_only_confirms_one_ticket_at_the_verified_price(
    agent, monkeypatch, quantity, price, paid
):
    monkeypatch.setattr(hyakki, "_ocr_int", Mock(side_effect=[quantity, 1000, 1000 - price]))
    options = {
        "refill_button": (377, 132),
        "refill_dialog": {
            "anchor": {"expected": "补充通行令牌", "roi": (445, 163, 840, 202)},
            "confirm_target": (638, 614),
            "done": {"expected": "出阵的防卫线", "roi": hyakki._CHOICE_HEADER},
        },
    }
    read_tokens = Mock(return_value=1)
    list(agent._kyouka_refill_stream(
        options, verify_purchase=agent._hyakki_verify_purchase, read_tokens=read_tokens))

    assert [item.args[0] for item in agent._click_point.call_args_list] == (
        [(377, 132), (638, 614)] if paid else [(377, 132)])
    assert read_tokens.called is paid


def test_ordinary_and_eye_routes_do_not_fall_back_to_each_other(agent):
    with pytest.raises(FlowAborted, match="已完成"):
        list(agent.hyakki_stream(route="巨大之眼"))
    agent._hyakki_route_page.return_value = False
    agent._hyakki_eye_page = Mock(return_value=True)
    with pytest.raises(FlowAborted, match="单独选择"):
        list(agent.hyakki_stream())
    agent._click_point.assert_not_called()


def test_final_once_no_purchase_direct_departure(agent, monkeypatch):
    def depart(*args, **kwargs):
        yield from ()
        return True, False

    agent._hyakki_route_page.side_effect = [False, False, True]
    agent._hyakki_eye_page = Mock(return_value=True)
    agent._hyakki_eye_ready = Mock(return_value=1)
    agent._hyakki_tokens = Mock(return_value=5)
    agent._safe_depart_stream = Mock(side_effect=depart)
    agent._hyakki_dialogue = Mock(side_effect=[(688, 625), None])
    agent._confirm_departure = Mock(side_effect=lambda cfg, verify_direct: verify_direct())
    agent._kyouka_refill_stream = Mock()
    agent.record_event = Mock()
    monkeypatch.setattr(hyakki, "_ocr_int", Mock(side_effect=[138, 139]))
    messages = list(agent.hyakki_stream(route="巨大之眼", max_rounds=8, auto_refill=True,
                                        rotate_captain=True, stop_on_fatigue=False))
    assert "最终决战完成" in messages[-1]
    assert agent._safe_depart_stream.call_count == 1
    assert agent._safe_depart_stream.call_args.kwargs["rotate_captain"] is False
    agent._confirm_departure.assert_called_once()
    agent._kyouka_refill_stream.assert_not_called()
    agent.record_event.assert_called_once_with("hyakki.round_completed", route="巨大之眼",
                                                enemy="最终决战", sequence=1, kills=1)


def test_eye_never_buys_even_with_saved_refill(agent):
    agent._hyakki_route_page.return_value = False
    agent._hyakki_eye_page = Mock(return_value=True)
    agent._hyakki_eye_ready = Mock(return_value=8)
    agent._hyakki_tokens = Mock(return_value=0)
    agent._kyouka_refill_stream = Mock()
    assert "令牌用完" in list(agent.hyakki_stream(route="巨大之眼", auto_refill=True))[-1]
    agent._kyouka_refill_stream.assert_not_called()
    agent._click_point.assert_not_called()


def test_final_requires_direct_battle_and_verified_kill(agent, monkeypatch):
    agent.record_event = Mock()
    agent._confirm_departure = Mock(return_value=False)
    with pytest.raises(FlowAborted, match="未确认进入"):
        list(agent._hyakki_finish_final({}, 138))
    agent._confirm_departure.return_value = True
    agent._hyakki_dialogue = Mock(return_value=None)
    agent._save_kyouka_failure_frame = Mock()
    monkeypatch.setattr(hyakki, "_ocr_int", Mock(return_value=140))
    with pytest.raises(FlowAborted, match="结果"):
        list(agent._hyakki_finish_final({}, 138))
    agent.record_event.assert_not_called()


def test_eye_before_final_uses_normal_confirmation_and_one_ticket(agent, monkeypatch):
    def result(value):
        yield from ()
        return value

    agent._hyakki_route_page.return_value = False
    agent._hyakki_eye_page = Mock(return_value=True)
    agent._hyakki_eye_ready = Mock(return_value=8)
    agent._hyakki_tokens = Mock(side_effect=[6, 6])
    agent._safe_depart_stream = Mock(side_effect=lambda *a, **kw: result((True, False)))
    agent._match_departure_prompt = Mock(return_value=True)
    agent._hyakki_wait_page.side_effect = lambda check: check()
    agent._confirm_departure = Mock(return_value=True)
    agent._kyouka_wait_battle_result = Mock(side_effect=lambda cfg: result(True))
    agent._kyouka_read_result = Mock(return_value=(None, "特"))
    agent._kyouka_tap_until = Mock(return_value=True)
    agent.record_event = Mock()
    monkeypatch.setattr(hyakki, "_ocr_int", Mock(side_effect=[138, 138]))
    list(agent.hyakki_stream(route="巨大之眼", max_rounds=3, stop_on_fatigue=False))
    agent._click_point.assert_called_once_with((1080, 530))
    agent._match_departure_prompt.assert_called_once()
    assert agent._hyakki_tokens.call_args.kwargs["confirm"] is True
    agent._confirm_departure.assert_called_once()
    agent.record_event.assert_called_once_with("hyakki.round_completed", route="巨大之眼",
                                               enemy="迎击", sequence=1, kills=0, evaluation="特")


def test_delegated_hyakki_uses_inventory_without_buying_or_restoring(agent, monkeypatch):
    from panel import delegation, server

    monkeypatch.setattr(delegation, "current_event", lambda: ("hyakki", "week1"))
    monkeypatch.setattr(server, "_load_panel_settings", lambda: {"params": {
        "hyakki": {"stop_on_fatigue": False, "auto_refill": True}}})
    plan, _ = delegation.build({"goals": ["event"]})
    agent._hyakki_tokens = Mock(return_value=1)

    def blocked_departure(*args, **kwargs):
        yield "出阵前验伤"
        return False, False

    agent._safe_depart_stream = Mock(side_effect=blocked_departure)
    with pytest.raises(FlowAborted, match="安全检查"):
        list(server._build_hyakki(agent, "unused", plan["nodes"][-1]["params"]))
    settings = agent._safe_depart_stream.call_args.kwargs
    assert settings["auto_equip"] is True and settings["inventory_only"] is True
    assert not settings.get("auto_refill")

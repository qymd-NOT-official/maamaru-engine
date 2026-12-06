from unittest.mock import Mock

import pytest

from touken.flows.raid import RaidMixin
from touken.flows.raid_loop import RaidLoopMixin


@pytest.mark.parametrize("completed", [0, 2, 8])
def test_takeover_counts_only_confirmed_rounds(completed, monkeypatch):
    from touken.flows import raid
    monkeypatch.setattr(raid.time, "sleep", lambda _: None)
    agent = RaidMixin()
    agent.config = {"raid": {"ui_title": {"template": "title"},
        "difficulty_target": [1, 1]}, "team_select": {"teams": {"3": {}}}}
    agent.device = Mock()
    agent.device.template_match.return_value = (1, 1)
    agent.current_location = "出阵"
    agent.navigate_to_stream = lambda _: iter(())
    agent.set_progress = Mock()
    rounds = []
    agent._expedition_takeover_requested = lambda: len(rounds) >= completed
    agent._read_shells_total = lambda _: None
    agent._click_point = Mock()
    agent._find_deploy_button = lambda _: (1, 1)
    agent._wait_for_team_select = lambda *args, **kwargs: True
    def depart(*args, **kwargs):
        yield "safe departure"
        return True, None
    agent._safe_depart_stream = depart
    agent._confirm_departure = lambda _: True
    def battle():
        rounds.append(True)
        agent._battle_loop_result = (True, 10)
        yield "round complete"
    agent.battle_loop_stream = battle
    messages = list(agent.raid_stream(max_rounds=8, use_triple=False))
    assert len(rounds) == completed
    assert agent._raid_takeover_remaining == (8 - completed if completed < 8 else None)
    assert any("请求接管" in message for message in messages) == (completed < 8)


def test_shared_raid_loop_runs_with_only_separate_view_and_safety_hooks():
    def result(value):
        yield from ()
        return value

    run = RaidLoopMixin()
    run.config = {"raid": {"team_no": 2}}
    run._raid_team_error = Mock(return_value=None)
    run._raid_enter_stream = lambda _: result("winter")
    run.set_progress = Mock()
    run._raid_march_config = lambda *_: None
    run._expedition_takeover_requested = lambda: False
    run._read_shells_total = Mock(side_effect=[100, 120, 120, 150])
    run._raid_open_team_stream = lambda *_: result(True)
    departure_cfg = {"confirm_ui": {"template": "winter-confirm"}}
    run._raid_departure_config_stream = lambda *_: result(departure_cfg)
    run._confirm_departure = Mock(return_value=True)
    run._raid_watch_round_stream = lambda _: result((True, 4))
    run.record_event = Mock()
    refill_permissions = []

    def safe_depart(cfg, team_no, _tag, *, auto_refill, refill_state, **_kwargs):
        assert cfg is departure_cfg
        assert team_no == 2
        refill_permissions.append(auto_refill)
        refill_state["used"] = auto_refill
        yield from ()
        return True, False

    run._safe_depart_stream = safe_depart
    messages = list(run.raid_stream(max_rounds=2, use_triple=False,
                                    auto_buy_ticket=True, max_buys=1))

    run.set_progress.assert_called_once_with("raid:winter")
    assert refill_permissions == [True, False]
    assert run._confirm_departure.call_count == 2
    assert [call.kwargs["shells"] for call in run.record_event.call_args_list] == [20, 30]
    assert messages[-1] == "[RAID] 全部圈数跑完，收工"

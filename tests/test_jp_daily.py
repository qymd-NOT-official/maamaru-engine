from unittest.mock import Mock

import pytest

from touken import jp_daily
from touken.flow_control import FlowAborted


def test_daily_uses_fixed_order_and_checks_home_before_next_step(monkeypatch):
    calls = []
    monkeypatch.setattr(jp_daily, '_home', lambda startup=False: calls.append(('home', startup)))
    monkeypatch.setattr(jp_daily, '_record', lambda *args, **kwargs: None)

    def dispatch(script, path, settings):
        calls.append((script, settings))
        yield 'checked'

    list(jp_daily.run('config', {'steps': ['任务奖励', '演练'], 'practice_preview': True}, dispatch))

    assert calls == [('home', True),
                     ('jp-practice', {'team_no': 2, 'max_wins': 3, 'dry_run': True}),
                     ('home', False), ('jp-task-rewards', {}), ('home', False)]


def test_daily_preserves_failure_even_when_the_next_step_completes(monkeypatch):
    monkeypatch.setattr(jp_daily, '_home', lambda startup=False: None)
    recorded = []
    monkeypatch.setattr(jp_daily, '_record', lambda event_type, **payload: recorded.append(payload))

    def dispatch(script, path, settings):
        if script == 'jp-duty':
            raise FlowAborted('没有选人')
        yield 'checked'

    with pytest.raises(FlowAborted, match='有未完成项目：内番'):
        list(jp_daily.run(None, {'steps': ['内番', '任务奖励']}, dispatch))

    assert [row['status'] for row in recorded] == ['failed', 'completed']


def test_daily_stops_when_the_game_page_cannot_be_recovered(monkeypatch):
    def home(startup=False):
        if not startup:
            raise jp_daily.jp_sally.SallyStop('未确认回到本丸')

    monkeypatch.setattr(jp_daily, '_home', home)
    monkeypatch.setattr(jp_daily, '_record', lambda *args, **kwargs: None)
    calls = []

    def dispatch(script, path, settings):
        calls.append(script)
        yield 'checked'

    with pytest.raises(FlowAborted, match='后续项目已停止'):
        list(jp_daily.run(None, {'steps': ['内番', '任务奖励']}, dispatch))
    assert calls == ['jp-duty']


def test_boot_can_skip_the_duty_report_and_its_confirmation(monkeypatch):
    from touken import jp_duty
    from touken.device_adapter import Point

    device = Mock()
    device.ocr.return_value = Point(900, 640)
    nav = jp_daily._DailyNavigator(device)
    frame = Mock()
    monkeypatch.setattr(jp_duty, '_text', Mock(side_effect=[
        '手合せ', '手合世', '現在再生中の演出をスキップしますか？',
        '手合せ', 'この内容でよろしいですか？', '回想',
    ]))
    monkeypatch.setattr(jp_duty.jp_ocr, 'read_tokens',
                        lambda _: [('スキッフ', .98, 143, 83)])

    assert nav._handle_boot_interruption(frame, 'story')
    assert nav._handle_boot_interruption(frame, 'dialog')
    assert not nav._handle_boot_interruption(frame, 'dialog')
    assert not nav._handle_boot_interruption(frame, 'story')
    assert [call.args[0] for call in device.click.call_args_list] == [
        Point(988, 628), Point(900, 640)]


def test_sortie_is_opt_in_and_keeps_daily_settings_separate(monkeypatch):
    assert '出阵' not in jp_daily.DEFAULT_STEPS
    calls = []
    monkeypatch.setattr(jp_daily, '_home', lambda **kw: None)
    monkeypatch.setattr(jp_daily, '_record', lambda *args, **kw: None)

    def dispatch(script, path, settings):
        calls.append((script, settings))
        yield 'ok'

    list(jp_daily.run(None, {'steps': ['手入', '出阵'], 'sortie_team_no': '3',
                            'sortie_rounds': 2, 'repair_on_injury': 'continue'}, dispatch))
    assert [name for name, settings in calls] == ['jp-sortie', 'jp-repair']
    assert calls[0][1] == {'chapter': 1, 'map_no': 1, 'team_no': '3', 'rounds': 2,
                           'repair_threshold': 'light', 'fatigue_threshold': 30,
                           'stop_on_fatigue': True, 'repair_on_injury': 'stop', 'auto_march': True}


def test_scheduled_collect_keeps_popup_for_redispatch(monkeypatch):
    calls = []
    monkeypatch.setattr(jp_daily, '_home', lambda **kw: calls.append(kw))
    monkeypatch.setattr(jp_daily, '_record', lambda *a, **kw: None)
    monkeypatch.setattr(jp_daily, '_wait_for_browser', lambda: None)

    def dispatch(script, path, settings):
        calls.append((script, settings['redispatch']))
        yield 'checked'

    list(jp_daily.run(None, {'steps': ['收远征'], '_scheduled_start': True,
                             'expedition_redispatch': True}, dispatch))
    assert calls == [{'startup': True, 'scheduled': True, 'collecting': True},
                     ('jp-expedition-collect', True), {}]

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

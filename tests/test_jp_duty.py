from PIL import Image
import pytest

from touken import jp_duty
from touken.jp_sally import SallyStop


class Device:
    def __init__(self, scenes):
        self.scenes = iter(scenes)
        self.clicks = []

    def screenshot(self, force=False):
        image = Image.new('RGB', (1508, 1003))
        image.info['scene'] = next(self.scenes)
        return image

    def click(self, point):
        self.clicks.append(point)


def host_for(scenes):
    host = jp_duty.JpDuty(Device(scenes), poll=0)
    host.classify = lambda image: image.info['scene']
    return host


def test_duty_will_not_start_with_fertilizer(monkeypatch):
    host = host_for(['duty_start', 'duty_start'])
    monkeypatch.setattr(jp_duty, '_has_no_fertilizer', lambda _: False)
    clicks = []
    host._click_hit = lambda template, label, image=None: clicks.append(template)

    with pytest.raises(SallyStop, match='肥料'):
        list(host.run())
    assert clicks == ['dialog/decline']


def test_duty_returns_to_schedule_after_start_story(monkeypatch):
    host = host_for(['story', 'home', 'duty_table'])
    host._tap_story = lambda _: None
    reopen = []
    host._navigate = lambda *args: reopen.append(args)
    monkeypatch.setattr(host, '_seconds_left', lambda _: 3600)

    assert list(host._settle(after_start=True)) == []
    assert len(reopen) == 1


def test_collect_only_closes_report_without_starting_another_shift(monkeypatch):
    host = host_for(['duty_report', 'duty_report', 'duty_table'])
    monkeypatch.setattr(host, '_seconds_left', lambda _: 0)
    events = []
    monkeypatch.setattr(host, 'record_event', events.append)

    lines = list(host.run(restart=False))

    assert '已收上轮' in ' '.join(lines)
    assert events == ['naihanka.completed']
    assert host.device.clicks == [jp_duty.Point(754, 470)]


@pytest.mark.parametrize(('text', 'expected'), [('完了まで23:58:54', 86334), ('00:00:00', 0), ('未確認', None)])
def test_duty_timer_distinguishes_idle_from_unreadable(monkeypatch, text, expected):
    monkeypatch.setattr(jp_duty, '_text', lambda *args: text)
    assert jp_duty.JpDuty._seconds_left(None) == expected

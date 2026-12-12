from PIL import Image
import pytest

from touken import jp_practice
from touken.jp_sally import SallyStop


def test_offer_checks_color_so_gray_button_cannot_be_clicked(monkeypatch):
    image = Image.new('RGB', (1508, 1003), (43, 43, 43))
    monkeypatch.setattr(jp_practice.jp_vision, 'find',
                        lambda *args, **kwargs: type('Hit', (), {'nx': 1387 / 1508, 'ny': 277 / 1003})())

    assert jp_practice.JpPractice._offer(image, 0) == jp_practice.Point(1387, 277)
    image.putpixel((1367, 247), (114, 114, 114))
    assert jp_practice.JpPractice._offer(image, 0) is None


@pytest.mark.parametrize(('stamp', 'expected'), [('勝利 A', 'win'), ('敗北 C', 'lose'), ('申込', 'unknown')])
def test_result_requires_a_readable_stamp(monkeypatch, stamp, expected):
    monkeypatch.setattr(jp_practice, '_text', lambda *args: stamp)
    assert jp_practice.JpPractice._result(None, 0) == expected


def test_combat_stops_on_confirmation_without_clicking():
    class Device:
        def screenshot(self, force=False):
            return object()

    host = jp_practice.JpPractice(Device())
    host.classify = lambda frame: 'confirm'

    with pytest.raises(SallyStop, match='确认弹窗'):
        host._wait_for_result(0)


def test_auto_formation_waits_for_result_and_reads_the_returned_row(monkeypatch):
    class Device:
        def __init__(self):
            self.clicks = []

        def screenshot(self, force=False):
            return Image.new('RGB', (1508, 1003))

        def click(self, point):
            self.clicks.append(point)

    device = Device()
    host = jp_practice.JpPractice(device, poll=0)
    scenes = iter(('unknown', 'result', 'practice_list'))
    host.classify = lambda frame: next(scenes)
    monkeypatch.setattr(jp_practice.jp_vision, 'find',
                        lambda image, template: template == 'formation/picker-title')
    monkeypatch.setattr(jp_practice, '_text', lambda *args: '敗北')

    assert host._wait_for_result(1) == 'lose'
    assert device.clicks == [jp_practice.Point(754, 470)]

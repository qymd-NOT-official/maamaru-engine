from unittest.mock import Mock

import numpy as np
import pytest

from touken.flows import synthesize as flow
from touken.device_adapter import Point


def frame(start=0):
    image = np.zeros((720, 1280, 3), dtype=np.uint8)
    image[93:112, 133:151] = 255
    image[127+start:227+start, 1111:1116] = 240
    return image


@pytest.fixture
def host(monkeypatch):
    agent = flow.SynthesizeMixin()
    agent.config = {"dismantle": {"whitelist": ["厚藤四郎"]}}
    agent.device = Mock()
    agent.device.screenshot.return_value = frame()
    agent.device.template_match.return_value = Point(1068, 341)
    agent._compose_count_is = lambda n: n == 0
    monkeypatch.setattr(flow.time, "sleep", lambda _: None)
    return agent


def test_scroll_then_recheck_custom_name_and_moving_row(host, monkeypatch):
    host.device.screenshot.side_effect = [frame(), frame(60), frame(61)]
    host.device.template_match.side_effect = [Point(1068, 341), Point(1068, 339)]
    rows = iter(["乱藤四郎", "厚藤四郎", "厚藤四郎"])

    def read(image, roi, **kwargs):
        if roi.x == 430:
            return [(next(rows), 480, 376, .99)]
        return [("1级", 100, 20, .99)]

    monkeypatch.setattr(flow.cn_ocr, "read_region", read)
    scan = host._find_compose_material()
    assert "第 1 屏" in next(scan)
    with pytest.raises(StopIteration) as end:
        next(scan)
    assert end.value.value == ("厚藤四郎", Point(1068, 339))
    host.device.swipe.assert_called_once()
    host.device.click.assert_not_called()


def test_empty_list_disables_default_materials(host):
    host.config["dismantle"]["whitelist"] = []
    assert "白名单为空" in list(host._find_compose_material())[-1]
    host.device.swipe.assert_not_called()


@pytest.mark.parametrize("start,reason", [(0, "未向下移动"), (456, "已到底")])
def test_scroll_terminates(host, start, reason):
    host.device.screenshot.return_value = frame(start)
    host._compose_candidate = lambda *_: None
    assert reason in list(host._find_compose_material())[-1]
    assert host.device.swipe.call_count == (1 if start == 0 else 0)


@pytest.mark.parametrize("level,ranbu", [("11级", "1级"), ("1级", "6级"), ("1级", "")])
def test_skip_trained_or_unclear_duplicate(host, monkeypatch, level, ranbu):
    tokens = iter(["厚藤四郎", level, ranbu])
    monkeypatch.setattr(flow.cn_ocr, "read_region",
                        lambda *a, **kw: [(next(tokens), 480, 376, .99)])
    assert host._compose_candidate(frame(), {"厚藤四郎"}) is None


def test_checked_filter_or_selection_blocks_scan(host):
    image = frame()
    image[95:100, 136:143] = (0, 0, 255)
    host.device.screenshot.return_value = image
    assert "停止合成" in next(host._find_compose_material())
    host.device.screenshot.return_value = frame()
    host._compose_count_is = lambda n: n == 1
    assert "停止合成" in next(host._find_compose_material())
    host.device.click.assert_not_called()


def test_changed_row_aborts(host):
    host._compose_candidate = Mock(side_effect=[
        ("厚藤四郎", Point(1068, 341)), ("厚藤四郎", Point(1068, 442))])
    assert "复核失败" in next(host._find_compose_material())
    host.device.click.assert_not_called()


def test_selected_count_requires_exactly_one(monkeypatch):
    agent = flow.SynthesizeMixin()
    agent.device = Mock()
    read = Mock(side_effect=[[("1", 1, 0, .9), ("/ 30", 2, 0, .9)],
                             [("11 / 30", 1, 0, .9)], []])
    monkeypatch.setattr(flow.cn_ocr, "read_region", read)
    assert agent._compose_count_is(1)
    assert not agent._compose_count_is(1)
    assert not agent._compose_count_is(1)

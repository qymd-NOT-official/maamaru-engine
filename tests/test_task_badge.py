from unittest.mock import Mock

import cv2
import numpy as np
import pytest

from touken.flows import task_rewards_cn as cn
from touken.flows.rewards import RewardsMixin


@pytest.fixture
def text(monkeypatch):
    from touken import cn_ocr
    reader = Mock(return_value=[("任务", 0, 0, .99)])
    monkeypatch.setattr(cn_ocr, "read_region", reader)
    monkeypatch.setattr(cn.time, "sleep", lambda _: None)
    return reader


def frame(menu=False, badge=False):
    image = np.zeros((720, 1280, 3), np.uint8)
    x, y = (979, 462) if menu else (1188, 335)
    image[y:y+85, x:x+85] = (245, 250, 251) if menu else (43, 43, 43)
    image[y+51:y+85, x:x+85] = 99 if menu else 83
    for center in [(1188, 119), (1185, 441), (979, 351), (1101, 462)]:
        cv2.circle(image, center, 20, (20, 126, 30), -1)
    if badge:
        cv2.circle(image, (x, y), 20, (20, 126, 30), -1)
        cv2.putText(image, "3", (x-7, y+7), cv2.FONT_HERSHEY_SIMPLEX, .6, (255, 255, 255), 2)
    return image


@pytest.mark.parametrize("menu", [False, True])
def test_only_task_badge_counts(menu, text):
    assert cn._task_badge(frame(menu)) == ("通用入口" if menu else "本丸", False)
    assert cn._task_badge(frame(menu, True))[1] is True
    text.return_value = []
    assert cn._task_badge(frame(menu))[1] is None


def host(*images):
    runner = RewardsMixin()
    runner.device = Mock()
    runner.device.screenshot.side_effect = images
    runner.config = {"task_reward": {"tabs": {}}}
    runner.current_location = "出阵"
    runner._open_menu = Mock(return_value=True)
    runner.navigate_to_stream = Mock(return_value=iter(()))
    return runner


def test_home_empty_avoids_navigation(text):
    runner = host(frame(), frame())
    assert "无需进入" in list(runner.claim_task_rewards_stream())[-1]
    runner._open_menu.assert_not_called()
    runner.navigate_to_stream.assert_not_called()


def test_open_directory_once_from_another_screen(text):
    runner = host(None, frame(True), frame(True))
    list(runner.claim_task_rewards_stream())
    runner._open_menu.assert_called_once()
    runner.navigate_to_stream.assert_not_called()
    assert runner.current_location == "通用入口"


@pytest.mark.parametrize("images", [(frame(False, True),), (frame(), frame(False, True)),
                                    (None, None), (frame(), None)])
def test_unreadable_or_new_badge_keeps_original_claim_path(text, images):
    runner = host(*images)
    list(runner.claim_task_rewards_stream())
    runner.navigate_to_stream.assert_called_once_with("任务")


def test_home_after_claim_overrides_stale_task_location(text):
    runner = host(frame(), frame())
    runner.current_location = "任务"
    assert "无需进入" in list(runner.claim_task_rewards_stream())[-1]
    assert runner.current_location == "本丸"
    runner.navigate_to_stream.assert_not_called()
    runner._open_menu.assert_not_called()

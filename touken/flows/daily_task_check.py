"""国服委托记录不完整时，仅检查日常任务页，不操作领奖按钮。"""
import time

from ..device_adapter import roi_4to4


def _daily_page(frame):
    # 国服 1280×720 运行帧。日常选中时左侧为灰色，已完成任务复选框未勾选。
    if getattr(frame, "shape", None) != (720, 1280, 3):
        return False
    tab = frame[154:173, 36:64]
    return (abs(float(tab.mean()) - 189) < 5 and tab.std() < 6
            and frame[120:138, 137:155].min() > 238)


def pending(frame):
    """只返回仍有明确未完成行的项目。未找到、已领取或读不清均不授权消耗。"""
    from .. import cn_ocr
    if not _daily_page(frame):
        return {}
    lines = cn_ocr.read_region(frame, roi_4to4(238, 151, 1055, 671))
    result = {}
    titles = {"进行3次「锻刀」": "forge", "进行1次「刀解」": "dismantle", "进行1次「合成」": "synthesize"}
    for text, x, y, score in lines:
        kind = titles.get(text.strip())
        if not kind or score < .95 or not (300 < x < 380 and 165 <= y <= 585):
            continue
        if kind == "forge":
            # 右侧分数的分子、分母均须与同一任务行对齐。
            digits = [(t, cy-y) for t, cx, cy, conf in lines
                      if abs(cx-968) < 12 and conf >= .95 and 7 < cy-y < 72]
            top = [t for t, dy in digits if dy < 30]
            bottom = [t for t, dy in digits if dy > 48]
            if bottom == ["3"] and len(top) == 1 and top[0] in ("0", "1", "2"):
                result[kind] = int(top[0])
        else:
            # 单次任务没有分数。待领取及已完成标记都会破坏整块空白灰底。
            box = frame[y-6:y+74, 905:1020]
            if box.std() < 5 and abs(float(box.mean())-218) < 5:
                result[kind] = 0
    return result


def inspect_daily(agent):
    """一趟查看三项，不碰一键领取、已完成复选框或其他标签。"""
    from ..player_control import held
    if held() or not hasattr(agent, "_task_reward_goto"):
        return {}
    cfg = agent._task_reward_config()
    tab = cfg.get("tabs", {}).get("日常")
    if not tab:
        return {}
    for _ in agent._task_reward_goto():
        pass
    if agent.current_location != "任务":
        return {}
    device = agent.device
    try:
        if held():
            return {}
        agent._task_reward_click_tab(tab)
        confirmed = {}
        for _ in range(3):
            frame = device.screenshot(force=True)
            if held() or not _daily_page(frame) or not device.template_match("ui任务.png", threshold=.85):
                return {}
            if not device.swipe(680, 617, 680, 200, 700):
                return {}
            time.sleep(1.1)
            frame = device.screenshot(force=True)
            found = pending(frame)
            if found:
                time.sleep(.3)
                check = pending(device.screenshot(force=True))
                confirmed.update({k: v for k, v in found.items() if check.get(k) == v})
                if "synthesize" in confirmed or held():
                    break
        return {} if held() else confirmed
    finally:
        if not held():
            agent._task_reward_close_list(cfg)
        agent.current_location = None

# -*- coding: utf-8 -*-
"""日服一键日课，串联已经可以独立运行的日服任务。"""
from __future__ import annotations

import time

from . import jp_browser, jp_browser_probe, jp_duty, jp_game_device, jp_inbox, jp_listener, jp_practice, jp_repair, jp_sally, jp_task_rewards, jp_vision
from .flow_control import FlowAborted
from .jp_sortie import JpSortie
from .telemetry import get_jp_telemetry_store

STEPS = (
    ('收远征', 'jp-expedition-collect'),
    ('内番', 'jp-duty'),
    ('演练', 'jp-practice'),
    ('出阵', 'jp-sortie'),
    ('手入', 'jp-repair'),
    ('锻刀', 'jp-forge'),
    ('刀解', 'jp-dismantle'),
    ('合成', 'jp-compose'),
    ('任务奖励', 'jp-task-rewards'),
    ('收杂物箱', 'jp-inbox-supplies'),
    ('收件箱体检', 'jp-inbox-scan'),
    ('炼糖', 'jp-sugar'),
)
STEP_LABELS = [label for label, _ in STEPS]
DEFAULT_STEPS = [label for label in STEP_LABELS if label not in ('出阵', '收件箱体检', '锻刀', '刀解', '合成', '炼糖')]

_CATALOG_PAGES = frozenset({
    'duty_table', 'practice_list', 'practice_opponent', 'practice_team',
    'expedition', 'expedition-team', 'formation', 'era', 'map', 'team',
})


class _DailyNavigator(JpSortie):
    SCREENS = (JpSortie.SCREENS[:6] + jp_inbox._INBOX_SCREENS + jp_task_rewards._MISSION_SCREENS
               + jp_practice._PRACTICE_SCREENS + (('duty_table', ('duty/table',)),)
               + JpSortie.SCREENS[6:])
    _duty_skip_attempts = 0

    def _handle_boot_interruption(self, image, screen):
        if screen not in ('story', 'dialog'):
            return False
        if self._duty_skip_attempts >= 6:
            raise jp_sally.SallyStop('内番汇报跳过后未确认回到本丸')
        if not jp_duty.skip_result_dialogue(self, image, screen):
            return False
        self._duty_skip_attempts += 1
        return True


def _home(*, startup=False, scheduled=False, collecting=False):
    browser = jp_browser.JpBrowser()
    with jp_game_device.JpGameDevice(browser) as device:
        browser.close_dmm_campaign_banner()
        nav = _DailyNavigator(device)
        image, scene = nav._startup_screen()
        nav.defer_expedition_return = collecting
        if nav._handle_expedition_return(scene):
            return
        if scene == 'home':
            return
        if scene in ('repair', 'repair_select'):
            jp_repair._back_from_room(nav, scene)
            return
        if startup and ((scene == 'unknown' and nav._reload_updated_data(image))
                        or nav._handle_boot_interruption(image, scene)):
            nav._boot_to_home()
            return
        if startup and (scene == 'error_full' or (scene == 'unknown'
                        and jp_vision.find(image, 'error/frame-unavailable', threshold=.96))):
            device.reload()
            nav._boot_to_home()
            browser.close_dmm_campaign_banner()
            return
        if startup and (scene in ('boot_arrow', 'boot_honmaru', 'notice', 'loading')
                        or (scheduled and scene == 'unknown')):
            nav._boot_to_home()
            browser.close_dmm_campaign_banner()
            return
        if scene in _CATALOG_PAGES:
            nav._click_hit('home/catalog', '目録', image=image)
            nav._wait(frozenset({'directory'}), jp_sally.NAV_TIMEOUT,
                      frozenset({scene, 'unknown', 'loading', 'home'}), '打开目录')
            scene = 'directory'
        if scene != 'directory':
            nav._save_debug(image)
            raise jp_sally.SallyStop('未能确认回本丸的入口，已停止')
        nav._click_hit('directory/home', '目录本丸瓦')
        nav._wait(frozenset({'home'}), jp_sally.NAV_TIMEOUT,
                  frozenset({'directory', 'unknown', 'loading'}), '返回本丸')


def _record(event_type, **payload):
    get_jp_telemetry_store().record_event(event_type, {'server': 'jp', **payload})


def _wait_for_browser():
    deadline = time.monotonic() + 90
    while time.monotonic() < deadline:
        if any(jp_browser_probe.is_game_page(row) for row in jp_listener._http_json('/json/list') or ()):
            return
        time.sleep(2)
    raise jp_browser.BrowserError('等了 90 秒仍未找到日服游戏页面')


def run(config_path, params, dispatch):
    """只在确认回到本丸后启下一项。单项失败会写明并保留失败状态。"""
    params = params or {}
    selected = params.get('steps', DEFAULT_STEPS)
    if (not isinstance(selected, list) or not selected
            or any(not isinstance(label, str) or label not in STEP_LABELS for label in selected)):
        raise FlowAborted('请勾选有效的日服日课项目')
    overrides = {
        'jp-expedition-collect': {
            'redispatch': params.get('expedition_redispatch') is True,
            'sakura_before_dispatch': params.get('sakura_before_dispatch') is True,
        },
        'jp-forge': {'action': params.get('forge_action', 'preview'), '_daily': True,
                     'times': params.get('forge_times', 3),
                     'capacity_action': params.get('forge_capacity_action', 'stop'),
                     'watch_names': params.get('forge_watch_names', ''),
                     'stop_on_hit': params.get('forge_stop_on_hit', True),
                     'single_speedup': params.get('forge_speedup', False),
                     **{k: params.get(k, 50) for k in ('recipe_charcoal', 'recipe_steel',
                                                       'recipe_coolant', 'recipe_whetstone')}},
        'jp-dismantle': {'action': params.get('dismantle_action', 'preview')},
        'jp-compose': {'action': params.get('compose_action', 'preview')},
        'jp-sugar': {'action': params.get('sugar_action', 'preview')},
        'jp-duty': {'restart': params.get('duty_restart', True)},
        'jp-practice': {'team_no': params.get('practice_team', 2),
                        'max_wins': params.get('practice_wins', 3),
                        'dry_run': params.get('practice_preview', False)},
        'jp-sortie': {
            'chapter': params.get('sortie_chapter', 1),
            'map_no': params.get('sortie_map_no', 1),
            'team_no': params.get('sortie_team_no', 1),
            'rounds': params.get('sortie_rounds', 1),
            'repair_threshold': params.get('sortie_repair_threshold', 'light'),
            'fatigue_threshold': params.get('sortie_fatigue_threshold', 30),
            'stop_on_fatigue': True, 'repair_on_injury': 'stop', 'auto_march': True,
        },
        'jp-repair': {'team_no': params.get('repair_team', 2)},
    }
    expected_failures = (FlowAborted, jp_sally.SallyStop, jp_browser.BrowserError,
                         jp_vision.TemplateNotFound, TimeoutError)
    entry = {'collecting': True} if '收远征' in selected else {}
    try:
        if params.get('_scheduled_start') is True:
            yield '[日服日课] 到点开工，等待日服游戏页面'
            _wait_for_browser()
            _home(startup=True, scheduled=True, **entry)
        else:
            _home(startup=True, **entry)
    except expected_failures as exc:
        raise FlowAborted(f'日服日课无法进入本丸：{exc}') from exc

    completed = []
    failed = []
    for label, script in STEPS:
        if label not in selected:
            continue
        started = time.time()
        yield f'[日服日课] 开始 {label}'
        detail = None
        try:
            yield from dispatch(script, config_path, overrides.get(script, {}))
        except expected_failures as exc:
            detail = str(exc)

        try:
            _home()
        except expected_failures as exc:
            detail = f'{detail}。{exc}' if detail else str(exc)
            _record('jp_daily.step', step=label, status='failed', detail=detail, elapsed=time.time()-started)
            raise FlowAborted(f'{label}后未确认回到本丸：{detail}。后续项目已停止') from exc

        if detail:
            failed.append(label)
            yield f'[日服日课] {label}未完成：{detail}'
        else:
            completed.append(label)
            yield f'[日服日课] {label}已检查完毕'
        _record('jp_daily.step', step=label, status='failed' if detail else 'completed',
                detail=detail, elapsed=time.time()-started)

    yield f'[日服日课] 收工，已完成 {len(completed)} 项' + (f'，未完成：{"、".join(failed)}' if failed else '')
    if failed:
        raise FlowAborted('日服日课有未完成项目：' + '、'.join(failed))

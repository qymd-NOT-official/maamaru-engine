# -*- coding: utf-8 -*-
"""日服合战场（jp-sortie）：指定时代/小图/部队刷圈的宿主，日服出阵的统一入口。

旧「日服出阵」入口（jp-sally，用游戏记忆的图连刷）已并入本宿主：每圈
自己选时代卡 + 小图卡，不依赖游戏记忆的选择。导航/选队/委托自动行军/
队伍数据检查全部复用 Sally 底座，不手搓零件；流程编排照 jp_edocastle
的风格（圈循环 + 通信错误自愈）。

安全底线（同 jp_sally / jp_edocastle）：

- 只点认得出的画面；模板没标定就列清楚缺什么然后停，绝不盲点。
  日服模板只准从 JpBrowser 实跑帧裁剪（截图同源纪律）。
- 行军途中任何确认弹窗一律停——重伤警告就是弹窗，绝不点「继续行军」。
- 出发前经队伍数据通道确认状态：重伤拦截、空队/不在待命/数据不新鲜
  一律停（复用 Sally._check_party）。
- 疲劳停止走 jp_party 数据通道读气力值，阈值是参数；触线收工不硬刷。
- 伤势停止走同一数据通道的伤势分级，阈值是参数（light 带伤即停 /
  medium 中伤以上 / heavy 只靠重伤硬拦）；触线收工不硬刷。
- 记录只写日服数据目录（JP_DATA_DIR 的独立账房库）。

出阵前整备与手入续跑（2026-11-22 接线，键名对齐国服合战场）：

- 换队长/补刀装照 jp_formation 的集成契约：成功后画面在部队屏且
  数据新鲜，之后补一次 _pick_map 防编成页行程带偏选图，照旧选队。
  数据不齐/不新鲜时那两个流程自己跳过（「本轮不换/不补」），不拦出阵。
- 手入照 jp_repair 的调用契约：触线才修，每圈最多修一轮；RepairReport
  .unconfirmed 按仍带伤处理（复查仍触线就收工），绝不假绿。
  【手入 E2E 首修未真机验证】（标定期账号无伤员）：repair_stop/continue
  上线后前几跑要盯着日志，验证不了就如实报，不许假绿。
- 重伤硬拦（_check_party）保持整任务停车不动，不进手入——比国服的
  重伤也先修后跑保守，有意为之。

【实机标定进度】（2026-11-11 云端骨架 → 本机标定）：

1. ERA_OFFSETS / MAP_OFFSETS：已真机标定。8 张时代卡同屏（编号竖排：
   上行一三五七、下行二四六八），4 张小图卡同屏横排。
2. 委托幂等：部队屏「依頼中」标记（team/automarch-active）已标定，
   已挂着就跳过 _enable_automarch——再点会打开取消委托的弹窗。
3. 起跑撞上启动途中（音量注意/标题页/读条）先走启动序列接续，
   已加守卫（标定采集实测撞上过）。

【2026-12-11 真机验证】：

1. 1-1 使用自动行军时，点出阵直接开始行军，收工后自动返本丸并记一圈。
2. 行军中已观察到地图和自动行军白刃战，遇到确认窗仍按安全停止处理。
3. 已选中的时代卡和地图卡能否跳级还需分开验证；选图按实际画面推进。
"""
from __future__ import annotations

import time

from . import jp_browser, jp_expedition, jp_formation, jp_game_device, jp_party, jp_repair
from . import jp_march, jp_sally, jp_vision
import numpy as np

from . import sword_db, team_state
from .flows.battle import BattleMixin

SCRIPT_NAME = 'jp-sortie'

_ERROR_SCREEN = ('error', ('error/screen',))
# 整页版错误页（米黄底狐狸哭脸，没有再読み込み按钮，只能整页刷新）
_ERROR_FULL_SCREEN = ('error_full', ('error/screen-full',))

# 画面分类：覆盖层（前 6 条）之后插入错误页（弹窗版+整页版），
# 目录页之后再插入手入室两条（照 jp_repair.REPAIR_SCREENS 的顺序，
# repair_select 在前——选人面板会盖住手入室标题锚点），
# 其余沿用 Sally（普通出阵的时代/小图/部队屏锚点都是 Sally 自带的）。
SCREENS = (jp_sally.SCREENS[:6]
           + (_ERROR_SCREEN, _ERROR_FULL_SCREEN, ('error_full', ('error/session-expired',)))
           + jp_expedition.EXPEDITION_SCREENS
           + jp_sally.SCREENS[6:9]
           + jp_repair.REPAIR_SCREENS
           + jp_sally.SCREENS[9:])

# 进图导航：与 Sally 同一张表，但到时代屏就停（时代/小图由 _pick_map
# 状态驱动地选，不让 route 拿游戏记忆的选择自动决定）。
SORTIE_ROUTE = {k: v for k, v in jp_sally.SALLY_ROUTE.items()
                if k not in ('era', 'map')}

# 回本丸导航：时代/小图/部队屏右上都有目録按钮（jp_expedition 已实机
# 实证），经目録大页点「本丸」瓦回本丸——目录的关闭按钮是回到打开它
# 的那一屏，回本丸必须走本丸瓦（2026-11-11 排雷实机验证，别用
# common/back 瞎点）。shiki_menu 是指挥菜单浮层，不在这条路线里：
# 起手撞见属于怪现场，交给 _navigate 安全停车。
HOME_ROUTE = {
    **jp_repair.HOME_ROUTE,
    'expedition': ('hit', 'common/back', '远征页返回箭头'),
    'expedition-team': ('hit', 'common/back', '远征选队返回箭头'),
    'directory': ('hit', 'directory/home', '目录本丸瓦'),
    'formation': ('near', 'formation/label', jp_sally.BACK_ARROW_OFFSET,
                  '编成页返回箭头'),
    'era': ('hit', 'home/catalog', '时代屏目录按钮'),
    'map': ('hit', 'home/catalog', '选图屏目录按钮'),
    'team': ('hit', 'home/catalog', '部队屏目录按钮'),
}

# 时代卡中心，相对 era/decide 锚点中心（基准空间像素，2026-11-11
# 真机标定）。8 卡同屏不用翻页；编号是竖排的：上行一三五七、下行二四六八。
ERA_OFFSETS = {
    1: (-1045, -291), 2: (-938, -136), 3: (-823, -291), 4: (-720, -136),
    5: (-605, -291), 6: (-495, -136), 7: (-380, -291), 8: (-277, -136),
}
# 小图卡缩略图中心，相对 map/team-select 锚点中心（基准空间像素，
# 2026-11-11 真机标定）。4 卡同屏横排。
MAP_OFFSETS = {
    1: (-1076, -447), 2: (-752, -447), 3: (-428, -447), 4: (-104, -447),
}

# 体检要验的模板（Sally 底座已验过的不在列；era/decide、map/team-select、
# team/depart 是早期本机标定 + 2026-11-11 重裁，照列防回归；
# team/automarch-active 是委托「依頼中」标记，2026-11-11 真机标定）
_REQUIRED_TEMPLATES = (
    'directory/sally', 'directory/home',
    'era/decide', 'map/team-select', 'team/depart', 'team/automarch-active',
    'error/screen', 'error/reload', 'error/screen-full',
)

PICK_BEATS = 25          # 选图状态机的心跳上限（每拍约 1 秒）
NUMERAL = '一二三四五'
ERAS = tuple(range(1, 9))       # 时代一～八
MAP_NOS = tuple(range(1, 5))    # 小图一～四


class _Departure(BattleMixin):
    """合战场直接入图。共享选队、验伤和重伤拦截顺序，日服不点击确认窗。"""

    def __init__(self, nav, watch, team, fatigue, auto_march, injury_threshold):
        self.injury_threshold = injury_threshold
        self.nav, self.device, self.watch = nav, nav.device, watch
        self.team, self.fatigue, self.auto_march = team, fatigue, auto_march

    def _pending_expedition_restore(self):
        # 日服在选队数据到达后、换队长和补装之前，按本队现状检查还原记录。
        return False

    def _pick_team(self, team_no):
        self.nav._select_team(team_no)
        self.nav._verify_team_tab(team_no)

    def _combined_injury_status(self, cfg, team_no, cache):
        latest = self.nav._await_party_data(self.watch)
        self.nav._check_party(self.watch, team_no, latest)
        if self.fatigue is not None:
            self.nav._check_fatigue(latest, team_no, self.fatigue)
        snapshot = jp_party.build_team_snapshot(latest[1], team_no, now=latest[0])
        self.expected_payload = latest[1]
        self.expected_team = snapshot
        injuries = {member.injury for member in snapshot.members}
        return next((v for v in ('重伤', '中伤', '轻伤') if v in injuries), None), None

    def _click_depart(self, cfg):
        self.nav._configure_march(self.auto_march)
        self.nav._verify_team_tab(self.team, auto_march=self.auto_march)
        latest = self.watch.latest()
        if (not latest or not 0 <= time.time() - latest[0] <= jp_sally.PARTY_DATA_MAX_AGE
                or latest[0] < self.expected_team.observed_at):
            raise jp_sally.SallyStop('选队后部队状态已过期，停止出阵')
        if latest[0] > self.expected_team.observed_at:
            self.nav._check_party(self.watch, self.team, latest)
            fresh = jp_party.build_team_snapshot(latest[1], self.team, now=latest[0])
            before = [(m.slot, m.serial_id, m.equipment) for m in self.expected_team.members]
            if before != [(m.slot, m.serial_id, m.equipment) for m in fresh.members]:
                raise jp_sally.SallyStop('选队后成员或刀装已变化，停止出阵')
            self.nav._check_injury(latest, self.team, self.injury_threshold)
            if self.fatigue is not None:
                self.nav._check_fatigue(latest, self.team, self.fatigue)
            self.expected_team, self.expected_payload = fresh, latest[1]
            self.nav.log('选队后收到更新，已重新核对成员和伤势')
        # 断线重试或下圈不能沿用本次出发前的验伤数据。
        self.nav._last_departure_at = time.time()
        self.nav._depart()
        return True

    def _match_departure_prompt(self, cfg):
        # _depart 已等待离开选队页，下一步只验收，不走国服补票或刀装弹窗。
        if not self.nav._entered_map():
            raise jp_sally.SallyStop('未确认进入地图，停止操作')
        return True

    def _deny_heavy_injury_warning(self, cfg):
        # 日服任何弹窗都停，不尝试在警告窗中点击。
        self.nav._check_march_interrupt_on_frame()
        return False


class JpSortie(jp_sally.Sally):
    """日服普通出阵宿主：Sally 的导航/选队/队伍检查底座 + 选图刷圈流程。"""

    SCREENS = SCREENS

    def __init__(self, device, params: dict | None = None, log=print,
                 poll: float = 2.0,
                 stuck_seconds: float = jp_sally.STUCK_SECONDS,
                 save_debug=None):
        super().__init__(device, log=log, poll=poll,
                         stuck_seconds=stuck_seconds, save_debug=save_debug)
        self._params = dict(params or {})
        self._last_departure_at = None

    # ==================== 宿主设施 ====================

    def record_event(self, event_type: str, **payload):
        """日服账房：只写 JP_DATA_DIR 的独立账房库，与国服互不可见。"""
        try:
            from .telemetry import get_jp_telemetry_store
            return get_jp_telemetry_store().record_event(event_type, payload)
        except Exception:
            return None

    def _preflight(self) -> list[str]:
        """模板体检：缺的逐条列出（绝不静默、绝不给假值）。

        按本次参数合并体检：换队长/补刀装开了才查编成页素材
        （jp_formation.missing_templates），手入续跑开了才查手入素材
        （jp_repair.preflight）——不开的功能不拦起跑。"""
        missing = []
        for name in _REQUIRED_TEMPLATES:
            try:
                jp_vision.load_template(name)
            except jp_vision.TemplateNotFound as exc:
                missing.append(str(exc))
        if self._params.get('rotate_captain') or self._params.get('auto_equip'):
            missing.extend(jp_formation.missing_templates())
        if self._params.get('repair_on_injury', 'stop') != 'stop':
            missing.extend(jp_repair.preflight())
        if not self._params.get('auto_march', True):
            missing.extend(jp_march.check_templates(self._params.get('retreat_before_boss', False)))
            try:
                jp_vision.load_template('dialog/automarch-cancel')
            except jp_vision.TemplateNotFound as exc:
                missing.append(str(exc))
        return missing

    # ==================== 导航 ====================

    def _goto_sortie(self) -> str:
        """走到出阵的时代/小图/部队屏之一（哪层先撞上算哪层，选图接手）。"""
        return self._navigate(SORTIE_ROUTE, frozenset({'era', 'map', 'team'}),
                              '前往出阵')

    def _go_home(self) -> None:
        """回本丸：目録大页走「本丸」瓦（目录的关闭按钮回的是打开它的屏）。"""
        screen = self.classify(self.device.screenshot(force=True))
        if screen in ('repair', 'repair_select'):
            jp_repair._back_from_room(self, screen)
            return
        self._navigate(HOME_ROUTE, frozenset({'home'}), '回本丸')

    # ==================== 选图（状态驱动，不认死流程） ====================

    def _pick_map(self, chapter: int, map_no: int) -> None:
        """选时代卡 → 选小图卡 → 进部队屏。

        游戏会记住上次选的时代/小图：点到已选中的项可能等于确认直接
        跳级（国服实测机制，日服待实机验证，见模块头清单第 3 条）。
        所以每拍先认自己在哪页再动手，三种落点都接得住：
          部队屏 = 已被跳级送到，直接收工；
          小图屏 = 点小图卡，再到小图屏才点「部队选择」入口；
          时代屏 = 点时代卡，仍在时代屏才补点「决定」。
        """
        map_picked = False
        for _ in range(PICK_BEATS):
            image = self.device.screenshot(force=True)
            screen = self.classify(image)
            if screen == 'team':
                return
            if screen == 'map':
                if not map_picked:
                    self._click_near('map/team-select', MAP_OFFSETS[map_no],
                                     f'小图{NUMERAL[map_no - 1]}卡片',
                                     image=image)
                    map_picked = True
                else:
                    self._click_hit('map/team-select', '部队选择入口',
                                    image=image)
                time.sleep(1.0)
                continue
            if screen == 'era':
                self._click_near('era/decide', ERA_OFFSETS[chapter],
                                 f'时代{NUMERAL[chapter - 1]}卡片',
                                 image=image)
                time.sleep(0.8)
                # 点已选中的时代卡可能已跳级：仍在时代屏才补点决定
                image = self.device.screenshot(force=True)
                if self.classify(image) == 'era':
                    self._click_hit('era/decide', '时代决定', image=image)
                time.sleep(1.0)
                continue
            if screen == 'loading':
                time.sleep(self.poll)
                continue
            if screen in ('dialog', 'confirm', 'automarch_dialog'):
                self._save_debug(image)
                raise jp_sally.SallyStop(
                    '选图时出现了确认弹窗，已停止；请人工查看游戏')
            if screen in ('error', 'error_full'):
                raise _CommError()
            self._save_debug(image)
            raise jp_sally.SallyStop(
                '选图时遇到了不认识的画面，已停止（截图已存到 debug）')
        self._save_debug(self.device.screenshot(force=True))
        raise jp_sally.SallyStop('选图超时，已停止；请人工查看游戏')

    # ==================== 出发 / 盯屏 ====================

    def _automarch_active(self, image) -> bool:
        """部队屏上委托是否已挂（「依頼中」标记）。

        已挂着时绝不再点自动行军按钮——那打开的是取消委托的弹窗，
        点确认位等于把委托撤了（江户城同款幂等逻辑，照 edo/march-active）。"""
        return jp_vision.find(image, 'team/automarch-active') is not None

    def _configure_march(self, auto_march: bool) -> None:
        image = self.device.screenshot(force=True)
        active = self._automarch_active(image)
        if auto_march:
            if active:
                self.log('自动行军委托已开着')
            else:
                self._enable_automarch()
            return
        if self.classify(image) != 'team':
            raise jp_sally.SallyStop('未确认部队选择画面，停止切换行军方式')
        if not active:
            return
        self._click_near('team/depart', jp_sally.AUTOMARCH_OFFSET, '自动行军按钮', image=image)
        self._wait({'automarch_dialog'}, jp_sally.NAV_TIMEOUT, {'team', 'loading'}, '打开自动行军')
        image = self.device.screenshot(force=True)
        if self.classify(image) != 'automarch_dialog':
            raise jp_sally.SallyStop('未确认自动行军设置，停止取消委托')
        self._click_hit('dialog/automarch-cancel', '取消自动行军委托', image=image)
        time.sleep(1.0)
        image = self.device.screenshot(force=True)
        if self.classify(image) == 'automarch_dialog':
            self._click_near('dialog/automarch-request', jp_sally.DIALOG_CLOSE_OFFSET,
                             '关闭自动行军弹窗', image=image)
        self._wait({'team'}, jp_sally.NAV_TIMEOUT, {'automarch_dialog', 'loading'}, '返回部队选择')
        image = self.device.screenshot(force=True)
        if self.classify(image) != 'team' or self._automarch_active(image):
            raise jp_sally.SallyStop('未能确认已取消自动行军，停止出阵')
        self.log('已取消自动行军委托')

    def _verify_team_tab(self, team_no, *, auto_march=None):
        """日服运行帧 1508 宽，选中页签底色为灰，未选为红。避开白色文字和边缘。"""
        image = self.device.screenshot(force=True)
        hit = jp_vision.find(image, 'team/depart')
        if not hit or self.classify(image) != 'team':
            raise jp_sally.SallyStop('未能确认出阵部队画面，已停止')
        selected = []
        for number, (dx, dy) in jp_sally.TEAM_TAB_OFFSETS.items():
            x, y = int(hit.nx * image.width + dx), int(hit.ny * image.height + dy)
            pixels = np.asarray(image.crop((x - 30, y - 15, x + 30, y + 7)).convert('RGB'))
            red = pixels[:, :, 0]
            if ((red > 135) & (red < 226) & (np.ptp(pixels, axis=2) < 12)).mean() > .45:
                selected.append(number)
        if selected != [team_no]:
            self._save_debug(image)
            raise jp_sally.SallyStop(f'没有确认选中第{team_no}部队，已停止出阵')
        if auto_march is not None and self._automarch_active(image) != auto_march:
            raise jp_sally.SallyStop('行军方式与设置不符，已停止出阵')
        return image

    def _check_march_interrupt_on_frame(self):
        image = self.device.screenshot(force=True)
        screen = self.classify(image)
        self._check_march_interrupt(screen, image)
        return screen

    def _entered_map(self):
        for _ in range(6):
            screen = self._check_march_interrupt_on_frame()
            if screen in ('battle', 'field', 'mapview', 'result', 'story'):
                return True
            if screen not in ('unknown', 'loading'):
                return False
            time.sleep(.5)
        return False

    def _depart(self) -> None:
        """点 いざ出陣!! 并验证真离开了部队屏。

        日服普通合战场有无二次确认窗待实机验证（见模块头清单第 4 条）；
        见到任何弹窗一律停——重伤警告就是弹窗。"""
        self._click_hit('team/depart', '出阵按钮')
        for _ in range(6):
            time.sleep(1.5)
            image = self.device.screenshot(force=True)
            screen = self.classify(image)
            if screen in ('loading', 'battle', 'field', 'mapview', 'result'):
                self.log('出发，进入行军')
                return
            if screen in ('dialog', 'confirm', 'automarch_dialog'):
                self._save_debug(image)
                raise jp_sally.SallyStop(
                    '出阵时出现了确认弹窗，已停止；'
                    '请人工查看游戏（截图已存 debug）')
            if screen in ('error', 'error_full'):
                raise _CommError()
            # team 残留帧：继续等
        self._save_debug(self.device.screenshot(force=True))
        raise jp_sally.SallyStop('出阵没有生效，已停止；'
                                 '请人工查看游戏（截图已存 debug）')

    def _check_march_interrupt(self, screen, image) -> None:
        if screen in ('error', 'error_full'):
            raise _CommError()
        if screen in ('dialog', 'confirm', 'automarch_dialog'):
            self._save_debug(image)
            raise jp_sally.SallyStop(
                '行军途中出现了确认弹窗（可能是重伤警告），已停止；'
                '请人工查看游戏')

    def _recover_error(self) -> bool:
        """通信错误自愈；返回 True 表示这一圈已在恢复过程中收完。

        报错的瞬间游戏可能已自己恢复（瞬断），按当前画面分派：
        已回本丸 = 圈已收完；整页版错误页只能整页刷新；弹窗版点
        再読み込み后重走启动序列（本轮要重跑）；其他画面如实停车。"""
        image = self.device.screenshot(force=True)
        screen = self.classify(image)
        if screen == 'home':
            self.log('通信错误已自己恢复，这一圈其实已经跑完了')
            return True
        if screen == 'error_full':
            self.log('整页版通信错误页，整页刷新重来…')
            self.device.reload()
            time.sleep(5.0)
            self._boot_to_home()
            return False
        if screen != 'error':
            self._save_debug(image)
            raise jp_sally.SallyStop(
                '通信错误后画面落点不认识，已停止；请人工查看游戏（截图已存 debug）')
        self.log('游戏报了通信错误，重新加载页面…')
        self._click_hit('error/reload', '错误页重载按钮', image=image)
        time.sleep(5.0)
        self._boot_to_home()
        return False

    # ==================== 队伍数据 ====================

    def _fetch_party_fresh(self, watch):
        """走远征画面逼游戏拉 /conquest 拿新鲜队伍数据（页面内导航，
        不刷新——梯子卡的时候刷新页面是白页死亡螺旋，2026-11-10 实测）。

        调用时应在时代/小图/部队屏；先经目録本丸瓦回本丸，拿完数据
        留在本丸，由调用方重新导航进图。"""
        self.log('去远征画面拿一次队伍数据…')
        image = self.device.screenshot(force=True)
        if self.classify(image) == 'expedition':
            self._click_hit('common/back', '远征页返回箭头', image=image)
            self._wait(frozenset({'home'}), jp_sally.NAV_TIMEOUT,
                       frozenset({'expedition', 'loading', 'unknown'}), '离开远征画面')
        self._go_home()
        self._click_hit('home/catalog', '目录按钮')
        self._wait(frozenset({'directory'}), jp_sally.NAV_TIMEOUT,
                   frozenset({'home', 'loading', 'unknown'}), '打开目录')
        requested_at = time.time()
        self._click_hit('directory/expedition', '目录远征入口')
        self._wait(frozenset({'expedition'}), jp_sally.NAV_TIMEOUT,
                   frozenset({'directory', 'home', 'loading', 'unknown', 'map'}), '打开远征')
        latest = self._await_party_data(watch, after=requested_at)
        self._click_hit('common/back', '远征页返回箭头')
        self._wait(frozenset({'home'}), jp_sally.NAV_TIMEOUT,
                   frozenset({'expedition', 'loading', 'unknown'}), '远征画面回本丸')
        return latest

    def _check_fatigue(self, latest, team_no: int, threshold: int, *, select=False) -> None:
        """疲劳停止：任一成员气力 ≤ 阈值就收工（不硬刷）。

        气力字段缺失的成员不拦（_check_party 已保证伤势数据齐全；
        气力读不到只记日志，不当停车理由）。"""
        captured_at, payload = latest
        snapshot = jp_party.build_team_snapshot(payload, team_no,
                                                now=captured_at)
        if snapshot is None:
            return  # 编制认不出：_check_party 已经停过了，到不了这里
        tired = [m for m in snapshot.members
                 if m.fatigue is not None and m.fatigue <= threshold]
        if tired and threshold < 49:
            roster = jp_party._sword_map(payload)
            frame = None
            unresolved = []
            for member in tired:
                sid = roster[member.serial_id].get('sword_id')
                found = sword_db.find_game_sword(sid) if type(sid) is int else None
                if not found:
                    unresolved.append(member)
                    continue
                if frame is None:
                    if select:
                        self._select_team(team_no)
                    frame = self._verify_team_tab(team_no)
                value = jp_formation.row_energy(frame, member.slot, found[1]['name'], member.fatigue)
                if value is None or value <= threshold:
                    unresolved.append(member)
                else:
                    self.log(f'{member.name}气力已从 {member.fatigue} 恢复至 {value}，按画面继续')
            tired = unresolved
        if tired:
            names = '、'.join(m.name or f'#{m.serial_id}' for m in tired)
            raise jp_sally.SallyStop(
                f'{names}的气力已经掉到 {threshold} 或以下，'
                f'按疲劳停止收工；去喂喂团子或者换队吧')

    def _check_injury(self, latest, team_no: int, threshold: str) -> None:
        """伤势停止：任一成员达到伤势阈值就收工（不硬刷）。

        light=带伤即停、medium=中伤以上、heavy=不加新拦截（重伤成员在
        _check_party 已被硬拦，到不了这里）。分级复用国服
        team_state.injury_reaches_threshold；满血或擦伤时 injury 是 None，
        先滤掉再比——该函数把 None 当「伤势未知」按最保守档拦，不适用。"""
        captured_at, payload = latest
        snapshot = jp_party.build_team_snapshot(payload, team_no,
                                                now=captured_at)
        if snapshot is None:
            return  # 编制认不出：_check_party 已经停过了，到不了这里
        hurt = [m for m in snapshot.members
                if m.injury is not None
                and team_state.injury_reaches_threshold(m.injury, threshold)]
        if hurt:
            names = '、'.join(f'{m.name or f"#{m.serial_id}"}（{m.injury}）'
                              for m in hurt)
            raise jp_sally.SallyStop(
                f'{names}，按伤势停止条件收工；请先手入或换人')

    # ==================== 伤势停止 + 手入分派 ====================

    def _injury_gate(self, latest, team_no: int, party_watch, chapter: int,
                     map_no: int, injury_threshold: str,
                     repair_on_injury: str):
        """伤势停止检查；触线时按 repair_on_injury 分派，返回通过检查的
        最新 (捕获时间, 载荷)。

        repair_on_injury='stop' 照旧收工；非 stop 且本圈还没修过 → 调
        jp_repair.repair_team_stream 修一轮（continue=札秒修，
        repair_stop=慢修），回来后重跑 _check_party + _check_injury，
        仍触线才真正收工。每圈最多修一轮，防「修完又触线 → 再修」横跳。
        repair_stop 修完（或修不了）就收工；continue 修好才继续。
        修复没能确认（RepairReport.unconfirmed）一律按仍带伤处理——
        复查时数据里还带伤就收工，绝不当成修好了继续跑。重伤硬拦在
        _check_party，照旧整任务停车，不进手入（比国服保守，有意为之）。"""
        repaired = False
        while True:
            try:
                self._check_injury(latest, team_no, injury_threshold)
                return latest
            except jp_sally.SallyStop:
                if repair_on_injury == 'stop' or repaired:
                    raise
                repaired = True
            use_speedup = repair_on_injury == 'continue'
            self.log('伤势触线，送手入一轮（'
                     + ('札秒修后继续' if use_speedup else '慢修后收工')
                     + '）…')
            report = jp_repair.repair_team_stream(
                self, party_watch, team_no, use_speedup=use_speedup)
            detail = self._repair_report_lines(report)
            if repair_on_injury == 'repair_stop':
                self.log(detail)
                raise jp_sally.SallyStop(
                    '伤势触线，已送手入，按「手入后停止任务」收工')
            # continue：修完拿新数据复查（repair 完事回本丸，重新进图）
            self.log(detail + '，复查队伍状态…')
            latest = self._await_party_data(party_watch)
            if latest is None:
                self._fetch_party_fresh(party_watch)
                latest = self._await_party_data(party_watch)
            self._goto_sortie()
            self._pick_map(chapter, map_no)
            self._check_party(party_watch, team_no, latest)

    @staticmethod
    def _repair_report_lines(report) -> str:
        parts = []
        if report.repaired:
            parts.append('已确认修好：' + '、'.join(report.repaired))
        if report.slow_running:
            parts.append('慢修已开工：' + '、'.join(report.slow_running)
                         + '（回满要现实时间）')
        if report.unconfirmed:
            # 没能确认的按仍带伤处理，措辞里必须说清，绝不假绿
            parts.append('修复没能确认：' + '、'.join(report.unconfirmed)
                         + '（按仍带伤处理）')
        return '；'.join(parts) if parts else '手入位里没有要修的伤刀'

    # ==================== 主流程 ====================

    def run(self, chapter: int, map_no: int, team_no: int, rounds: int,
            party_watch=None, stop_on_fatigue: bool = True,
            fatigue_threshold: int = 30, injury_threshold: str = 'heavy',
            rotate_captain: bool = False, rotate_captain_margin: int = 10,
            auto_equip: bool = False,
            repair_on_injury: str = 'stop', auto_march: bool = True,
            formation_mode: str = 'auto', formation: str = '逆行阵',
            retreat_before_boss: bool = False) -> None:
        """跑 rounds 圈普通合战场；日志经 self.log 输出。

        rotate_captain/auto_equip：出阵前换队长/补刀装（要队伍数据通道），
        成功后画面在部队屏，照旧继续选队出发。repair_on_injury：
        伤势触线后的处理——stop=直接收工（现状），repair_stop=送手入后
        收工，continue=札秒修后复查、修好才继续剩余圈数。"""
        if chapter not in ERAS:
            raise ValueError('章节（时代）应在 1-8 之间')
        if map_no not in MAP_NOS:
            raise ValueError('小图编号应在 1-4 之间')
        if team_no not in jp_sally.TEAM_TAB_OFFSETS:
            raise ValueError('部队番号应在 1-5 之间')
        if not 1 <= rounds <= 200:
            raise ValueError('圈数应在 1-200 之间')
        if not 1 <= fatigue_threshold <= 99:
            raise ValueError('疲劳阈值应在 1-99 之间')
        if injury_threshold not in ('light', 'medium', 'heavy'):
            raise ValueError('伤势停止条件应是 light、medium 或 heavy')
        try:
            rotate_captain_margin = int(rotate_captain_margin)
        except (TypeError, ValueError):
            raise ValueError('换队长阈值应是 5、10 或 20')
        if rotate_captain_margin not in (5, 10, 20):
            raise ValueError('换队长阈值应是 5、10 或 20')
        if repair_on_injury not in ('continue', 'repair_stop', 'stop'):
            raise ValueError('停止后的处理应是 continue、repair_stop 或 stop')
        rotate_captain = bool(rotate_captain)
        auto_equip = bool(auto_equip)
        if not isinstance(auto_march, bool) or not isinstance(retreat_before_boss, bool):
            raise ValueError('行军开关必须为布尔值')
        if auto_march and retreat_before_boss:
            raise ValueError('王点前撤退需要手动行军')
        if not auto_march:
            if party_watch is None:
                raise ValueError('手动行军需要队伍数据通道')
            formation = jp_march._formation_name(formation)
            if formation_mode not in ('manual', 'auto') or formation not in jp_march.FORMATION_TEMPLATES:
                raise ValueError('日服阵形模式或阵形名称不正确')
        if party_watch is None and (rotate_captain or auto_equip
                                    or repair_on_injury != 'stop'):
            raise ValueError('换队长、补刀装和手入续跑都需要队伍数据通道')
        # 体检按本次实参合并：preflight 从 self._params 读开关状态
        self._params.update({
            'auto_march': auto_march,
            'retreat_before_boss': retreat_before_boss,
            'rotate_captain': rotate_captain,
            'rotate_captain_margin': rotate_captain_margin,
            'auto_equip': auto_equip,
            'repair_on_injury': repair_on_injury,
        })
        missing = self._preflight()
        if missing:
            self.log('日服画面素材没标定，先干不了活。缺这些模板：')
            for item in missing:
                self.log(f'  ✗ {item}')
            raise jp_sally.SallyStop('模板没标定全，已停止')
        self.log('连接日服游戏页面…')
        # 起跑撞上启动途中（音量注意/标题页/读条）先走启动序列接续——
        # 导航路线不认这些画面，硬开会直接停车（2026-11-11 标定采集实测）
        _, screen = self._startup_screen()
        if screen in ('boot_arrow', 'boot_honmaru', 'loading'):
            self._boot_to_home()
        options = dict(stop_on_fatigue=stop_on_fatigue,
                       fatigue_threshold=fatigue_threshold,
                       injury_threshold=injury_threshold,
                       rotate_captain=rotate_captain,
                       rotate_captain_margin=rotate_captain_margin,
                       auto_equip=auto_equip,
                       repair_on_injury=repair_on_injury)
        if not auto_march:
            options.update(auto_march=False, formation_mode=formation_mode,
                           formation=formation, retreat_before_boss=retreat_before_boss)
        done = 0
        for round_no in range(1, rounds + 1):
            try:
                self._run_one(round_no, rounds, chapter, map_no, team_no,
                              party_watch, **options)
            except _CommError:
                # 通信错误页：自愈后本轮重试一次；恢复途中圈已收完
                # （瞬断回本丸）就不再重跑
                if not self._recover_error():
                    try:
                        self._run_one(round_no, rounds, chapter, map_no,
                                      team_no, party_watch, **options)
                    except _CommError:
                        raise jp_sally.SallyStop(
                            '通信错误反复出现，这一轮放弃；'
                            '请检查网络后重新开跑')
            done += 1
            self.log(f'第 {round_no}/{rounds} 圈完成')
            self.record_event('sortie.run_completed',
                              server='jp', chapter=chapter, map_no=map_no,
                              run=round_no, source='普通出阵')
        self.log(f'普通出阵收工，共跑 {done} 圈')

    def _run_one(self, round_no: int, rounds: int, chapter: int, map_no: int,
                 team_no: int, party_watch, stop_on_fatigue: bool,
                 fatigue_threshold: int, injury_threshold: str,
                 rotate_captain: bool = False, rotate_captain_margin: int = 10,
                 auto_equip: bool = False,
                 repair_on_injury: str = 'stop', auto_march: bool = True,
                 formation_mode: str = 'auto', formation: str = '逆行阵',
                 retreat_before_boss: bool = False) -> None:
        self.log(f'第 {round_no}/{rounds} 圈：前往出阵（时代{NUMERAL[chapter - 1]}'
                 f'小图{NUMERAL[map_no - 1]}）')
        if party_watch is None:
            raise jp_sally.SallyStop('缺少部队状态，已停止出阵')
        self._goto_sortie()
        self._pick_map(chapter, map_no)
        latest = self._await_party_data(party_watch, after=self._last_departure_at)
        if latest is None:
            # 起手就在出阵各屏时游戏不重拉 /sally（§66），页面内走
            # 远征画面拿 /conquest；拿不到才刷新页面兜底
            self._fetch_party_fresh(party_watch)
            self._goto_sortie()
            self._pick_map(chapter, map_no)
            latest = self._await_party_data(party_watch, after=self._last_departure_at)
        if latest is None:
            self.log('页面内拿不到队伍数据，刷新页面重拿一次…')
            self.device.reload()
            self._boot_to_home()
            self._goto_sortie()
            self._pick_map(chapter, map_no)
            latest = self._await_party_data(party_watch, after=self._last_departure_at)
        self._check_party(party_watch, team_no, latest)
        if getattr(self, 'expedition_sakura_team', None) != team_no:
            from .jp_expedition_sakura import guard_team
            guard_team(latest[1], team_no)
        latest = self._injury_gate(latest, team_no, party_watch, chapter,
                                   map_no, injury_threshold,
                                   repair_on_injury)
        if stop_on_fatigue:
            self._check_fatigue(latest, team_no, fatigue_threshold, select=True)
        if rotate_captain:
            for line in jp_formation.rotate_captain_stream(
                    self, party_watch, team_no, rotate_captain_margin):
                self.log(line)
        if auto_equip:
            for line in jp_formation.auto_equip_stream(
                    self, party_watch, team_no):
                self.log(line)
        if rotate_captain or auto_equip:
            # 两个整备流程成功收场都在部队屏，但编成页行程可能带偏
            # 选图——补一次 _pick_map 确认，再照旧选队（jp_formation
            # 模块头的集成建议）
            self._pick_map(chapter, map_no)
        departure = _Departure(self, party_watch, team_no,
                               fatigue_threshold if stop_on_fatigue else None, auto_march, injury_threshold)
        stream = departure._safe_depart_stream({}, team_no, '[日服出阵]',
                                              repair_threshold=injury_threshold)
        while True:
            try:
                line = next(stream)
            except StopIteration as result:
                ok, _ = result.value
                break
            self.log(line)
        if not ok or not departure._confirm_departure({}, verify_direct=self._entered_map):
            raise jp_sally.SallyStop('未能确认安全进入合战场，已停止')
        if auto_march:
            self._watch_march()
        else:
            outcome = jp_march.march_stream(self, party_watch, team_no,
                                            expected_team=departure.expected_team,
                                            injury_threshold=injury_threshold,
                                            expected_payload=departure.expected_payload,
                                            formation_mode=formation_mode,
                                            formation=formation,
                                            retreat_before_boss=retreat_before_boss)
            if outcome == 'retreated_before_boss':
                self.record_event('sortie.retreated_before_boss', server='jp',
                                  chapter=chapter, map_no=map_no, run=round_no)


class _CommError(Exception):
    """游戏弹了通信错误页（エラー 300018 等），可刷新自愈。"""


def run_script(config_path=None, params: dict | None = None):
    """面板脚本入口：generator[str]，复用 worker 子进程骨架。

    日志走 print（worker 捕获 stdout）；SallyStop 转成 FlowAborted，
    让面板按「安全停止」（退出码 42）收尾，而不是报「脚本崩了」。"""
    from .flow_control import FlowAborted
    del config_path  # 日服参数全走 params，不读国服配置
    params = params or {}
    try:
        normalized = {
            'chapter': int(params.get('chapter', 1)),
            'map_no': int(params.get('map_no', 1)),
            'team_no': int(params.get('team_no', 1)),
            'rounds': int(params.get('rounds', 1)),
            'stop_on_fatigue': bool(params.get('stop_on_fatigue', True)),
            'fatigue_threshold': int(params.get('fatigue_threshold', 30)),
            # 键名对齐国服合战场：伤势停止条件 light/medium/heavy
            'injury_threshold': params.get('repair_threshold', 'heavy'),
            # 键名对齐国服合战场：出阵前整备 + 手入续跑
            'rotate_captain': bool(params.get('rotate_captain', False)),
            'rotate_captain_margin': int(params.get('rotate_captain_margin', 10)),
            'auto_equip': bool(params.get('auto_equip', False)),
            'repair_on_injury': params.get('repair_on_injury') or 'stop',
            'auto_march': params.get('auto_march', True),
            'formation_mode': params.get('formation_mode', 'auto'),
            'formation': params.get('formation', '逆行阵'),
            'retreat_before_boss': params.get('retreat_before_boss', False),
        }
    except (TypeError, ValueError):
        raise ValueError('参数格式不正确')
    try:
        with jp_game_device.JpGameDevice(jp_browser.JpBrowser()) as device:
            with jp_party.PartyWatch() as watch:
                JpSortie(device, normalized).run(party_watch=watch, **normalized)
    except jp_party.PartyWatchError as exc:
        raise FlowAborted(str(exc)) from exc
    except jp_vision.TemplateNotFound as exc:
        raise FlowAborted(str(exc)) from exc
    except jp_sally.SallyStop as exc:
        raise FlowAborted(str(exc)) from exc
    yield from ()

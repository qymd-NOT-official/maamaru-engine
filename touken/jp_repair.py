# -*- coding: utf-8 -*-
"""日服手入（修复）：把指定部队的受伤成员送进手入，可用「手伝い札」秒修。

骨架版（云端骨架 → 待真机标定）：流程编排按标定后能直接填常量的方式写，
画面/常量全部走本模块顶部的 REPAIR_* 常量与 repair/ 命名空间模板，
没标定全就逐条列出缺什么然后安全停车，绝不盲点。导航/点击模式/弹窗处理/
卡死熔断全部复用 Sally 底座（jp_sally.JpNavigator），不手搓。

数据通道只走 PartyWatch 被动拦截（与账房同一红线：不注入脚本、不改请求
内容、不向服务器多发请求）；伤员名单与修复验证全部以游戏自己拉取的
/sally、/conquest 响应为准。

安全底线（在 Sally 底座之上追加的手入专属规矩）：

- 只修调用方指定部队里「数据通道认定受伤」（injury 非 None）的成员，
  只选身份唯一、画面确认是本刀的成员；独立入口沿用手入黑名单。
- 只点认得出的画面：手入位认不出、选人列表认不出、弹窗认不出 → 一律
  安全停车（SallyStop）并存证 debug。
- 手伝い札不够就如实报并停，绝不碰小判买札。
- 全模块唯一准许点击的弹窗是「身份核验过的手伝い札确认窗」（模板或
  OCR 双保险核验）；其它任何弹窗一律停。
- 札秒修经数据确认 hp 回满；慢修须回到手入室，核对本刀与剩余时间。
  验证不了就如实报
  「修复结果没能确认」，绝不假绿。
- 完事必回本丸（无论修成什么样，这是调用契约）。

调用契约（jp_sortie 集成时照此接线）：

- nav：Sally 子类实例（JpSortie）。classify 必须能分出 'repair' /
  'repair_select' 两种画面——把本模块 REPAIR_SCREENS 并入 JpSortie
  .SCREENS（照 error 屏的插法，覆盖层之后）。带 _fetch_party_fresh
  时验证阶段借远征画面重拉 /conquest；没有也能跑（验证降级为如实报）。
- watch：已启动的 PartyWatch。
- 返回值 RepairReport 区分 已确认修好 / 慢修已开工 / 没能确认；
  没能确认的成员调用方必须按「仍带伤」处理（复查 _check_party /
  _check_injury），绝不按修复数量猜测可以出阵（复刻国服
  injury_recovery 的 stop 语义）。
- 对应国服 repair_on_injury 三档：continue = 修+札秒修后复查接着跑
  （use_speedup=True）；repair_stop = 修+慢修完收工（use_speedup=
  False）；stop = 不调本模块直接收工。

【真机标定进度】（2026-11-22，本丸 Hikoki 李服 51 级账号）：

- 已标定并入库（模板均 1.0 回验、跨屏实证）：directory/repair
  （目録手入瓦）、repair/label（手入部屋标题）、repair/slot-empty
  （「未使用」黑牌，一图通吃）、repair/select-label（手入刀剣男士選択
  标题）、repair/start（灰化态）、repair/speedup（使う+复选框）；
  常量 REPAIR_SLOTS（2 槽建成 + 2 槽未增築的账号实测 2 空位）、
  SPEEDUP_COUNT_ROI（读数「30 枚」实证）。
- 已实证的结构事实：手入部屋无目録按钮只有返回箭头（common/back
  0.99+ 同源）；本丸指揮浮层没有手入入口（只有内番/演練/遠征/出陣）；
  进手入室不触发任何队伍数据拉取（验证只能借远征/出阵画面）。
- 待复核（今日账号 0 伤刀，空态推定）：选人列表卡片布局与
  SELECT_NAME_ROIS/SELECT_BTN_OFFSET、激活态 repair/start 配色、
  札确认窗真身（repair/speedup-confirm + SPEEDUP_CONFIRM_ROI）、
  慢修开工后的手入位状态。
"""
from __future__ import annotations

import json
import re
import time
import unicodedata
from typing import NamedTuple

from . import jp_ocr, jp_party, jp_sally, jp_vision, sword_db
from .device_adapter import Point
from .runtime_paths import JP_DATA_DIR, _write_json

NUMERAL = '一二三四五'

NAV_TIMEOUT = jp_sally.NAV_TIMEOUT          # 每个子步骤认画面的上限
POST_REPAIR_WAIT = 12.0                     # 修完等游戏自己重拉 /sally 的宽限（重拉时机待标定）
BLACKLIST_PATH = JP_DATA_DIR / 'state' / 'repair_blacklist.json'


def load_blacklist() -> tuple[str, ...]:
    try:
        raw = json.loads(BLACKLIST_PATH.read_text(encoding='utf-8'))
    except FileNotFoundError:
        return ()
    if not isinstance(raw, dict) or not isinstance(items := raw.get('repair_blacklist'), list):
        raise ValueError('日服手入黑名单格式错误')
    if any(not isinstance(name, str) for name in items):
        raise ValueError('日服手入黑名单格式错误')
    return tuple(name.strip() for name in items if name.strip())


def save_blacklist(items: list[str]) -> None:
    if not isinstance(items, list) or any(not isinstance(name, str) for name in items):
        raise ValueError('日服手入黑名单格式错误')
    names = list(dict.fromkeys(name.strip() for name in items if name.strip()))
    _write_json(BLACKLIST_PATH, {'repair_blacklist': names})

# 画面分类：Sally 表基础上插入手入室两条（覆盖层之后、shiki_menu 之前）。
# repair_select 必须在 repair 前面：选人面板会盖住手入室标题锚点，
# 先认 repair 会永远看不见选人界面（shiki_menu 排在 home 前的同款原因）。
REPAIR_SCREENS = (
    ('repair_select', ('repair/select-label',)),   # 点空位后的刀剑选择界面
    ('repair', ('repair/label',)),                 # 手入室本体
)
SCREENS = (jp_sally.SCREENS[:9] + REPAIR_SCREENS + jp_sally.SCREENS[9:])

# 进手入导航：本丸一律走目録大页进出阵（同 Sally 底座的路数，目录页
# 不透明、景趣影响不到）。2026-11-22 真机实证：本丸「指揮」浮层只有
# 内番/演練/遠征/出陣四个入口，没有手入——REPAIR_ROUTE 不放 shiki_menu；
# 出阵各屏接续则先回目録大页再进手入。
REPAIR_ROUTE = {
    'home': ('hit', 'home/catalog', '目录按钮'),
    'directory': ('hit', 'directory/repair', '目录手入入口'),
    'formation': ('near', 'formation/label', jp_sally.BACK_ARROW_OFFSET,
                  '编成页返回箭头'),
    'era': ('hit', 'home/catalog', '时代屏目录按钮'),
    'map': ('hit', 'home/catalog', '选图屏目录按钮'),
    'team': ('hit', 'home/catalog', '部队屏目录按钮'),
}

# 回本丸导航：手入室/手入选人屏都没有目録按钮（2026-11-22 真机实证），
# 只有左上角返回箭头（common/back，跨屏 0.99+ 同源已验）；返回箭头在
# 选人屏会先落回手入室，_navigate 下一拍再点一次即回本丸。
HOME_ROUTE = {
    'directory': ('hit', 'directory/home', '目录本丸瓦'),
    'formation': ('near', 'formation/label', jp_sally.BACK_ARROW_OFFSET,
                  '编成页返回箭头'),
    'repair': ('hit', 'common/back', '手入室返回箭头'),
    'repair_select': ('hit', 'common/back', '手入选人屏返回箭头'),
}

# ==================== 标定常量（2026-11-22 真机标定；来源帧与复核状态见【待标定清单】） ====================

# 手入位：REPAIR_SLOTS 是四个槽位的判定区（相对 repair/label 锚点中心的
# 基准空间像素 rect (dx, dy, w, h)）；槽位判空靠 SLOT_EMPTY_TEMPLATE
# （「未使用」内框）在各判定区内匹配。2026-11-22 实测：行距 147px，
# 该账号手入部屋 2 槽建成（均空）+ 2 槽未增築（匹配不上 → 不占空位数）。
REPAIR_SLOTS: tuple[tuple[int, int, int, int], ...] = (
    (-270, 94, 210, 90),
    (-270, 241, 210, 90),
    (-270, 388, 210, 90),
    (-270, 535, 210, 90),
)
SLOT_EMPTY_TEMPLATE = 'repair/slot-empty'

# 选人列表：灰色列表面板的 OCR 区（基准空间像素 rect，可多段）+ 行内点选
# 相对名字命中点的偏移。【待复核】今日无伤员，列表为空态——卡片布局、
# 行高、偏移都按空板面推定；首批伤员出现时按【待标定清单】第 3 步复核。
# 2026-12-12 日服同源实机：名字在卡片底部，右侧「選択」按钮高约 80px。
SELECT_NAME_ROIS: tuple[tuple[int, int, int, int], ...] = (
    (545, 220, 710, 615),
)
SELECT_BTN_OFFSET: tuple[int, int] | None = (1214, -34)  # 固定列 x，名字中心到按钮中心的 y 偏移

# 手伝い札：复选框模板（使う + 框）、确认窗身份核验（模板优先，缺失/未中
# 再 OCR 窗区校验词）、持有数 OCR 区（实证读数「30 枚」）。
# SPEEDUP_CONFIRM_ROI 为推断位（弹窗出现在画面中央一带）——弹窗真身
# 今日不可见（无伤员点不了開始），首批伤员时复核。
SPEEDUP_CHECKBOX_TEMPLATE = 'repair/speedup'
SPEEDUP_CONFIRM_TEMPLATE = 'repair/speedup-confirm'
SPEEDUP_CONFIRM_TEXT = '手伝い札'
SPEEDUP_CONFIRM_ROI: tuple[int, int, int, int] | None = (500, 350, 508, 280)
SPEEDUP_COUNT_ROI: tuple[int, int, int, int] | None = (1295, 545, 143, 55)

# 开工按钮（2026-11-22 裁自灰化态——无伤时它是灰的；激活态配色不同，
# 灰度相关匹配实测仍 1.0，首批伤员时裁一次激活态替换更稳）。
START_TEMPLATE = 'repair/start'

# 体检要验的模板（Sally 底座已验过的不在列）。
# repair/speedup-confirm 不在硬清单：今日实证裁不到（见上），身份核验
# 走 OCR 兜底链（SPEEDUP_CONFIRM_ROI），模板就位后自动升级为主链。
_REQUIRED_TEMPLATES = (
    'directory/repair',
    'repair/label', 'repair/slot-empty', 'repair/select-label',
    'repair/speedup', 'repair/start',
)


class RepairReport(NamedTuple):
    """repair_team_stream 的结果；三个名单全是面向玩家的显示名。"""
    team_no: int
    repaired: tuple[str, ...]          # 数据确认已修好（hp 回满/伤势消失）
    slow_running: tuple[str, ...]      # 慢修确认开工（回满要现实时间）
    unconfirmed: tuple[str, ...]       # 修复结果没能确认——按仍带伤处理，绝不假绿


def preflight() -> list[str]:
    """手入素材体检：缺的模板和没填的标定常量逐条列出（绝不静默）。"""
    missing = []
    for name in _REQUIRED_TEMPLATES:
        try:
            jp_vision.load_template(name)
        except jp_vision.TemplateNotFound as exc:
            missing.append(str(exc))
    # 札确认窗身份核验：模板与 OCR 窗区二选一即算齐（模板就位后 _is_speedup_confirm 自动先用模板）
    try:
        jp_vision.load_template(SPEEDUP_CONFIRM_TEMPLATE)
    except jp_vision.TemplateNotFound:
        if SPEEDUP_CONFIRM_ROI is None:
            missing.append(f'缺少日服模板 {SPEEDUP_CONFIRM_TEMPLATE} 且 '
                           'SPEEDUP_CONFIRM_ROI 未配置（札确认窗身份核验双链皆空）')
    if not REPAIR_SLOTS:
        missing.append('标定常量 REPAIR_SLOTS（四个手入位判定区）还没填值')
    if not SELECT_NAME_ROIS:
        missing.append('标定常量 SELECT_NAME_ROIS（选人列表名字 OCR 区）还没填值')
    if SELECT_BTN_OFFSET is None:
        missing.append('标定常量 SELECT_BTN_OFFSET（行内选择按钮偏移）还没填值')
    return missing


def repair_team_stream(nav, watch, team_no: int,
                       use_speedup: bool = True, *, blacklist: tuple[str, ...] | None = None) -> RepairReport:
    """把部队 team_no 里数据通道认定受伤的成员逐振送进手入并验证结果。

    nav：Sally 子类实例（JpSortie，classify 需认识 repair/repair_select）；
    watch：已启动的 PartyWatch。日志经 nav.log 输出。
    返回 RepairReport；任何安全停车抛 SallyStop（文案面向玩家）。
    """
    if team_no not in jp_sally.TEAM_TAB_OFFSETS:
        raise ValueError('部队番号应在 1-5 之间')
    if watch is None:
        raise ValueError('手入必须有队伍数据通道（PartyWatch）才能验伤与验证')
    if blacklist is None:
        try:
            blacklist = load_blacklist()
        except (OSError, ValueError) as exc:
            raise jp_sally.SallyStop('未能读取日服手入黑名单，已停止') from exc

    missing = preflight()
    if missing:
        nav.log('日服手入素材没标定，先干不了活。缺这些：')
        for item in missing:
            nav.log(f'  ✗ {item}')
        raise jp_sally.SallyStop('手入素材没标定全，已停止')

    # ---- 1. 新鲜队伍数据 → 伤员名单 ----
    latest = nav._await_party_data(watch)
    if latest is None:
        fetch_fresh = getattr(nav, '_fetch_party_fresh', None)
        if fetch_fresh is not None:
            nav.log('起手没有队伍数据，先去拿一次…')
            latest = fetch_fresh(watch)
    if latest is None:
        raise jp_sally.SallyStop(
            '拿不到队伍数据，没法确认谁受了伤，已停止；请刷新游戏页面后重试')
    captured_at, payload = latest
    status = jp_party.party_status(payload, team_no)
    if status is None:
        raise jp_sally.SallyStop(
            f'没能读出部队{NUMERAL[team_no - 1]}的编制，已停止；请人工查看游戏')
    if status != 1:
        raise jp_sally.SallyStop(
            f'部队{NUMERAL[team_no - 1]}不在本丸待命（可能在远征或出阵中），'
            '手入够不着，已停止')
    snapshot = jp_party.build_team_snapshot(payload, team_no, now=captured_at)
    if snapshot is None or not snapshot.injury_known:
        raise jp_sally.SallyStop(
            f'没能确认部队{NUMERAL[team_no - 1]}的成员状态，已停止；请人工查看游戏')
    hurt = [m for m in snapshot.members if m.injury is not None]
    if not hurt:
        nav.log(f'部队{NUMERAL[team_no - 1]}没有受伤的成员，不用修')
        return RepairReport(team_no=team_no, repaired=(), slow_running=(),
                            unconfirmed=())
    protected = set(blacklist)
    for entry in blacklist:
        if found := sword_db.find_by_name(entry, fuzzy=False):
            protected.update((found[1]['name'], found[1].get('name_zh') or found[1]['name']))
    allowed = []
    for member in hurt:
        if member.name and any(entry in member.name for entry in protected):
            nav.log(f'跳过手入黑名单里的{member.name}')
        else:
            allowed.append(member)
    hurt = allowed
    if not hurt:
        return RepairReport(team_no=team_no, repaired=(), slow_running=(), unconfirmed=())
    _verify_identities(hurt, payload)
    nav.log('待修：' + '、'.join(
        f'{_label(m)}（{m.injury}）' for m in hurt))

    # ---- 2. 导航到手入室 ----
    nav._navigate(REPAIR_ROUTE, frozenset({'repair'}), '前往手入')

    # ---- 3. 逐振修（只修名单内的伤员，绝不顺手点别人） ----
    since = time.time()                    # 验证只认这个时刻之后到的数据包
    started: dict[str, str] = {}           # serial_id → 显示名（已送进手入）
    missed: dict[str, str] = {}
    record = getattr(nav, 'record_event', None)
    try:
        for index, member in enumerate(hurt):
            if use_speedup or index == 0:
                free = _count_free_slots(nav)
                if free <= 0:
                    raise jp_sally.SallyStop(
                        '手入位全满了，已停止；请等正在修的刀出炉，或手动腾出空位')
                if not use_speedup and free < len(hurt):
                    raise jp_sally.SallyStop(
                        f'空的手入位只有 {free} 个，装不下 {len(hurt)} 把伤刀，'
                        '又不能秒修腾位，已停止；请先手动安排（只修指定成员，'
                        '绝不挑人修一半）')
            begun = _repair_one_member(nav, member, use_speedup,
                                       len(hurt) - index)
            if not begun:
                # 选人列表里没找到这振：可能已被手动修好。跳过，最后以
                # 数据验证为准（验伤复核交给调用方，不在这里下结论）。
                missed[member.serial_id] = _label(member)
                continue
            started[member.serial_id] = _label(member)
            if record:
                record('repair.queued', server='jp', serial_id=member.serial_id,
                       name=_label(member), team_no=team_no,
                       injury=member.injury, speedup=use_speedup)
                if use_speedup:
                    # 札是我们亲手勾的、确认窗身份核过才点的 はい，-1 是确定事实
                    record('resource.change', resource='手伝い札', delta=-1,
                           source='repair.speedup', attribution='confirmed')
    except jp_sally.SallyStop as exc:
        if started:
            done = '、'.join(started.values())
            raise jp_sally.SallyStop(
                f'{exc}（这轮已经送进手入的：{done}，结果请以游戏画面为准）'
            ) from exc
        raise

    # ---- 4. 回本丸 + 数据验证（绝不假绿） ----
    return _verify_repairs(nav, watch, team_no, started, use_speedup, since, missed=missed)


def _label(member) -> str:
    return member.name or f'#{member.serial_id}'


def _count_free_slots(nav) -> int:
    return len(_free_slots(nav, nav.device.screenshot(force=True)))


def _free_slots(nav, image) -> list[Point]:
    """从确认过的手入室取已建成且未使用的位置。"""
    normalized = jp_vision.normalize_frame(image)
    anchor = jp_vision.match(normalized,
                             jp_vision.load_template('repair/label'),
                             name='repair/label')
    if anchor is None:
        nav._save_debug(image)
        raise jp_sally.SallyStop(
            '手入室画面没认出来，槽位数不了，已停止（截图已存到 debug）')
    fw, fh = normalized.size
    ax, ay = anchor.nx * fw, anchor.ny * fh
    free = []
    for dx, dy, w, h in REPAIR_SLOTS:
        roi = ((ax + dx) / fw, (ay + dy) / fh, w / fw, h / fh)
        if hit := jp_vision.match(normalized, jp_vision.load_template(SLOT_EMPTY_TEMPLATE), roi=roi):
            free.append(Point(round(hit.nx * fw), round(hit.ny * fh)))
    return free


def _repair_one_member(nav, member, use_speedup: bool, tickets_needed: int) -> bool:
    """把一振伤刀送进手入；返回 True=已开工，False=列表里没找到（跳过）。

    任何认不出的画面/弹窗 → SallyStop。只点名单内这一振，绝不顺手点别人。
    """
    label = _label(member)
    nav.log(f'送 {label}（{member.injury}）进手入…')
    image = nav.device.screenshot(force=True)
    free = _free_slots(nav, image)
    if not free:
        raise jp_sally.SallyStop('没有空闲的手入位')
    nav.device.click(free[0])
    nav._wait(frozenset({'repair_select'}), NAV_TIMEOUT,
              frozenset({'repair', 'loading', 'unknown'}), '打开手入选人页')
    image = nav.device.screenshot(force=True)
    row_btn = _locate_member_row(nav, member, image)
    if row_btn is None:
        nav.log(f'选人列表里没找到 {label}，可能已被手动修好；跳过这振，'
                '最后以数据验证为准')
        nav._click_hit('common/back', '返回手入室', image=image)
        nav._wait(frozenset({'repair'}), NAV_TIMEOUT,
                  frozenset({'repair_select', 'loading', 'unknown'}), '返回手入室')
        return False
    nav.device.click(row_btn)
    time.sleep(0.8)
    _await_select_detail(nav, label)
    detail = nav.device.screenshot(force=True)
    _verify_selected_sword(nav, detail, member)
    if not use_speedup:
        checkbox = detail.crop((1311, 343, 1334, 366)).convert('L')
        low, high = checkbox.getextrema()
        if not jp_vision.find(detail, SPEEDUP_CHECKBOX_TEMPLATE) or high - low > 24:
            raise jp_sally.SallyStop('未确认手伝い札处于未勾选状态，已停止')

    if use_speedup:
        tickets = _read_speedup_count(nav)
        if tickets is not None:
            if tickets < tickets_needed:
                raise jp_sally.SallyStop(
                    f'手伝い札只剩 {tickets} 张，修不完剩下的 {tickets_needed} '
                    '把伤刀，已停止；请补充手伝い札或手动处理（绝不碰小判买札）')
            nav.log(f'手伝い札还剩 {tickets} 张')
        image = nav.device.screenshot(force=True)
        box = jp_vision.find(image, SPEEDUP_CHECKBOX_TEMPLATE)
        if box is None:
            nav._save_debug(image)
            raise jp_sally.SallyStop(
                f'手伝い札的勾选框没认出来，已停止（截图已存到 debug）；'
                f'{label} 还没开工，请人工查看游戏')
        w, h = jp_vision.normalize_frame(image).size
        nav.device.click(Point(int(box.nx * w), int(box.ny * h)))
        time.sleep(0.5)

    _click_start(nav, label, use_speedup)
    if not use_speedup:
        image = nav.device.screenshot(force=True)
        if not _repair_slot_started(image, free[0], member):
            nav._save_debug(image)
            raise jp_sally.SallyStop(f'{label}开工后没能确认手入位里的名字和倒计时，请查看游戏')
    return True


def _member_names(member):
    label = _label(member)
    return {label} | {info['name'] for info in sword_db.all_swords().values()
                      if info.get('name_zh') == label}


def _verify_identities(hurt, payload):
    # 手入可见的是名字和生存。用完整刀帐排除同名同血量，不按列表顺序或经验猜。
    roster = jp_party._sword_map(payload)
    raw = payload.get('sword') or {}
    if not isinstance(raw, dict) or len(roster) != len(raw.get('sword', raw)):
        raise jp_sally.SallyStop('手入名单不完整，无法核对同名刀剑')
    for member in hurt:
        if not member.name:
            raise jp_sally.SallyStop('无法确认伤员名字，已停止手入')
        for serial, row in roster.items():
            if serial == member.serial_id or jp_party._sword_name(row.get('sword_id')) != member.name:
                continue
            hp, maximum = row.get('hp'), row.get('hp_max')
            if (type(hp) is not int or type(maximum) is not int or maximum <= 0 or not 0 <= hp <= maximum
                    or (hp, maximum) == (member.hp, member.hp_max)):
                raise jp_sally.SallyStop(f'{member.name}有同名刀剑无法按生存区分，已停止手入')


def _health_matches(words, member):
    values = [pair for word in words for pair in re.findall(
        r'([0-9]+)/([0-9]+)', ''.join(unicodedata.normalize('NFKC', word).split()))]
    return values == [(str(member.hp), str(member.hp_max))]


def _verify_selected_sword(nav, image, member):
    label = _label(member)
    words = [text.strip() for text, _ in jp_ocr.read(image.crop((197, 263, 494, 416)), min_score=.8)]
    if not _member_names(member).intersection(words) or not _health_matches(words, member):
        nav._save_debug(image)
        raise jp_sally.SallyStop(f'未能在左侧确认选中的是{label}，已停止')


def _repair_slot_started(image, slot, member):
    # 2026-12-12 一期一振普通手入运行帧。两块区域相对空位中心逐行平移。
    y = slot.y
    names = jp_ocr.read(image.crop((165, y - 55, 360, y - 9)), min_score=.8)
    timer = jp_ocr.read(image.crop((700, y - 17, 995, y + 53)), min_score=.8)
    digits = [int(text) for text, _ in timer if re.fullmatch(r'[0-9]{2,3}', text)]
    return (any(text.strip() in _member_names(member) for text, _ in names)
            and len(digits) == 3 and any(digits))


def _back_from_room(nav, screen):
    for source, target in (('repair_select', 'repair'), ('repair', 'home')):
        if screen == source:
            nav._click_hit('common/back', '手入返回箭头')
            screen = nav._wait(frozenset({target}), NAV_TIMEOUT,
                               frozenset({source, 'unknown', 'loading'}), '离开手入')


def _locate_member_row(nav, member, image) -> Point | None:
    """选人列表里定位成员行的「選択」按钮；找不到该行返回 None。

    名称、生存与该行「選択」都匹配才落点。
    """
    if not member.name:
        raise jp_sally.SallyStop(
            f'#{member.serial_id} 在刀剑字典里认不出名字，没法在列表里定位，'
            '已停止；请人工查看游戏')
    if not SELECT_NAME_ROIS or SELECT_BTN_OFFSET is None:
        raise jp_sally.SallyStop(
            '选人列表还没标定（见 jp_repair【待标定清单】），已停止')
    normalized = jp_vision.normalize_frame(image)
    fw, fh = normalized.size
    buttons = []
    for x, y, w, h in SELECT_NAME_ROIS:
        crop = normalized.crop((x, y, min(fw, x + w), min(fh, y + h)))
        tokens = jp_ocr.read_tokens(crop)
        names = _member_names(member)
        hits = [(cx + x, cy + y) for text, score, cx, cy in tokens
                if score >= .8 and text.strip() in names]
        for _, name_y in hits:
            button_x = SELECT_BTN_OFFSET[0]
            button_y = round(name_y) + SELECT_BTN_OFFSET[1]
            button = jp_ocr.read(normalized.crop((button_x - 32, button_y - 38,
                                                 button_x + 32, button_y + 36)), min_score=.8)
            health = jp_ocr.read(normalized.crop((981, button_y - 3, 1115, button_y + 24)), min_score=.8)
            if (''.join(text for text, _ in button) == '選択'
                    and _health_matches([text for text, _ in health], member)):
                buttons.append(Point(button_x, button_y))
    if len(buttons) > 1:
        raise jp_sally.SallyStop('画面上有多个同名同生存候选，停止手入')
    return buttons[0] if buttons else None


def _await_select_detail(nav, label: str) -> None:
    """等选人详情出现（手入開始按钮可见）；弹窗/陌生画面即停。"""
    deadline = time.monotonic() + NAV_TIMEOUT
    while time.monotonic() < deadline:
        image = nav.device.screenshot(force=True)
        screen = nav.classify(image)
        if screen in ('dialog', 'confirm', 'automarch_dialog'):
            nav._save_debug(image)
            raise jp_sally.SallyStop(
                f'给{label}选人时出现了确认弹窗，已停止；'
                f'请人工查看游戏（截图已存到 debug）')
        if screen not in ('repair', 'repair_select', 'loading'):
            nav._save_debug(image)
            raise jp_sally.SallyStop(
                f'给{label}选人时遇到了不认识的画面，已停止（截图已存到 debug）')
        if jp_vision.find(image, START_TEMPLATE):
            return
        time.sleep(nav.poll)
    nav._save_debug(nav.device.screenshot(force=True))
    raise jp_sally.SallyStop(
        f'给{label}的选人界面没打开（手入開始按钮一直没出现），已停止')


def _click_start(nav, label: str, use_speedup: bool) -> None:
    image = nav.device.screenshot(force=True)
    start = jp_vision.find(image, START_TEMPLATE)
    if start is None:
        nav._save_debug(image)
        raise jp_sally.SallyStop(
            f'手入開始按钮没认出来，已停止（截图已存到 debug）；'
            f'{label} 还没开工，请人工查看游戏')
    w, h = jp_vision.normalize_frame(image).size
    nav.device.click(Point(int(start.nx * w), int(start.ny * h)))
    if use_speedup:
        _await_speedup_confirm(nav, label)
    else:
        _await_back_to_room(nav, label)


def _await_speedup_confirm(nav, label: str) -> None:
    """等手伝い札确认窗并点 はい（身份核验过的唯一准许点击的弹窗）。

    上下文收敛：刚勾札点了手入開始，唯一预期的弹窗就是札确认。但弹窗
    身份必须过 _is_speedup_confirm 核验（模板/OCR 双保险），核验不过
    一律按陌生弹窗停——绝不盲点同意。若短窗内根本没出现弹窗就回到了
    手入室（与预期不符），记日志放行，交给数据验证裁决（玩家优先，
    以现实为准，不靠预期卡死）。
    """
    deadline = time.monotonic() + NAV_TIMEOUT
    confirm_clicks = 0          # はい 可能被画布重绘吞掉（江户城实测），限次补点
    while time.monotonic() < deadline:
        image = nav.device.screenshot(force=True)
        screen = nav.classify(image)
        if screen in ('confirm', 'dialog'):
            if not _is_speedup_confirm(nav, image):
                nav._save_debug(image)
                raise jp_sally.SallyStop(
                    f'给{label}秒修时出现了认不出的弹窗，已停止；'
                    f'请人工查看游戏（截图已存到 debug）')
            if confirm_clicks < 3:
                confirm_clicks += 1
                yes_tpl = 'dialog/accept' if screen == 'confirm' else 'dialog/yes'
                nav._click_hit(yes_tpl, '手伝い札确认（はい）', image=image)
        elif screen in ('repair', 'repair_select'):
            if confirm_clicks:
                return
            nav.log(f'{label} 秒修没有等到确认窗就回了手入室（与预期不符）；'
                    '不猜结果，交给数据验证')
            return
        elif screen == 'loading':
            pass
        else:
            nav._save_debug(image)
            raise jp_sally.SallyStop(
                f'给{label}秒修时遇到了不认识的画面，已停止（截图已存到 debug）')
        time.sleep(nav.poll)
    nav._save_debug(nav.device.screenshot(force=True))
    raise jp_sally.SallyStop(f'给{label}秒修的确认窗一直没出现，已停止')


def _await_back_to_room(nav, label: str) -> None:
    """慢修开工后等回手入室。

    保守策略：开工后预期直接回手入室，见到任何弹窗一律停（日服慢修开工
    有无确认窗待标定，若有预期窗照 _depart 的注释在此加白名单）。
    """
    deadline = time.monotonic() + NAV_TIMEOUT
    while time.monotonic() < deadline:
        image = nav.device.screenshot(force=True)
        screen = nav.classify(image)
        if screen == 'repair':
            return
        if screen in ('dialog', 'confirm', 'automarch_dialog'):
            nav._save_debug(image)
            raise jp_sally.SallyStop(
                f'给{label}开工慢修时出现了确认弹窗，已停止；'
                f'请人工查看游戏（截图已存到 debug）')
        if screen not in ('repair_select', 'loading', 'unknown'):
            nav._save_debug(image)
            raise jp_sally.SallyStop(
                f'给{label}开工慢修时遇到了不认识的画面，已停止'
                f'（截图已存到 debug）')
        time.sleep(nav.poll)
    nav._save_debug(nav.device.screenshot(force=True))
    raise jp_sally.SallyStop(f'给{label}开工慢修后没能回到手入室，已停止')


def _is_speedup_confirm(nav, image) -> bool:
    """核验弹窗确实是手伝い札确认窗（绝不盲点同意）。

    优先 repair/speedup-confirm 模板；模板缺失/未中时 OCR 窗区找
    「手伝い札」校验词。两条都不可用 → 返回 False（宁可停，不可猜）。
    """
    try:
        if jp_vision.find(image, SPEEDUP_CONFIRM_TEMPLATE, threshold=0.8):
            return True
    except jp_vision.TemplateNotFound:
        pass
    if SPEEDUP_CONFIRM_ROI is not None:
        from . import cn_ocr, jp_ocr
        normalized = jp_vision.normalize_frame(image)
        fw, fh = normalized.size
        x, y, w, h = SPEEDUP_CONFIRM_ROI
        crop = normalized.crop((x, y, min(fw, x + w), min(fh, y + h)))
        tokens = jp_ocr.read_tokens(crop)
        return any(cn_ocr.text_matches(text, SPEEDUP_CONFIRM_TEXT, 'contains')
                   for text, _score, _cx, _cy in tokens)
    return False


def _read_speedup_count(nav) -> int | None:
    """读手伝い札持有数（OCR）；读不到返回 None（绝不猜）。"""
    if SPEEDUP_COUNT_ROI is None:
        return None
    from . import jp_ocr
    normalized = jp_vision.normalize_frame(nav.device.screenshot(force=True))
    fw, fh = normalized.size
    x, y, w, h = SPEEDUP_COUNT_ROI
    crop = normalized.crop((x, y, min(fw, x + w), min(fh, y + h)))
    for text, _score, _cx, _cy in jp_ocr.read_tokens(crop):
        m = re.search(r'\d+', text)
        if m:
            return int(m.group(0))
    return None


def _await_data_since(nav, watch, since: float, timeout: float):
    """等一份 since 时刻之后才到的队伍数据；宽限内没有返回 None。"""
    deadline = time.monotonic() + timeout
    while True:
        latest = watch.latest()
        if (latest and latest[0] > since
                and 0 <= time.time() - latest[0] <= jp_sally.PARTY_DATA_MAX_AGE):
            return latest
        if time.monotonic() >= deadline:
            return None
        time.sleep(nav.poll)


def _verify_repairs(nav, watch, team_no: int, started: dict[str, str],
                    use_speedup: bool, since: float, *, missed=None) -> RepairReport:
    """回本丸 → 拉修后的队伍数据 → 逐振裁决。验证不了如实报，绝不假绿。"""
    # 契约：完事必回本丸（验证导航的落点就是本丸）。
    go_home = getattr(nav, '_go_home', None)
    if go_home:
        go_home()
    else:
        nav._navigate(HOME_ROUTE, frozenset({'home'}), '修复后回本丸')
    needs_data = use_speedup or bool(missed)
    latest = _await_data_since(nav, watch, since, POST_REPAIR_WAIT) if needs_data else None
    if needs_data and latest is None:
        fetch_fresh = getattr(nav, '_fetch_party_fresh', None)
        if fetch_fresh is not None:
            nav.log('等不到修后的队伍数据，去远征画面拉一次来验证…')
            latest = fetch_fresh(watch)
    if latest is not None and latest[0] <= since:
        latest = None            # 拿到的是修复前的旧包，不算数

    repaired: list[str] = []
    slow_running = [] if use_speedup else list(started.values())
    unconfirmed: list[str] = []
    if needs_data and latest is None:
        if use_speedup:
            unconfirmed.extend(started.values())
        unconfirmed.extend((missed or {}).values())
    elif latest is not None:
        captured_at, payload = latest
        snapshot = jp_party.build_team_snapshot(payload, team_no,
                                                now=captured_at)
        still_hurt = {m.serial_id: m.injury for m in snapshot.members} if snapshot else {}
        unconfirmed.extend(name for serial, name in (missed or {}).items()
                           if serial not in still_hurt or still_hurt[serial] is not None)
        for serial, name in (started.items() if use_speedup else ()):
            member = next((m for m in snapshot.members
                           if m.serial_id == serial), None) if snapshot else None
            if member is None:
                unconfirmed.append(f'{name}（修后名单都对不上）')
                continue
            if member.injury is None and member.hp == member.hp_max:
                repaired.append(name)
            else:
                unconfirmed.append(name)
    if repaired:
        nav.log('✅ 确认已修好：' + '、'.join(repaired))
    if slow_running:
        nav.log('🩹 已送进普通手入：' + '、'.join(slow_running))
    if unconfirmed:
        nav.log('⚠ 修复结果没能确认（按仍带伤处理）：' + '、'.join(unconfirmed))

    record = getattr(nav, 'record_event', None)
    if record:
        record('repair.team_result', server='jp', team_no=team_no,
               use_speedup=use_speedup, repaired=len(repaired),
               slow_running=len(slow_running), unconfirmed=len(unconfirmed))
    return RepairReport(team_no=team_no, repaired=tuple(repaired),
                        slow_running=tuple(slow_running),
                        unconfirmed=tuple(unconfirmed))


def run_script(config_path=None, params=None):
    """单跑手入只进行慢修，沿用面板的手入黑名单。"""
    from .flow_control import FlowAborted
    from . import jp_browser, jp_game_device, jp_sortie

    try:
        team_no = int((params or {}).get('team_no', 2))
        if team_no not in jp_sally.TEAM_TAB_OFFSETS:
            raise ValueError
    except (TypeError, ValueError) as exc:
        raise FlowAborted('部队番号应在 1 到 5 之间') from exc
    try:
        with jp_game_device.JpGameDevice(jp_browser.JpBrowser()) as device, jp_party.PartyWatch() as watch:
            nav = jp_sortie.JpSortie(device)
            _, scene = nav._startup_screen()
            if scene == 'error_full':
                device.reload()
            if scene in ('error_full', 'boot_arrow', 'boot_honmaru', 'loading'):
                nav._boot_to_home()
            report = repair_team_stream(nav, watch, team_no, use_speedup=False)
            if report.unconfirmed:
                raise jp_sally.SallyStop('未确认这些刀已进入手入：' + '、'.join(report.unconfirmed))
    except (jp_sally.SallyStop, jp_vision.TemplateNotFound, jp_party.PartyWatchError,
            jp_browser.BrowserError, TimeoutError) as exc:
        raise FlowAborted(str(exc)) from exc
    yield from ()


# ==================== 【待标定清单】 ====================
#
# 【已标定·2026-11-22 真机】（截图同源铁律遵守：全部裁自 JpBrowser
# 实跑帧 JP_DATA_DIR/debug/frames/rcal-*.png，1508x1088 基准空间）
#   模板（resource/base/image/jp/repair/ 与 directory/repair.png）：
#     repair/label          ← rcal-05 手入部屋标题（score 1.0）
#     repair/slot-empty     ← rcal-05「未使用」黑牌（一图通吃已验）
#     repair/select-label   ← rcal-06 手入刀剣男士選択标题（1.0）
#     repair/start          ← rcal-06 灰化态按钮（1.0；激活态待复核）
#     repair/speedup        ← rcal-06 使う+复选框（1.0）
#     directory/repair      ← rcal-02 目録手入瓦（1.0）
#   常量：REPAIR_SLOTS 四槽判定区（锚点相对量，2 建成 + 2 未增築实证）、
#         SPEEDUP_COUNT_ROI（读数「30 枚」实证）
#   结构实证：手入部屋无目録只有返回箭头（HOME_ROUTE 用 common/back）；
#         指揮浮层没有手入入口（REPAIR_ROUTE 无 shiki_menu 支线）；
#         进手入室不触发 /sally//conquest（验证必借远征/出阵画面）。
#
# 【待复核·首批伤员时一局定音】（今日 0 伤刀只能空态标定）：
#   1. 选人列表：真实卡片布局/行高/点选偏移 → 复核 SELECT_NAME_ROIS、
#      SELECT_BTN_OFFSET；同名刀剑按姓名和生存核对。
#   2. repair/start：裁一次激活态替换灰化态模板（灰度匹配跨态 1.0 已验，
#      但激活态更稳）；顺带看列表排序规则（按伤势？按入手？）。
#   3. 札确认窗：勾使う → 手入開始 → 弹窗采帧（窗文案、按钮对、归属
#      confirm 还是 dialog）→ 裁 repair/speedup-confirm、校
#      SPEEDUP_CONFIRM_ROI；点「いいえ」取消（不烧札）即可。
#   4. 慢修开工有无确认窗（决定 _await_back_to_room 保守停车加不加
#      白名单）；开工后画面变化（槽位变 repairing 态 → slot-empty
#      之外的占用态模板）。
#
# 标定工具：debug/jp_repair_cal.py（snap/watch/repair/slot/shiki/back/
# home 子命令；帧存 JP_DATA_DIR/debug/frames/rcal-*.png）。

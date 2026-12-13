# -*- coding: utf-8 -*-
"""日服手动行军（march_stream）：不委托自动行军，脚本自己一格一格走地图。

「日服合战场」（jp-sortie）auto_march=False 时的行军引擎。日服浏览器版
（基准空间 1508x1088）的真机画面模型（2026-11-22 时代一函館标定）：

- field（march/advance 锚「行軍」大六边形）= 战后决策屏：右侧小地图
  （王点距离判定数据源）+ 三枚六边形按钮（部隊を回復 / 本丸へ帰城=撤退 /
  行軍=推进）。点行軍进下一节点。
- 战斗： battlefield 背景 + 右上「陣形選択 自動/手動」开关（游戏记忆，
  跨战斗/出阵持久）+「戦闘速度」。自動=游戏自己选阵形直接开打；手動=
  先出陣形選択屏（红色横幅标题 + 敌阵形情报 + 六张阵形卡，卡上带
  有利/不利标记）等玩家点。点阵形卡【单击即开战】（无二次确认）。
- result（battle/result）= 戦闘結果：点台词区安全角翻页（通常两三下）。
- mapview（map/label）= 节点间行军动画，只等不点。
- 蓝色樱花转场 / 新刀立绘亮相：自动翻篇的过渡帧，等几秒自己走。
- story = 掉落剧情（ADV 工具条），帮点翻页。
- home = 收圈。

宿主接线（标定后由 jp_sortie._run_one 调用）：

    if auto_march:
        ...（现有委托路径不动）...
    else:
        outcome = jp_march.march_stream(self, watch, team_no,
                                        formation_mode=..., formation=...,
                                        retreat_before_boss=...,
                                        expected_team=departure.expected_team,
                                        expected_payload=departure.expected_payload)

安全底线（与 jp_sally / jp_sortie 同口径）：

- 任何确认弹窗一律停——重伤警告就是弹窗，绝不点「继续行军」。
- 每步画面认不出就停（截图存 debug）；已知会自动翻篇的过渡帧除外
  （蓝色转场/立绘亮相，宽限内等它自己走，超时照样停）。
- 王点前撤退只在「下一脚就是王点」判定明确成立时才撤；小地图读不出
  照常行军不乱撤（硬安全线）。判据见 _boss_ahead。
- 推进前核对战后全员伤势，编制不符或重伤时停止。没有新数据时，
  连续两帧逐位核对身份、等级、生存和血条，伤势未达所选停止条件才推进。
"""
from __future__ import annotations

import re
import time

from . import jp_ocr, jp_party, jp_sally, jp_vision, sword_db, team_state, youzu_log
from .device_adapter import Point

# 六个阵形按钮模板（formation/xxx 命名空间）。键是面板参数用的中文阵名
# （与国服合战场对齐），值取自日服陣形選択屏竖排名牌（2026-11-22 标定）。
# 注意日服六阵是 魚鱗陣/鶴翼陣/雁行陣/横隊陣/方陣/逆行陣（方陣非縱隊）。
FORMATION_TEMPLATES = {
    '鱼鳞阵': 'formation/gyorin',
    '鹤翼阵': 'formation/kakuyoku',
    '雁行阵': 'formation/gankou',
    '横队阵': 'formation/otai',
    '方阵': 'formation/houjin',
    '逆行阵': 'formation/gyakko',
}

# 阵形选择屏：红色横幅标题（陣形選択）。
FORMATION_SCREEN_TEMPLATE = 'formation/picker-title'
# 「陣形選択 自動/手動」开关的两种状态（战斗画面右上，跨战斗持久）。
FORMATION_TOGGLE_AUTO = 'battle/formation-auto'
FORMATION_TOGGLE_MANUAL = 'battle/formation-manual'
# 「有利」蓝牌：陣形選択屏上标在有利阵形卡的左缘；auto 模式的选取目标。
ADVANTAGE_TEMPLATE = 'battle/advantage'
# 王点前撤退两件套：field 屏「本丸へ帰城」按钮 + 返程确认弹窗本体。
RETREAT_BUTTON_TEMPLATE = 'march/retreat'
RETREAT_CONFIRM_TEMPLATE = 'dialog/retreat-confirm'

# 陣形卡：名牌在卡右缘，卡中心 = 名牌中心向左 CARD_CENTER_DX 基准像素
# （名牌命中 (0.308/0.588/0.867, 行 0.297/0.506)，卡中心实测偏移 -162px）。
CARD_CENTER_DX = -162
# 「有利」牌在卡左缘，卡中心 = 牌中心向右 ADVANTAGE_CENTER_DX 基准像素
# （逆行陣卡实测 +139）。
ADVANTAGE_CENTER_DX = 139

# 手动行军开场的核心体检项（Sally 底座已验过的不重复；撤退两件套只在
# retreat_before_boss=True 时才要求；battle/result-next 不存在——结算
# 屏点台词区安全角即可翻页，真机已验证）。
_CORE_TEMPLATES = ((FORMATION_SCREEN_TEMPLATE,)
                   + tuple(FORMATION_TEMPLATES.values())
                   + (FORMATION_TOGGLE_AUTO, FORMATION_TOGGLE_MANUAL,
                      ADVANTAGE_TEMPLATE))
_RETREAT_TEMPLATES = (RETREAT_BUTTON_TEMPLATE, RETREAT_CONFIRM_TEMPLATE)

MARCH_BEATS = 450          # 一轮手动行军的拍数硬上限（另有 MARCH_TIMEOUT 兜底）
UNKNOWN_GRACE = 25.0       # 陌生画面宽限：过渡帧（蓝色转场/立绘）会自己走，超时停

# 行军途中只等不点的放行画面（result/field/阵形屏/战斗开关屏有专门分支）。
MARCH_PASSABLE = frozenset({'loading', 'battle', 'mapview', 'team'})

# 日服「陣」与国服「阵」的写法差异 + 别名，一律归一到面板用的中文阵名。
_FORMATION_ALIASES = {
    '魚鱗阵': '鱼鳞阵',
    '鶴翼阵': '鹤翼阵',
    '雁行阵': '雁行阵',
    '横隊阵': '横队阵',
    '方陣': '方阵',
    '縦隊阵': '纵队阵',   # 国服若传来纵队阵，日服没有——校验时会拒
    '縱隊阵': '纵队阵',
    '逆行阵': '逆行阵',
}

# field 屏右上角小地图区域（基准空间像素，2026-11-22 标定；两处实跑帧
# 位置一致）。_boss_ahead 的数据源：蓝框内是干净的节点拓扑图。
MINIMAP_ROI = (935, 188, 1448, 490)


def _formation_name(name: str) -> str:
    """阵形名归一：补「阵」字、日服汉字转简体别名；认不出的原名返回。"""
    value = str(name or '逆行阵').strip().replace('陣', '阵')
    if not value.endswith('阵'):
        value += '阵'
    return _FORMATION_ALIASES.get(value, value)


def check_templates(retreat_before_boss: bool = False) -> list[str]:
    """手动行军还缺的模板清单（宿主 preflight 应把这份并进体检表）。

    缺哪件列哪件，绝不静默；march_stream 开场再自检一次，双保险。"""
    wanted = _CORE_TEMPLATES + (
        _RETREAT_TEMPLATES if retreat_before_boss else ())
    missing = []
    for name in wanted:
        try:
            jp_vision.load_template(name)
        except jp_vision.TemplateNotFound as exc:
            missing.append(str(exc))
    return missing


def _find_optional(image, name: str):
    """模板缺失或未命中都返回 None（可选素材探测用）。"""
    try:
        return jp_vision.find(image, name)
    except jp_vision.TemplateNotFound:
        return None


def _is_formation_screen(image) -> bool:
    """认战斗前的陣形選択屏（红色横幅标题）。"""
    # 实跑帧里战斗和结算也有同色横幅（约 0.89），必须再认出一张阵形卡。
    title = _find_optional(image, FORMATION_SCREEN_TEMPLATE)
    return bool(title and title.score >= 0.93 and any(
        _find_optional(image, name) for name in FORMATION_TEMPLATES.values()))


def _toggle_state(image) -> str | None:
    """战斗画面右上「陣形選択」开关状态：'auto' / 'manual' / None。"""
    # 同源帧中两张开关模板都会命中，需比较分数；太接近则不操作。
    auto = _find_optional(image, FORMATION_TOGGLE_AUTO)
    manual = _find_optional(image, FORMATION_TOGGLE_MANUAL)
    if auto and (not manual or auto.score - manual.score > 0.015):
        return 'auto'
    if manual and (not auto or manual.score - auto.score > 0.015):
        return 'manual'
    return None


def _boss_ahead(image) -> bool:
    """「下一脚就是王点」判定——王点前撤退的决策原语。

    照 touken/map_read.py 的思路读 field 屏右上角小地图（真机已证干净
    可读），但判据收敛为「旗子所在节点与王点之间有一条不被第三节点
    压线的直连黑边」：

    - 认王点：红色盘（最大红斑）；认旗子：白色小幡（紧凑竖块，旗下有节点）。
    - 黑边得分：两点间线段法线横带扫纯黑线芯（弧线也能咬住），
      要求得分 ≥0.7 且最大连空 ≤3。
    - 边上躺规则（防误判，沿用国服血泪）：线段 20px 内有第三节点，
      说明中间还隔着一脚，不算「下一脚就是王点」。
    - 任何一环认不出（cv2/numpy 缺失、颜色盘不对、找不到旗/王点）
      一律返回 False——「不乱撤」比「撤晚了」安全得多。
    """
    try:
        import numpy as np
    except ImportError:  # pragma: no cover - 取决于运行环境
        return False
    try:
        x0, y0, x1, y1 = MINIMAP_ROI
        sub = np.asarray(image.convert('RGB').crop((x0, y0, x1, y1))).astype(int)
        h, w = sub.shape[:2]
        if h < 60 or w < 60:
            return False
        r, g, b = sub[:, :, 0], sub[:, :, 1], sub[:, :, 2]
        # 内缩 8px 避开蓝色地图边框
        r[:, :8] = r[:, -8:] = 255
        g[:, :8] = g[:, -8:] = 255
        b[:, :8] = b[:, -8:] = 255
        r[:8, :] = r[-8:, :] = 255
        g[:8, :] = g[-8:, :] = 255
        b[:8, :] = b[-8:, :] = 255

        import cv2
        boss_mask = ((r > 140) & (g < 90) & (b < 90)).astype('uint8')
        nodes = _blobs(boss_mask, min_area=40)          # [(x,y,area), ...]
        if not nodes:
            return False
        boss = max(nodes, key=lambda n: n[2])           # 王点=最大红斑
        # 紫点（行进节点）：面积卡紧凑范围，城堡红顶已由 min_area 滤掉
        purple = [n for n in _blobs(
            ((b > 120) & (r > 55) & (r < 150) & (g < 100)).astype('uint8'),
            min_area=25) if 20 <= n[2] <= 600]
        if not purple:
            return False
        nodes += purple
        # 白旗：紧凑白块，正下方 6-30px 骑着一个紫点（骑点最近者为准，
        # 城堡白件下方是红顶/灰底，过不了这关）
        white_mask = ((r > 180) & (g > 170) & (b > 140)
                      & ((sub.max(2) - sub.min(2)) < 90)).astype('uint8')
        flag = None
        for fx, fy, fa in _blobs(white_mask, min_area=25):
            if not (25 <= fa <= 400):
                continue
            riders = [ny - fy for nx, ny, _ in purple
                      if abs(nx - fx) <= 22 and 6 <= ny - fy <= 30]
            if riders and (flag is None or min(riders) < flag[3]):
                flag = (fx, fy, fa, min(riders))
        if flag is None:
            return False
        flag = flag[:3]
        dark = (sub.sum(2) < 180)
        score, max_gap = _edge_scan(dark, flag, boss)
        if score < 0.7 or max_gap > 3:
            return False
        # 边上躺：线段中段 20px 内有第三节点 → 中间隔一脚，不撤
        # （端部 margin 内不算——旗下节点就骑在端点上）
        x1, y1 = flag[0], flag[1]
        x2, y2 = boss[0], boss[1]
        dx, dy = x2 - x1, y2 - y1
        seg_len = float(dx * dx + dy * dy) ** 0.5
        for nx, ny, _a in nodes:
            if (nx, ny) in ((boss[0], boss[1]), (flag[0], flag[1])):
                continue
            t = ((nx - x1) * dx + (ny - y1) * dy) / (seg_len * seg_len)
            if not (0.18 <= t <= 0.82):
                continue
            if _point_seg_dist(nx, ny, flag, boss) < 20:
                return False
        return True
    except Exception:
        return False


def _blobs(mask, min_area=8):
    """连通块中心+面积列表。"""
    import cv2
    n, _, stats, cent = cv2.connectedComponentsWithStats(mask, 8)
    out = []
    for i in range(1, n):
        if stats[i, 4] >= min_area:
            out.append((float(cent[i][0]), float(cent[i][1]),
                        int(stats[i, 4])))
    return out


def _edge_scan(dark, p1, p2, samples=28, margin=26, band=16):
    """两点间黑线得分与最大连空（法线横带扫线芯，弧线也咬得住）。"""
    x1, y1 = p1[0], p1[1]
    x2, y2 = p2[0], p2[1]
    dx, dy = x2 - x1, y2 - y1
    length = float(dx * dx + dy * dy) ** 0.5
    if length < margin * 2 + 8:
        return 0.0, 99
    nx, ny = -dy / length, dx / length
    hits = total = 0
    max_gap = gap = 0
    for t in [i / (samples - 1) for i in range(samples)]:
        if min(t, 1 - t) * length < margin:
            continue
        xa, ya = x1 + dx * t, y1 + dy * t
        hit = False
        for off in range(-band, band + 1, 2):
            x = int(round(xa + nx * off))
            y = int(round(ya + ny * off))
            if 0 <= x < dark.shape[1] and 0 <= y < dark.shape[0] and dark[y, x]:
                hit = True
                break
        total += 1
        if hit:
            hits += 1
            gap = 0
        else:
            gap += 1
            max_gap = max(max_gap, gap)
    return (hits / total if total else 0.0), max_gap


def _point_seg_dist(px, py, p1, p2) -> float:
    x1, y1 = p1[0], p1[1]
    x2, y2 = p2[0], p2[1]
    dx, dy = x2 - x1, y2 - y1
    length2 = dx * dx + dy * dy
    if length2 <= 0:
        return float('inf')
    t = max(0.0, min(1.0, ((px - x1) * dx + (py - y1) * dy) / length2))
    return ((px - (x1 + dx * t)) ** 2 + (py - (y1 + dy * t)) ** 2) ** 0.5


def _team_snapshot(latest, team_no):
    """异常记录、缺失成员及无效生存值都不能作为推进依据。"""
    if not latest:
        return None
    try:
        captured_at, payload = latest
        if not isinstance(payload, dict):
            return None
        return jp_party.build_team_snapshot(payload, team_no, now=captured_at)
    except (ValueError, TypeError, OverflowError):
        return None


def _check_advance(watch, team_no, expected_team, since, *, injury_threshold='light'):
    """新数据有冲突就停。无本次结算数据时，必须另从画面核对生存。"""
    latest = watch.latest() if watch is not None else None
    if latest is None:
        return False
    snapshot = _team_snapshot(latest, team_no)
    if snapshot is None or not snapshot.injury_known:
        raise jp_sally.SallyStop('未能确认战后全员伤势，已停止行军，请人工查看游戏')
    now = time.time()
    if snapshot.observed_at > now:
        raise jp_sally.SallyStop('战后伤势时间异常，已停止行军')
    if (expected_team is None or expected_team.team_no != team_no or
            {(m.slot, m.serial_id) for m in expected_team.members} !=
            {(m.slot, m.serial_id) for m in snapshot.members}):
        raise jp_sally.SallyStop('战后编制与出阵成员无法核对，已停止行军')
    heavy = [m for m in snapshot.members if m.injury == '重伤']
    if heavy:
        names = '、'.join(m.name or f'#{m.serial_id}' for m in heavy)
        raise jp_sally.SallyStop(f'{names}现在是重伤，已停止行军，请先手入或换人')
    for member in snapshot.members:
        if member.injury and team_state.injury_reaches_threshold(member.injury, injury_threshold):
            raise jp_sally.SallyStop(f'{member.name or member.serial_id}已{member.injury}，按伤势条件停止行军')
    if snapshot.observed_at <= expected_team.observed_at:
        return False
    if jp_party.party_status(latest[1], team_no) != 3:
        raise jp_sally.SallyStop('未确认当前部队正在出阵，已停止行军')
    if (since is None or snapshot.observed_at <= since or
            now - snapshot.observed_at > jp_sally.PARTY_DATA_MAX_AGE):
        return False
    return True


def _field_rows(image, team_no, expected_team, expected_payload, *, battle_levels=None,
                injury_threshold='light', readings_seen=None):
    """日服 1508 宽行军决策页。逐行比对部队、等级、生存、姓名和整条生存槽。"""
    import numpy as np

    if not expected_team or expected_team.team_no != team_no or not expected_payload:
        return False
    image = jp_vision.normalize_frame(image).convert('RGB')
    if image.width != 1508 or image.height < 820:
        return False
    records = jp_party._sword_map(expected_payload)
    members = {m.slot: m for m in expected_team.members}
    areas, expected, bars = [], [], {}
    # 同源运行帧 march-cal/run1、run2 的 0001-field，按实际行距逐行对齐。
    for slot in range(1, 7):
        y = round((slot - 1) * 102.2)
        member = members.get(slot)
        if member is None:
            # 未编入的位置不能多出一张白底状态卡。
            if (np.asarray(image.crop((480, 214+y, 651, 304+y))) > 235).all(2).mean() > .5:
                return False
            continue
        record = records.get(member.serial_id, {})
        level = record.get('level')
        sword_id = record.get('sword_id')
        info = sword_db.find_game_sword(sword_id) if type(sword_id) is int else None
        if (type(level) is not int or level < 1 or not info or not info[1].get('name')
                or not member.hp_max or not member.hp):
            return False
        bar = np.asarray(image.crop((392, 270+y, 471, 273+y)))
        bars[len(expected)+2] = (bar, member)
        expected.extend(['一二三四五'[team_no-1], str(level),
                         f'{member.hp_max}/{member.hp_max}', info[1]['name']])
        for left, top, right, bottom in ((99, 216, 128, 248), (576, 215, 629, 238),
                                          (534, 260, 630, 282), (132, 276, 371, 305)):
            area = image.crop((left, y+top, right, y+bottom))
            areas.append(np.asarray(area.resize((area.width*3, area.height*3))))
    # 每块只有一行，直接批量识别，不通过检测框猜行号。
    readings, _ = jp_ocr._get_engine().text_rec(areas)
    if len(readings) != len(expected):
        return False
    for i, ((text, score), target) in enumerate(zip(readings, expected)):
        if not score >= .93:
            return False
        # 只有见过本次结算才允许升级。两帧必须读到相同等级，不能降级。
        if i % 4 == 1 and battle_levels is not None:
            if (not text.isascii() or not text.isdigit() or len(text) > 3
                    or text.startswith('0') or int(text) < int(target)
                    or battle_levels.setdefault(i, text) != text):
                return False
        elif i in bars:
            bar, member = bars[i]
            match = re.fullmatch(r'([1-9][0-9]*)/([1-9][0-9]*)', text)
            if not match or int(match[2]) != member.hp_max:
                return False
            hp = int(match[1])
            if hp > member.hp or (readings_seen is not None and readings_seen.setdefault(i, hp) != hp):
                return False
            injury = youzu_log.injury_tier(hp, member.hp_max)
            if injury and team_state.injury_reaches_threshold(injury, injury_threshold):
                return False
            # 满血仍要求全绿；掉血时核对剩余长度，边缘留两个像素给取整和抗锯齿。
            green = (bar[:, :, 0] < 125) & (bar[:, :, 1] >= 165) & (bar[:, :, 2] < 100)
            if hp == member.hp_max:
                if not green.all():
                    return False
            else:
                width = round(bar.shape[1] * hp / member.hp_max)
                fill = green | ((bar[:, :, 0] > 180) & (bar[:, :, 1] > 150) & (bar[:, :, 2] < 100))
                if not fill[:, :width-2].all() or fill[:, width+2:].any() or fill.all():
                    return False
        elif text != target:
            return False
    return True


def _verify_field(nav, image, watch, team_no, expected_team, expected_payload, since,
                  injury_threshold='light'):
    if _check_advance(watch, team_no, expected_team, since, injury_threshold=injury_threshold):
        return image
    error = '战后伤势尚未更新，画面未能确认全员符合伤势条件，已停止行军'
    if not expected_payload:
        raise jp_sally.SallyStop(error)
    readings_seen = {}
    battle_levels = {} if since is not None else None
    for index in range(2):
        if index:
            time.sleep(.4)
            image = nav.device.screenshot(force=True)
            if nav.classify(image) != 'field':
                raise jp_sally.SallyStop('行军画面已变化，已停止行军')
        try:
            verified = _field_rows(image, team_no, expected_team, expected_payload,
                                   battle_levels=battle_levels, injury_threshold=injury_threshold,
                                   readings_seen=readings_seen)
        except (RuntimeError, ValueError, TypeError, ImportError, AttributeError) as exc:
            raise jp_sally.SallyStop(error) from exc
        if not verified:
            raise jp_sally.SallyStop(error)
    # OCR 期间若有更新，再检查一次，不能用画面掩盖伤势或换人。
    _check_advance(watch, team_no, expected_team, since, injury_threshold=injury_threshold)
    nav.log('连续两次核对出阵成员、等级和生存，未达到伤势停止条件')
    return image


def _click_match(nav, image, hit, dx: int = 0, dy: int = 0) -> None:
    """点当前帧上模板命中位置（+基准像素偏移）。用侦测那一帧点，
    跨帧重取可能撞上开战动画，点击落空还算好的，点穿就是盲点。"""
    w, h = jp_vision.normalize_frame(image).size
    nav.device.click(Point(int(hit.nx * w) + dx, int(hit.ny * h) + dy))


def _pick_formation(nav, image, formation_mode: str, fallback: str) -> None:
    """在已确认的陣形選択屏上把阵形点掉（单击即开战）。

    auto 模式优先点带「有利」蓝牌的阵形卡（游戏自己标好了有利阵形，
    不需要认敌阵）；认不出有利牌就落兜底阵形。认不出卡/点不动就停。"""
    if formation_mode == 'auto':
        adv = _find_optional(image, ADVANTAGE_TEMPLATE)
        if adv:
            nav.log('认到「有利」阵形标记，点它')
            _click_match(nav, image, adv, dx=ADVANTAGE_CENTER_DX)
            return
        nav.log('这局没标有利阵形，落兜底阵形')
    plate = _find_optional(image, FORMATION_TEMPLATES[fallback])
    if not plate:
        nav._save_debug(image)
        raise jp_sally.SallyStop(
            f'阵形选择屏上没认出「{fallback}」的按钮，已停止；'
            '请人工查看游戏（截图已存到 debug）')
    nav.log(f'点「{fallback}」阵形')
    _click_match(nav, image, plate, dx=CARD_CENTER_DX)


def _retreat_home(nav) -> None:
    """field 屏主动撤退回本丸（王点前撤退的执行端）。

    只点认得出的东西：本丸へ帰城按钮（march/retreat）→ 返程确认弹窗
    必须认出 dialog/retreat-confirm 本体才点确认，认不出就停——绝不
    盲点同意，绝不点穿成「继续行军」。重伤警告也是弹窗：它若弹出来，
    确认弹窗本体认不出来，照样停。"""
    image = nav.device.screenshot(force=True)
    hit = _find_optional(image, RETREAT_BUTTON_TEMPLATE)
    if not hit:
        nav._save_debug(image)
        raise jp_sally.SallyStop(
            '想按约定在王点前撤退，但认不出帰城按钮，已停止；'
            '请人工查看游戏（截图已存到 debug）')
    _click_match(nav, image, hit)
    nav.log('已点本丸へ帰城，等返程确认弹窗…')
    deadline = time.monotonic() + jp_sally.NAV_TIMEOUT
    last = (None, None)
    last_change = time.monotonic()
    unknown_since: float | None = None
    while time.monotonic() < deadline:
        image = nav.device.screenshot(force=True)
        screen = nav.classify(image)
        if screen == 'home':
            nav.log('已回本丸')
            return
        if screen == 'unknown':
            # 返程路上会穿过蓝色转场/立绘帧：宽限内等它自己走
            if _classify_unknown(nav, image) == 'transition':
                unknown_since = None
                time.sleep(nav.poll)
                continue
            now = time.monotonic()
            if unknown_since is None:
                unknown_since = now
            elif now - unknown_since > UNKNOWN_GRACE:
                nav._save_debug(image)
                raise jp_sally.SallyStop(
                    '撤退时遇到了不认识的画面，已停止（截图已存到 debug）')
            time.sleep(nav.poll)
            continue
        unknown_since = None
        if screen in ('dialog', 'confirm'):
            if _find_optional(image, RETREAT_CONFIRM_TEMPLATE) is None:
                nav._save_debug(image)
                raise jp_sally.SallyStop(
                    '撤退时弹了确认窗，但认不出窗的内容，已停止；'
                    '请人工查看游戏（截图已存到 debug）')
            nav._click_hit('dialog/accept', '返程确认', image=image)
        elif screen not in jp_sally.MARCH_PASSABLE:
            nav._save_debug(image)
            raise jp_sally.SallyStop(
                '撤退途中遇到了不认识的画面，已停止（截图已存到 debug）')
        digest = jp_sally._digest(image)
        if (screen, digest) != last:
            last = (screen, digest)
            last_change = time.monotonic()
        elif screen != 'battle' and \
                time.monotonic() - last_change > nav.stuck_seconds:
            nav._save_debug(image)
            raise jp_sally.SallyStop(
                '撤退时画面长时间没有变化，已停止；请人工查看游戏')
        time.sleep(nav.poll)
    nav._save_debug(nav.device.screenshot(force=True))
    raise jp_sally.SallyStop('撤退后迟迟没有回本丸，已停止；请人工查看游戏')


def march_stream(nav, watch, team_no: int, formation_mode: str = 'manual',
                 formation: str = '逆行阵',
                 retreat_before_boss: bool = False, *, expected_team=None,
                 expected_payload=None, injury_threshold='light') -> str:
    """手动行军主循环：进入地图后逐格推进，回本丸收工。

    Args:
        nav: JpSortie（Sally 子类）实例——提供 device/classify/log/
            _click_hit/_tap_story/_save_debug 等底座设施；本模块只编排
            不碰浏览器。
        watch: PartyWatch 队伍数据通道，无新数据时须两帧确认生存。
        injury_threshold: 与出发前使用相同的伤势停止条件。
        expected_team: 出阵时的成员快照，用于核对全员身份。
        expected_payload: 出阵时的成员详情，提供等级和姓名。
        team_no: 部队编号（1-5），查队伍数据用。
        formation_mode: 'manual' 点固定阵形；'auto' 优先点游戏标的
            「有利」阵形，没标就落兜底。
        formation: 兜底/固定阵形名（鱼鳞阵/鹤翼阵/雁行阵/横队阵/方阵/
            逆行阵，日服汉字别名自动归一；纵队阵日服没有，会拒绝）。
        retreat_before_boss: 王点前撤退（_boss_ahead 判「下一脚就是
            王点」才撤，读不出小地图不乱撤）。

    Returns:
        'completed' —— 打完一圈回本丸；
        'retreated_before_boss' —— 王点前按约定撤回（练级打法）。

    Raises:
        jp_sally.SallyStop: 弹窗/认不出画面/卡死/超时/素材缺——安全停车。
        jp_sortie._CommError: 通信错误页，交宿主自愈后本轮重试。

    一圈的记账（sortie.loop_started / completed / retreated_before_boss 等）
    由宿主负责，本模块只打日志、返回结局词。
    """
    if team_no not in jp_sally.TEAM_TAB_OFFSETS:
        raise ValueError('部队番号应在 1-5 之间')
    if formation_mode not in ('manual', 'auto'):
        raise ValueError('阵形模式应是 manual 或 auto')
    fallback = _formation_name(formation)
    if fallback not in FORMATION_TEMPLATES:
        raise ValueError(f'不认识「{formation}」这个阵形（日服六阵：'
                         '鱼鳞阵/鹤翼阵/雁行阵/横队阵/方阵/逆行阵）')
    missing = check_templates(retreat_before_boss)
    if missing:
        nav.log('手动行军的画面素材没标定，先干不了活。缺这些模板：')
        for item in missing:
            nav.log(f'  ✗ {item}')
        raise jp_sally.SallyStop('模板没标定全，已停止')
    nav.log('手动行军开始（不委托自动行军，我一步一步走）')
    result_since = None
    initial_field = True
    deadline = time.monotonic() + jp_sally.MARCH_TIMEOUT
    last = (None, None)          # (screen, digest)
    last_change = time.monotonic()
    last_beat = 0.0
    story_taps = 0
    unknown_since: float | None = None
    for _ in range(MARCH_BEATS):
        if time.monotonic() >= deadline:
            break
        image = nav.device.screenshot(force=True)
        screen = nav.classify(image)
        if screen == 'unknown':
            screen = _classify_unknown(nav, image)
        if screen != 'unknown':
            unknown_since = None
        if screen in ('battle', 'battle_toggle', 'formation_pick'):
            initial_field = False
            result_since = None
        if screen == 'home':
            nav.log('已回本丸，这一圈走完啦')
            return 'completed'
        if screen in ('dialog', 'confirm', 'automarch_dialog'):
            nav._save_debug(image)
            raise jp_sally.SallyStop(
                '手动行军途中出现了确认弹窗（可能是重伤警告），已停止；'
                '请人工查看游戏（截图已存到 debug）')
        if screen in ('error', 'error_full'):
            # 与宿主同款通信错误：交给 jp_sortie 的自愈链刷新重跑本轮。
            from .jp_sortie import _CommError
            raise _CommError()
        if screen == 'story':
            story_taps += 1
            if story_taps > jp_sally.STORY_TAP_LIMIT:
                nav._save_debug(image)
                raise jp_sally.SallyStop(
                    '剧情画面点了很多下都翻不完，已停止；'
                    '请人工查看游戏（截图已存到 debug）')
            nav._tap_story(story_taps)
            last = (None, None)
            last_change = time.monotonic()
            unknown_since = None
            time.sleep(nav.poll)
            continue
        if screen == 'notice':
            nav.log('公告栏开着，点掉继续')
            nav._click_hit('notice/close', '公告栏关闭', image=image)
            time.sleep(nav.poll)
            continue
        if screen == 'formation_pick':
            _pick_formation(nav, image, formation_mode, fallback)
            unknown_since = None
            time.sleep(nav.poll)
            continue
        if screen == 'battle_toggle':
            # 战斗画面（右上陣形選択开关可见）：拨成想要的模式。
            # 开关游戏记忆、跨战斗持久——auto 运行撞上手动档会卡住等
            # 人选阵，必须拨回自动；manual 运行撞自动档就拨手动出阵形屏。
            state = _toggle_state(image)
            wanted = 'manual' if formation_mode == 'manual' else 'auto'
            if state and state != wanted:
                nav.log(f'阵形开关现在是「{state}」，拨成「{wanted}」')
                tmpl = (FORMATION_TOGGLE_AUTO if state == 'auto'
                        else FORMATION_TOGGLE_MANUAL)
                hit = _find_optional(image, tmpl)
                if hit is None:
                    nav._save_debug(image)
                    raise jp_sally.SallyStop(
                        '阵形开关的当前状态没认出来，已停止（截图已存 debug）')
                _click_match(nav, image, hit)
            time.sleep(nav.poll)
            continue
        if screen == 'result':
            if result_since is None:
                result_since = time.time()
            # 戦闘結果：点台词区安全角翻页（真机验证有效）
            w, h = image.size
            nav.device.click(Point(int(w * 0.85), int(h * 0.66)))
            time.sleep(1.0)
            continue
        if screen == 'field':
            if retreat_before_boss and _boss_ahead(image):
                nav.log('🏳️ 小地图看明白了：下一脚就是王点，按约定撤退回本丸')
                _retreat_home(nav)
                return 'retreated_before_boss'
            # 首次进图可能直接到决策屏。推进后不能连点上一次的残留帧。
            try:
                if result_since is None and not (initial_field and expected_payload):
                    raise jp_sally.SallyStop('未确认本次战斗结算，已停止行军')
                image = _verify_field(nav, image, watch, team_no, expected_team,
                                      expected_payload, result_since, injury_threshold)
            except jp_sally.SallyStop:
                nav._save_debug(image)
                raise
            result_since = None
            initial_field = False
            nav.log('点「行軍」继续推进')
            nav._click_hit('march/advance', '行軍按钮', image=image)
            time.sleep(nav.poll)
            continue
        if screen == 'unknown':
            # 真陌生画面：给过渡帧（立绘亮相等）宽限等它自己走，超时停
            now = time.monotonic()
            if unknown_since is None:
                unknown_since = now
            elif now - unknown_since > UNKNOWN_GRACE:
                nav._save_debug(image)
                raise jp_sally.SallyStop(
                    '手动行军遇到了不认识的画面，已停止（截图已存到 debug）')
            time.sleep(nav.poll)
            continue
        if screen not in MARCH_PASSABLE and screen != 'transition':
            nav._save_debug(image)
            raise jp_sally.SallyStop(
                '手动行军途中遇到了不认识的画面，已停止（截图已存到 debug）')
        digest = jp_sally._digest(image)
        if (screen, digest) != last:
            last = (screen, digest)
            last_change = time.monotonic()
        elif screen != 'battle' and \
                time.monotonic() - last_change > nav.stuck_seconds:
            nav._save_debug(image)
            raise jp_sally.SallyStop(
                '画面长时间没有变化，可能行军停住了，已停止；请人工查看游戏')
        if time.monotonic() - last_beat > 30:
            nav.log('仍在行军…')
            last_beat = time.monotonic()
        time.sleep(nav.poll)
    nav._save_debug(nav.device.screenshot(force=True))
    raise jp_sally.SallyStop('手动行军超过 25 分钟仍未回本丸，已停止；请人工查看游戏')


def _classify_unknown(nav, image) -> str:
    """细分陌生画面：过渡转场/陣形屏/战斗开关屏/立绘亮相。

    陣形屏必须排在开关前面判——陣形選擇屏右上常驻「陣形選択 手動」
    开关，先认开关会把阵形屏误判成战斗画面傻等。认不出的真陌生画面
    返回 'unknown'，由主循环给 UNKNOWN_GRACE 宽限（立绘亮相这类自动
    翻篇帧等它自己走），超时安全停车。"""
    if _is_blue_transition(image):
        return 'transition'
    if _is_formation_screen(image):
        return 'formation_pick'
    if _toggle_state(image) is not None:
        return 'battle_toggle'
    return 'unknown'


def _is_blue_transition(image) -> bool:
    """蓝色樱花转场：亮蓝底占多半幅，只等不点。"""
    try:
        import numpy as np
        small = image.convert('RGB').resize((64, 48))
        a = np.asarray(small).astype(int)
        blue = ((a[:, :, 2] > 150) & (a[:, :, 2] - a[:, :, 0] > 60)).mean()
        return bool(blue > 0.5)
    except Exception:
        return False


# ==================== 【标定记录】（2026-11-22 时代一函館真机） ====================
# 已标定素材（resource/base/image/jp/，全部 JpBrowser 实跑帧裁剪）：
#   formation/picker-title.png   陣形選択屏红色横幅标题
#   formation/gyorin.png         魚鱗陣 竖排名牌（陣形選択屏卡右缘）
#   formation/kakuyoku.png       鶴翼陣；formation/gankou.png 雁行陣
#   formation/otai.png           横隊陣；formation/houjin.png 方陣
#   formation/gyakko.png         逆行陣
#   battle/formation-auto.png    「陣形選択 自動」开关（自动档，战斗画面右上）
#   battle/formation-manual.png  「陣形選択 手動」开关（手动档）
#   battle/advantage.png         「有利」蓝牌（陣形選択屏，卡在左缘）
#   march/retreat.png            「本丸へ帰城」六边形按钮（field 屏右侧）
#   dialog/automarch-cancel.png  自动行军弹窗「依頼しない」（取消委托用，
#                                归 jp_sortie 的撤委托路径，真机已验证）
# 真机语义结论：
#   点阵形卡 = 单击即开战（无二次确认）；陣形選択开关游戏记忆、跨战斗
#   持久；结算屏点台词区安全角可翻页（无需专用按钮模板）；战斗在自动阵
#   +×2 速下数秒结束；蓝色樱花转场与新刀立绘亮相自动翻篇。
# 王点前撤退：小地图（field 屏右上 MINIMAP_ROI）节点拓扑干净可读，
#   _boss_ahead 用「旗点直连王点 + 边上躺绞杀」判定，真机验证见标定清单。
# 仍待办：
#   dialog/retreat-confirm.png —— 帰城确认弹窗本体（真机首撤时补裁）；
#   其他时代/夜战图小地图填色待第二梯队标定（认不出时 _boss_ahead
#   返回 False 照常行军，安全）。

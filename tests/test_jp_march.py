# -*- coding: utf-8 -*-
"""日服手动行军（jp_march）：fake device 帧序列驱动整个状态机。

真机标定（2026-11-22 时代一函館）后的画面模型：field 决策屏（行軍/帰城/
小地图）→ 战斗开关屏（陣形選択 自動/手動）→ 陣形選択屏（单击即开战）→
战斗动画 → 戦闘結果（点安全角翻页）→ 蓝色转场/立绘亮相自动翻篇 → home。
测试全部用脚本化 classify + 假模板匹配驱动，不走真设备。
"""
import itertools
import time

import pytest
from PIL import Image

from touken import jp_march, jp_sally, jp_sortie, jp_vision
from touken.device_adapter import Point

BASE_W, BASE_H = 1508, 1088


class FakeDevice:
    """screenshot 返回真实 PIL 纯色帧：normalize_frame/_digest 都能跑，
    classify 由测试脚本接管（内容无所谓）。"""

    base_size = (BASE_W, BASE_H)

    def __init__(self):
        self.clicks = []
        self.frames = 0

    def screenshot(self, force=False):
        self.frames += 1
        return Image.new('RGB', (BASE_W, BASE_H), (32, 64, 96))

    def click(self, point):
        self.clicks.append(point)
        return True


def make_host():
    logs, debugs = [], []
    host = jp_sortie.JpSortie(FakeDevice(), {}, log=logs.append,
                              save_debug=debugs.append)
    return host, logs, debugs


@pytest.fixture(autouse=True)
def no_sleep(monkeypatch):
    monkeypatch.setattr(jp_march.time, 'sleep', lambda *_: None)


@pytest.fixture(autouse=True)
def lock_base(monkeypatch):
    """测试隔离目录里没有 vision.json，锁基准到 1508x1088（生产值），
    让 fake 帧的归一化是恒等变换，点击坐标断言才稳定。"""
    monkeypatch.setattr(jp_vision, 'base_size', lambda: (BASE_W, BASE_H))


@pytest.fixture
def templates_ready(monkeypatch):
    """流程测试默认素材齐全（自检单独有测试覆盖缺料停车）。"""
    monkeypatch.setattr(jp_march, 'check_templates', lambda *_: [])


# ==================== 工具 ====================

def _scripted(host, screens):
    """classify 按脚本应答，答完定格最后一个（通常是 home 收尾）。"""
    answers = itertools.chain(screens, itertools.repeat(screens[-1]))
    host.classify = lambda image: next(answers)


def _record_hits(host):
    calls = []
    host._click_hit = lambda template, what, image=None: calls.append(
        ('hit', template))
    host._click_near = lambda anchor, offset, what, image=None: calls.append(
        ('near', anchor, offset))
    return calls


def _hit(nx=0.5, ny=0.5, name='fake'):
    return jp_vision.Match(name=name, score=0.95, nx=nx, ny=ny,
                           nw=0.1, nh=0.05)


def _fake_find(monkeypatch, table, calls):
    """按名字派发假匹配：table 值 = Match / None / 'raise'（TemplateNotFound）。"""

    def _find(frame, name, **kwargs):
        calls.append(name)
        verdict = table.get(name)
        if verdict == 'raise':
            raise jp_vision.TemplateNotFound(
                f'缺少日服模板 {name}，请先完成画面标定')
        return verdict

    monkeypatch.setattr(jp_vision, 'find', _find)


class FakeWatch:
    """party_watch 桩：latest() 每次现算捕获时间，方便控制新/旧。"""

    def __init__(self, payload, age=0.0):
        self._payload = payload
        self._age = age

    def latest(self):
        return (time.time() - self._age, self._payload)


def _expected(team_no=1):
    return jp_march.jp_party.build_team_snapshot(_injury_payload(40, team_no=team_no), team_no)


def _injury_payload(hp, hp_max=40, team_no=1):
    """合成 /sally 响应；sword_id 3 = 三日月宗近（文案要点名）。"""
    return {
        'party': {str(team_no): {'status': 3, 'slot': {
            '1': {'serial_id': 101}}}},
        'sword': {'101': {'serial_id': 101, 'sword_id': 3,
                          'hp': hp, 'hp_max': hp_max, 'fatigue': 80}},
    }


# ==================== 参数校验 / 素材自检 ====================

def test_march_stream_validates_params_before_touching_device(templates_ready):
    host, logs, debugs = make_host()
    with pytest.raises(ValueError):
        jp_march.march_stream(host, None, 1, formation_mode='weird')
    with pytest.raises(ValueError):
        jp_march.march_stream(host, None, 1, formation='就不存在')
    with pytest.raises(ValueError):
        jp_march.march_stream(host, None, 9)
    with pytest.raises(ValueError, match='纵队阵'):
        # 日服六阵没有纵队（方陣），国服旧参数必须拒
        jp_march.march_stream(host, None, 1, formation='纵队阵')
    # 日服汉字别名归一
    assert jp_march._formation_name('鶴翼陣') == '鹤翼阵'
    assert jp_march._formation_name('方陣') == '方阵'
    assert jp_march._formation_name('逆行') == '逆行阵'
    assert host.device.frames == 0 and host.device.clicks == []


def test_check_templates_lists_everything_missing(monkeypatch):
    def _boom(name):
        raise jp_vision.TemplateNotFound(f'{name}（模拟缺失）')
    monkeypatch.setattr(jp_vision, 'load_template', _boom)
    missing = jp_march.check_templates()
    assert len(missing) == len(jp_march._CORE_TEMPLATES)
    assert len(jp_march.check_templates(retreat_before_boss=True)) == \
        len(jp_march._CORE_TEMPLATES) + len(jp_march._RETREAT_TEMPLATES)


def test_core_templates_calibrated_on_disk():
    # 真机标定的核心素材确实在资源目录里（retreat-confirm 待采，除外）
    assert jp_march.check_templates() == []


def test_march_stream_lists_missing_templates_and_stops(monkeypatch):
    host, logs, debugs = make_host()
    monkeypatch.setattr(jp_march, 'check_templates',
                        lambda *_: ['缺少日服模板 fake/x'])
    with pytest.raises(jp_sally.SallyStop, match='模板没标定全'):
        jp_march.march_stream(host, None, 1)
    text = '\n'.join(logs)
    assert 'fake/x' in text
    assert host.device.frames == 0      # 素材不全一个像素都不许点
    assert host.device.clicks == []


# ==================== 行军主循环（真机语义） ====================

def _walk_screens():
    """一局典型行军：战斗开关屏（已手动）→ 阵形屏 → 转场 → 结算 →
    决策屏（点行軍）→ 第二场 → 决策屏 → home。"""
    return ['battle_toggle', 'formation_pick', 'transition', 'result',
            'field', 'battle_toggle', 'formation_pick', 'result',
            'field', 'home']


def test_march_walks_to_boss_and_completes(monkeypatch, templates_ready):
    host, logs, debugs = make_host()
    _scripted(host, _walk_screens())
    hits = _record_hits(host)
    finds = []
    _fake_find(monkeypatch, {
        'formation/gyakko': _hit(nx=0.867, ny=0.506),   # 逆行阵名牌
    }, finds)
    monkeypatch.setattr(jp_march, '_toggle_state', lambda image: 'manual')
    monkeypatch.setattr(jp_march, '_boss_ahead', lambda image: False)
    monkeypatch.setattr(jp_march, '_is_blue_transition', lambda image: True)
    outcome = jp_march.march_stream(host, FakeWatch(_injury_payload(40, team_no=2)), 2,
                                    expected_team=_expected(2),
                                    formation_mode='manual',
                                    formation='逆行阵')
    assert outcome == 'completed'
    # 决策屏点行軍×2；阵形开关已是手动不拨；结算走安全角不走 _click_hit
    assert hits == [('hit', 'march/advance')] * 2
    # 阵形卡点击 = 名牌中心 + 左偏 CARD_CENTER_DX
    plate_x, plate_y = int(0.867 * BASE_W), int(0.506 * BASE_H)
    assert host.device.clicks[0] == Point(plate_x + jp_march.CARD_CENTER_DX,
                                          plate_y)
    assert '已回本丸' in '\n'.join(logs)
    assert debugs == []


def test_march_battle_toggle_switched_when_mismatched(monkeypatch,
                                                     templates_ready):
    # manual 模式撞上自动档：点击当前自动档开关，之后阵形屏来了
    host, logs, _ = make_host()
    _scripted(host, ['battle_toggle', 'formation_pick', 'home'])
    hits = _record_hits(host)
    finds = []
    _fake_find(monkeypatch, {
        'battle/formation-auto': _hit(nx=0.68, ny=0.106),
        'formation/gyakko': _hit(nx=0.867, ny=0.506),
    }, finds)
    monkeypatch.setattr(jp_march, '_toggle_state', lambda image: 'auto')
    monkeypatch.setattr(jp_march, '_boss_ahead', lambda image: False)
    jp_march.march_stream(host, None, 2, formation_mode='manual',
                          formation='逆行阵')
    assert 'battle/formation-auto' in finds
    tx, ty = int(0.68 * BASE_W), int(0.106 * BASE_H)
    assert Point(tx, ty) in host.device.clicks   # 开关被点
    assert '拨成「manual」' in '\n'.join(logs)


def test_march_formation_manual_picks_param_card(monkeypatch, templates_ready):
    host, _, _ = make_host()
    _scripted(host, ['formation_pick', 'home'])
    _record_hits(host)
    finds = []
    _fake_find(monkeypatch, {'formation/kakuyoku': _hit(nx=0.308, ny=0.506)},
               finds)
    jp_march.march_stream(host, None, 2, formation='鹤翼阵')
    assert 'formation/kakuyoku' in finds
    plate_x, plate_y = int(0.308 * BASE_W), int(0.506 * BASE_H)
    assert host.device.clicks == [Point(plate_x + jp_march.CARD_CENTER_DX,
                                        plate_y)]


def test_march_formation_auto_clicks_advantage(monkeypatch, templates_ready):
    # auto 模式：优先点游戏标的「有利」牌（右偏移到卡中心）
    host, logs, _ = make_host()
    _scripted(host, ['formation_pick', 'home'])
    _record_hits(host)
    finds = []
    _fake_find(monkeypatch, {'battle/advantage': _hit(nx=0.668, ny=0.501)},
               finds)
    jp_march.march_stream(host, None, 2, formation_mode='auto',
                          formation='逆行阵')
    assert 'battle/advantage' in finds
    ax, ay = int(0.668 * BASE_W), int(0.501 * BASE_H)
    assert host.device.clicks == [Point(ax + jp_march.ADVANTAGE_CENTER_DX,
                                        ay)]
    assert '有利' in '\n'.join(logs)


def test_march_formation_auto_falls_back_without_advantage(
        monkeypatch, templates_ready):
    host, logs, _ = make_host()
    _scripted(host, ['formation_pick', 'home'])
    _record_hits(host)
    finds = []
    _fake_find(monkeypatch, {
        'battle/advantage': None,
        'formation/gyorin': _hit(nx=0.308, ny=0.297),
    }, finds)
    jp_march.march_stream(host, None, 2, formation_mode='auto',
                          formation='鱼鳞阵')
    assert 'formation/gyorin' in finds
    assert '兜底' in '\n'.join(logs)


def test_march_result_tapped_at_safe_corner(monkeypatch, templates_ready):
    host, _, _ = make_host()
    _scripted(host, ['result', 'home'])
    _record_hits(host)
    jp_march.march_stream(host, None, 2)
    assert host.device.clicks == [Point(int(BASE_W * 0.85),
                                        int(BASE_H * 0.66))]


def test_march_story_tapped_through(monkeypatch, templates_ready):
    host, _, _ = make_host()
    _scripted(host, ['story', 'story', 'home'])
    _record_hits(host)
    jp_march.march_stream(host, None, 2)
    assert len(host.device.clicks) == 2    # 两下翻页，然后 home 收圈


def test_march_transition_waits_without_click(monkeypatch, templates_ready):
    host, _, _ = make_host()
    _scripted(host, ['transition', 'transition', 'home'])
    _record_hits(host)
    monkeypatch.setattr(jp_march, '_is_blue_transition', lambda image: True)
    assert jp_march.march_stream(host, None, 2) == 'completed'
    assert host.device.clicks == []


def test_unknown_prefers_formation_screen_over_toggle(monkeypatch,
                                                      templates_ready):
    # 陣形屏右上常驻「陣形選択 手動」开关：必须先认阵形屏去选阵，
    # 误判成战斗画面会傻等（真机标定时抓到的判序坑）
    host, _, _ = make_host()
    _scripted(host, ['unknown', 'home'])
    _record_hits(host)
    finds = []
    _fake_find(monkeypatch, {
        'formation/picker-title': _hit(),
        'battle/formation-manual': _hit(),
        'formation/gyakko': _hit(nx=0.867, ny=0.506),
    }, finds)
    assert jp_march.march_stream(host, None, 2) == 'completed'
    assert 'formation/gyakko' in finds


def test_march_retreat_waits_through_transition(monkeypatch, templates_ready):
    # 点帰城后穿过蓝色转场才到确认弹窗：转场宽限内不许停车
    host, _, _ = make_host()
    _scripted(host, ['field', 'unknown', 'dialog', 'home'])
    hits = _record_hits(host)
    _fake_find(monkeypatch, {
        'march/retreat': _hit(),
        'dialog/retreat-confirm': _hit(),
    }, [])
    monkeypatch.setattr(jp_march, '_boss_ahead', lambda image: True)
    monkeypatch.setattr(jp_march, '_is_blue_transition', lambda image: True)
    outcome = jp_march.march_stream(host, None, 2, retreat_before_boss=True)
    assert outcome == 'retreated_before_boss'
    assert ('hit', 'dialog/accept') in hits


def test_march_unknown_grace_timeout_stops(monkeypatch, templates_ready):
    host, _, debugs = make_host()
    _scripted(host, ['unknown'])
    _record_hits(host)
    monkeypatch.setattr(jp_march, '_is_blue_transition', lambda image: False)
    monkeypatch.setattr(jp_march, '_toggle_state', lambda image: None)
    monkeypatch.setattr(jp_march, 'UNKNOWN_GRACE', 0.05)
    ticks = itertools.count(step=0.06)
    monkeypatch.setattr(jp_march.time, 'monotonic', lambda: next(ticks))
    with pytest.raises(jp_sally.SallyStop, match='不认识的画面'):
        jp_march.march_stream(host, None, 2)
    assert debugs
    assert host.device.clicks == []


def test_march_unknown_exit_resets_grace(monkeypatch, templates_ready):
    # 立绘亮相（unknown）自动翻篇后回到熟画面：宽限重新起算，不停车
    host, _, _ = make_host()
    _scripted(host, ['unknown', 'unknown', 'result', 'field', 'home'])
    hits = _record_hits(host)
    monkeypatch.setattr(jp_march, '_is_blue_transition', lambda image: False)
    monkeypatch.setattr(jp_march, '_toggle_state', lambda image: None)
    monkeypatch.setattr(jp_march, '_boss_ahead', lambda image: False)
    monkeypatch.setattr(jp_march, 'UNKNOWN_GRACE', 10.0)
    ticks = itertools.count(step=0.06)
    monkeypatch.setattr(jp_march.time, 'monotonic', lambda: next(ticks))
    watch = FakeWatch(_injury_payload(40, team_no=2))
    assert jp_march.march_stream(host, watch, 2, expected_team=_expected(2)) == 'completed'
    assert hits == [('hit', 'march/advance')]


# ==================== 安全停车 ====================

def test_march_dialog_stops(templates_ready):
    host, _, debugs = make_host()
    _scripted(host, ['dialog'])
    _record_hits(host)
    with pytest.raises(jp_sally.SallyStop, match='确认弹窗'):
        jp_march.march_stream(host, None, 2)
    assert debugs
    assert host.device.clicks == []


def test_march_formation_card_missing_stops(monkeypatch, templates_ready):
    host, _, debugs = make_host()
    _scripted(host, ['formation_pick', 'home'])
    _record_hits(host)
    _fake_find(monkeypatch, {'formation/gyakko': None}, [])
    with pytest.raises(jp_sally.SallyStop, match='没认出「逆行阵」'):
        jp_march.march_stream(host, None, 2)
    assert debugs
    assert host.device.clicks == []


def test_march_error_screen_raises_comm_error(templates_ready):
    host, _, _ = make_host()
    _scripted(host, ['error'])
    _record_hits(host)
    with pytest.raises(jp_sortie._CommError):
        jp_march.march_stream(host, None, 2)


# ==================== 新鲜数据重伤门闩 ====================

def test_march_fresh_heavy_injury_stops(monkeypatch, templates_ready):
    host, _, debugs = make_host()
    _scripted(host, ['result', 'field', 'home'])
    hits = _record_hits(host)
    monkeypatch.setattr(jp_march, '_boss_ahead', lambda image: False)
    watch = FakeWatch(_injury_payload(hp=10), age=0.0)
    with pytest.raises(jp_sally.SallyStop, match='重伤') as exc:
        jp_march.march_stream(host, watch, 1, expected_team=_expected())
    assert '三日月宗近' in str(exc.value)
    assert hits == []
    assert debugs


@pytest.mark.parametrize('watch', [
    None, FakeWatch({}), FakeWatch(_injury_payload(40), age=10000),
    FakeWatch(_injury_payload(40), age=-5), FakeWatch(_injury_payload(None)),
    FakeWatch(_injury_payload(41)), FakeWatch(_injury_payload(40, team_no=2)),
])
def test_march_missing_or_invalid_data_stops(watch, templates_ready):
    host, _, debugs = make_host()
    _scripted(host, ['result', 'field', 'home'])
    hits = _record_hits(host)
    with pytest.raises(jp_sally.SallyStop, match='停止行军'):
        jp_march.march_stream(host, watch, 1, expected_team=_expected())
    assert hits == []
    assert debugs


def test_march_must_refresh_after_each_result(templates_ready, monkeypatch):
    host, _, _ = make_host()
    _scripted(host, ['result', 'field', 'result', 'field', 'home'])
    hits = _record_hits(host)
    payload = _injury_payload(40)
    watch = FakeWatch(payload)
    watch.latest = lambda: (11, payload)
    expected = jp_march.jp_party.build_team_snapshot(payload, 1, now=9)
    ticks = iter([10, 12, 13, 14])
    monkeypatch.setattr(jp_march.time, 'time', lambda: next(ticks))
    with pytest.raises(jp_sally.SallyStop, match='尚未更新'):
        jp_march.march_stream(host, watch, 1, expected_team=expected)
    assert hits == [('hit', 'march/advance')]


@pytest.mark.parametrize('screens,expected_clicks', [
    (['field', 'home'], 0),
    (['result', 'field', 'field', 'home'], 1),
    (['result', 'battle', 'field', 'home'], 0),
])
def test_march_never_reuses_result(screens, expected_clicks, templates_ready):
    host, _, _ = make_host()
    _scripted(host, screens)
    hits = _record_hits(host)
    with pytest.raises(jp_sally.SallyStop, match='未确认本次战斗结算'):
        jp_march.march_stream(host, FakeWatch(_injury_payload(40)), 1,
                              expected_team=_expected())
    assert hits == [('hit', 'march/advance')] * expected_clicks


def test_missing_departure_baseline_stops(templates_ready):
    host, _, _ = make_host()
    _scripted(host, ['result', 'field', 'home'])
    hits = _record_hits(host)
    with pytest.raises(jp_sally.SallyStop, match='编制'):
        jp_march.march_stream(host, FakeWatch(_injury_payload(40)), 1)
    assert hits == []


@pytest.mark.parametrize('problem', ['missing', 'heavy', 'unknown', 'changed', 'not_active'])
def test_march_checks_all_departing_members(problem, templates_ready):
    host, _, _ = make_host()
    _scripted(host, ['result', 'field', 'home'])
    hits = _record_hits(host)
    payload = _injury_payload(40)
    team = payload['party']['1']
    team['slot']['2'] = {'serial_id': 102}
    payload['sword']['102'] = dict(payload['sword']['101'], serial_id=102)
    expected = jp_march.jp_party.build_team_snapshot(payload, 1)
    if problem == 'missing':
        del team['slot']['2']
    elif problem == 'heavy':
        payload['sword']['102']['hp'] = 1
    elif problem == 'unknown':
        del payload['sword']['102']['hp']
    elif problem == 'changed':
        team['slot']['2']['serial_id'] = 103
        payload['sword']['103'] = dict(payload['sword']['101'], serial_id=103)
    else:
        team['status'] = 1
    with pytest.raises(jp_sally.SallyStop, match='停止行军'):
        jp_march.march_stream(host, FakeWatch(payload), 1, expected_team=expected)
    assert hits == []


# ==================== 王点前撤退 ====================

def test_march_retreats_before_boss(monkeypatch, templates_ready):
    host, logs, _ = make_host()
    _scripted(host, ['field', 'dialog', 'home'])
    hits = _record_hits(host)
    finds = []
    _fake_find(monkeypatch, {
        'march/retreat': _hit(nx=0.85, ny=0.55),
        'dialog/retreat-confirm': _hit(nx=0.5, ny=0.5),
    }, finds)
    monkeypatch.setattr(jp_march, '_boss_ahead', lambda image: True)
    outcome = jp_march.march_stream(host, None, 2, retreat_before_boss=True)
    assert outcome == 'retreated_before_boss'
    rx, ry = int(0.85 * BASE_W), int(0.55 * BASE_H)
    assert Point(rx, ry) in host.device.clicks   # 帰城按钮被点
    assert ('hit', 'dialog/accept') in hits      # 认出确认窗本体才点确认
    assert '下一脚就是王点' in '\n'.join(logs)


def test_march_retreat_confirm_unrecognized_stops(monkeypatch,
                                                  templates_ready):
    host, _, debugs = make_host()
    _scripted(host, ['field', 'dialog', 'home'])
    _record_hits(host)
    _fake_find(monkeypatch, {
        'march/retreat': _hit(),
        'dialog/retreat-confirm': None,
    }, [])
    monkeypatch.setattr(jp_march, '_boss_ahead', lambda image: True)
    with pytest.raises(jp_sally.SallyStop, match='认不出窗的内容'):
        jp_march.march_stream(host, None, 2, retreat_before_boss=True)
    assert debugs


def test_march_retreat_button_missing_stops(monkeypatch, templates_ready):
    host, _, debugs = make_host()
    _scripted(host, ['field', 'home'])
    _record_hits(host)
    _fake_find(monkeypatch, {'march/retreat': None}, [])
    monkeypatch.setattr(jp_march, '_boss_ahead', lambda image: True)
    with pytest.raises(jp_sally.SallyStop, match='认不出帰城按钮'):
        jp_march.march_stream(host, None, 2, retreat_before_boss=True)
    assert debugs
    assert host.device.clicks == []


def test_march_never_retreats_while_boss_ahead_unreadable(
        monkeypatch, templates_ready):
    # 小地图读不出（恒 False）：参数照收但永不触发，照常行军
    host, _, _ = make_host()
    _scripted(host, ['result', 'field', 'home'])
    hits = _record_hits(host)
    finds = []
    _fake_find(monkeypatch, {}, finds)
    watch = FakeWatch(_injury_payload(40, team_no=2))
    outcome = jp_march.march_stream(host, watch, 2, expected_team=_expected(2), retreat_before_boss=True)
    assert outcome == 'completed'
    assert 'march/retreat' not in finds
    assert hits == [('hit', 'march/advance')]


# ==================== _boss_ahead（合成小地图） ====================

def _synthetic_minimap(flag_xy, boss_xy, extra_nodes=(), with_flag=True):
    """在 MINIMAP_ROI 位置画一张合成小地图：绿底、黑边、紫点、红王点、
    白旗，其余底色深蓝（模拟 field 屏其它区域）。"""
    from PIL import ImageDraw
    img = Image.new('RGB', (BASE_W, BASE_H), (20, 30, 60))
    d = ImageDraw.Draw(img)
    x0, y0, x1, y1 = jp_march.MINIMAP_ROI
    d.rectangle((x0, y0, x1, y1), fill=(150, 180, 80))          # 地图底
    d.rectangle((x0, y0, x1, y1), outline=(40, 60, 160), width=6)  # 蓝框
    for nx, ny in (extra_nodes + (boss_xy, flag_xy if with_flag else (-999, -999))):
        if nx < 0:
            continue
        d.ellipse((nx - 13, ny - 8, nx + 13, ny + 8), fill=(89, 49, 141))
    bx, by = boss_xy
    d.ellipse((bx - 14, by - 8, bx + 14, by + 8), fill=(187, 0, 16))
    if with_flag:
        fx, fy = flag_xy
        d.polygon([(fx, fy - 16), (fx + 10, fy - 12), (fx, fy - 4)],
                  fill=(240, 238, 225))
    # 连线（黑）
    for a, b in ((flag_xy, boss_xy),) if with_flag else ():
        d.line((a[0], a[1] + 12, b[0], b[1]), fill=(30, 30, 30), width=6)
    for nx, ny in extra_nodes:
        d.line((flag_xy[0], flag_xy[1] + 12, nx, ny), fill=(30, 30, 30),
               width=6)
    return img


def test_boss_ahead_true_when_flag_adjacent_to_boss():
    img = _synthetic_minimap((1100, 300), (1300, 260),
                             extra_nodes=((1100, 420),))
    assert jp_march._boss_ahead(img) is True


def test_boss_ahead_false_when_no_direct_edge():
    # 中间隔一个节点：旗→中点→王点，直连线段穿过空地
    img = _synthetic_minimap((1000, 300), (1300, 300),
                             extra_nodes=((1150, 300),))
    assert jp_march._boss_ahead(img) is False


def test_boss_ahead_false_without_flag_or_boss():
    no_flag = _synthetic_minimap((1100, 300), (1300, 260), with_flag=False)
    assert jp_march._boss_ahead(no_flag) is False
    blank = Image.new('RGB', (BASE_W, BASE_H), (20, 30, 60))
    assert jp_march._boss_ahead(blank) is False


@pytest.mark.parametrize('scores,expected', [
    ((0.956, 1.0), 'manual'), ((0.979, 0.947), 'auto'), ((0.96, 0.96), None),
])
def test_toggle_uses_stronger_match(monkeypatch, scores, expected):
    _fake_find(monkeypatch, {
        'battle/formation-auto': _hit()._replace(score=scores[0]),
        'battle/formation-manual': _hit()._replace(score=scores[1]),
    }, [])
    assert jp_march._toggle_state(None) == expected


def test_result_banner_is_not_formation(monkeypatch):
    _fake_find(monkeypatch, {'formation/picker-title': _hit()._replace(score=0.891)}, [])
    assert not jp_march._is_formation_screen(None)


def _full_field(monkeypatch, *, texts=('一', '92', '40/40', '三日月宗近'), score=.99):
    from types import SimpleNamespace
    image = Image.new('RGB', (1508, 1003))
    image.paste((60, 204, 11), (392, 270, 471, 273))
    payload = _injury_payload(40)
    payload['sword']['101']['level'] = 92
    payload['party']['1']['status'] = 1

    def recognize(areas):
        assert len(areas) == 4
        return [(text, score) for text in texts], None

    monkeypatch.setattr(jp_march.jp_ocr, '_get_engine',
                        lambda: SimpleNamespace(text_rec=recognize))
    return image, payload


@pytest.mark.parametrize('texts,score', [
    (('二', '92', '40/40', '三日月宗近'), .99),
    (('一', '93', '40/40', '三日月宗近'), .99),
    (('一', '92', '39/40', '三日月宗近'), .99),
    (('一', '92', '41/41', '三日月宗近'), .99),
    (('一', '92', '40/40', '未知'), .99),
    (('一', '92', '40/40', '三日月宗近'), .85),
])
def test_field_rejects_wrong_identity_or_hp(monkeypatch, texts, score):
    image, payload = _full_field(monkeypatch, texts=texts, score=score)
    assert not jp_march._field_rows(image, 1, _expected(), payload)


@pytest.mark.parametrize('screens', [
    ['field', 'field', 'home'],
    ['result', 'field', 'field', 'home'],
])
def test_advance_with_two_verified_full_frames(monkeypatch, templates_ready, screens):
    host, _, _ = make_host()
    _scripted(host, screens)
    image, payload = _full_field(monkeypatch)
    host.device.screenshot = lambda **k: image.copy()
    hits = _record_hits(host)
    stale = FakeWatch(payload, age=100)
    jp_march.march_stream(host, stale, 1, expected_team=_expected(), expected_payload=payload)
    assert hits == [('hit', 'march/advance')]


@pytest.mark.parametrize('problem', ['bar', 'dialog', 'heavy', 'injured', 'unknown', 'extra'])
def test_field_requires_both_frames_and_rechecks_updates(monkeypatch, templates_ready, problem):
    host, _, _ = make_host()
    _scripted(host, ['field', 'dialog' if problem == 'dialog' else 'field', 'home'])
    first, payload = _full_field(monkeypatch)
    second = first.copy()
    if problem == 'bar':
        second.paste((200, 200, 200), (470, 270, 471, 273))
    if problem == 'extra':
        second.paste('white', (480, 316, 651, 406))
    frames = iter([first, second, second])
    host.device.screenshot = lambda **k: next(frames)
    hits = _record_hits(host)
    watch = FakeWatch(payload)
    hp = {'heavy': 2, 'injured': 35, 'unknown': None}.get(problem, 40)
    updates = iter([None, (time.time(), _injury_payload(hp))])
    watch.latest = lambda: next(updates)
    with pytest.raises(jp_sally.SallyStop, match='停止行军'):
        jp_march.march_stream(host, watch, 1, expected_team=_expected(), expected_payload=payload)
    assert not hits


@pytest.mark.parametrize('level,ok', [('93', True), ('92', True), ('91', False), ('9?', False)])
def test_field_after_result_allows_consistent_level_gain(monkeypatch, level, ok):
    image, payload = _full_field(monkeypatch, texts=('一', level, '40/40', '三日月宗近'))
    levels = {}
    for _ in range(2):
        assert jp_march._field_rows(image, 1, _expected(), payload, battle_levels=levels) is ok
    if ok:
        _full_field(monkeypatch, texts=('一', '94', '40/40', '三日月宗近'))
        assert not jp_march._field_rows(image, 1, _expected(), payload, battle_levels=levels)


@pytest.mark.parametrize('hp,threshold,allowed', [
    (39, 'light', True), (36, 'light', True), (35, 'light', False), (35, 'medium', True), (35, 'heavy', True),
    (22, 'medium', False), (22, 'heavy', True), (10, 'heavy', False),
])
@pytest.mark.parametrize('fresh', [True, False])
def test_march_uses_same_injury_limit_for_data_and_screen(monkeypatch, templates_ready,
                                                          fresh, hp, threshold, allowed):
    host, _, _ = make_host()
    _scripted(host, ['result', 'field', 'home'] if fresh else ['result', 'field', 'field', 'home'])
    image, payload = _full_field(monkeypatch, texts=('一', '93', f'{hp}/40', '三日月宗近'))
    image.paste('gray', (392+round(79*hp/40), 270, 471, 273))
    host.device.screenshot = lambda **k: image.copy()
    hits = _record_hits(host)
    watch = FakeWatch(_injury_payload(hp)) if fresh else FakeWatch(payload, age=100)
    def run():
        jp_march.march_stream(host, watch, 1, expected_team=_expected(),
                              expected_payload=payload, injury_threshold=threshold)
    if allowed:
        run()
        assert hits == [('hit', 'march/advance')]
    else:
        with pytest.raises(jp_sally.SallyStop, match='停止行军'):
            run()
        assert not hits


def test_permitted_light_injury_still_needs_consistent_bar_and_frames(monkeypatch):
    seen = {}
    for hp, ok in [(35, True), (34, False)]:
        image, payload = _full_field(monkeypatch, texts=('一', '92', f'{hp}/40', '三日月宗近'))
        assert not jp_march._field_rows(image, 1, _expected(), payload, injury_threshold='heavy')
        image.paste('gray', (392+round(79*hp/40), 270, 471, 273))
        assert jp_march._field_rows(image, 1, _expected(), payload,
                                    injury_threshold='heavy', readings_seen=seen) is ok

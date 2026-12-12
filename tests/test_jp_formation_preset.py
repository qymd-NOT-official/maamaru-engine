"""日服预设的身份、部队和逐步验收。"""
from unittest.mock import Mock

import pytest
from PIL import Image

from touken import jp_formation as editor
from touken import jp_formation_preset as presets
from touken import jp_party, sword_db
from touken.flow_control import FlowAborted
from touken.jp_sally import SallyStop


def _saved(serial, sword_id):
    catalog, info, form = sword_db.find_game_sword(sword_id)
    return dict(observation_id=f'jp:{serial}', sword_catalog_id=catalog,
                name_zh=info['name_zh'], form_status=form)


def _preset():
    return dict(id='pf1', target_team=1, name='测试',
                slots={'1': _saved(10, 3), '2': _saved(11, 5)})


def _data(a=12, b=13, other=14):
    return {
        'party': {
            '1': {'status': 1, 'slot': {'1': {'serial_id': a}, '2': {'serial_id': b}}},
            '2': {'status': 1, 'slot': {'1': {'serial_id': other}}},
        },
        'sword': {str(i): dict(serial_id=i, sword_id=sid)
                  for i, sid in enumerate([3, 5, 7, 9, 11], 10)},
    }


@pytest.mark.parametrize('case', ['same_name', 'form', 'other_team', 'wrong_catalog',
                                 'busy', 'foreign', 'missing', 'duplicate', 'incomplete'])
def test_preflight_rejects_before_first_change(case, monkeypatch):
    preset, data = _preset(), _data()
    if case == 'same_name':
        data['sword']['16'] = dict(serial_id=16, sword_id=6)
    if case == 'form':
        preset['slots']['2']['form_status'] = 'kiwame'
    if case == 'other_team':
        data = _data(other=11)
    if case == 'wrong_catalog':
        data['sword']['11']['sword_id'] = 15
    if case == 'busy':
        data['party']['1']['status'] = 2
    if case == 'foreign':
        preset['slots']['2']['observation_id'] = 'youzu:11'
    if case == 'missing':
        del data['sword']['11']
    if case == 'duplicate':
        preset['slots']['2'] = preset['slots']['1']
    if case == 'incomplete':
        data['sword']['16'] = {}
    picker = Mock()
    monkeypatch.setattr(editor, '_open_picker', picker)
    monkeypatch.setattr(presets, '_refresh', lambda *_: data)
    with pytest.raises(SallyStop):
        presets.apply_preset(Mock(), None, preset)
    picker.assert_not_called()


def _run(monkeypatch, snapshots):
    monkeypatch.setattr(presets, '_refresh', Mock(side_effect=snapshots))
    monkeypatch.setattr(editor, '_ensure_team_tab', Mock())
    monkeypatch.setattr(editor, '_open_picker', Mock())
    monkeypatch.setattr(editor, '_picker_pick', Mock())
    presets.apply_preset(Mock(), None, _preset())


def test_each_change_requires_fresh_complete_verification(monkeypatch):
    _run(monkeypatch, [_data(), _data(10), _data(10, 11)])
    assert [c.args[1] for c in editor._open_picker.call_args_list] == [1, 2]
    assert all(c.kwargs['verify_row'] for c in editor._picker_pick.call_args_list)


def test_player_already_applied(monkeypatch):
    _run(monkeypatch, [_data(10, 11)])
    editor._picker_pick.assert_not_called()


@pytest.mark.parametrize('after', [_data(), _data(10, other=12), _data(10, b=14, other=13)])
def test_wrong_member_or_unintended_change_stops(monkeypatch, after):
    with pytest.raises(SallyStop, match='预期'):
        _run(monkeypatch, [_data(), after])
    assert editor._picker_pick.call_count == 1


def test_edited_preset_never_runs(monkeypatch):
    key = presets.selection_key(_preset())
    def load(server):
        assert server == 'jp'
        return [{**_preset(), 'target_team': 2}]
    monkeypatch.setattr(presets.custom_formations, 'load_formations', load)
    with pytest.raises(FlowAborted, match='重新选择'):
        list(presets.run_script(params={'preset_id': key}))


def test_refresh_rejects_stale_roster():
    nav = Mock()
    nav._await_party_data.return_value = None
    with pytest.raises(SallyStop):
        presets._refresh(nav, None)
    assert nav._await_party_data.call_args.kwargs['after'] > 0
    assert jp_party.PartyWatch(formation_only=True)._paths == ('/party/list',)
    assert jp_party.PartyWatch()._paths == jp_party.PARTY_PATHS


@pytest.mark.parametrize('case', ['weak', 'ambiguous', 'moving'])
def test_unclear_picker_row_never_clicked(monkeypatch, case):
    nav = Mock()
    nav.device.screenshot.side_effect = [Image.new('RGB', (1508, 1088), color)
                                         for color in ('white', 'black')]
    monkeypatch.setattr(editor, '_picker_title', lambda *_: True)
    engine = Mock()
    engine.text_rec.return_value = ([('小狐丸', .8)], None)
    monkeypatch.setattr(editor.jp_ocr, '_get_engine', lambda: engine)
    matches = [('小狐丸', .8 if case == 'weak' else .99, 120, 100)]
    monkeypatch.setattr(editor.jp_ocr, 'read_tokens',
                        lambda *_: matches * (2 if case == 'ambiguous' else 1))
    with pytest.raises(SallyStop):
        editor._picker_pick(nav, '小狐丸', verify_row=True)
    nav.device.click.assert_not_called()


def test_panel_preset_key_matches_executor_and_is_jp_only(monkeypatch):
    from fastapi.testclient import TestClient
    from panel import server

    preset = _preset()
    monkeypatch.setattr(presets.custom_formations, 'load_formations',
                        lambda server='': [preset] if server == 'jp' else [])
    client = TestClient(server.app)
    name = 'jp-formation-preset'
    scripts = client.get('/api/scripts?server=jp').json()['scripts']
    field = scripts[name]['params'][0]
    assert field['default'] == ''
    key, label = field['options'][1]
    assert key == presets.selection_key(preset)
    assert preset['name'] in label
    assert name not in client.get('/api/scripts').json()['scripts']
    preset['target_team'] = 2
    updated = client.get('/api/scripts?server=jp').json()['scripts'][name]
    assert updated['params'][0]['options'][1][0] != key
    assert server._SCRIPTS[name]['params'][0]['options'] == []


@pytest.mark.parametrize('difference', [{'level': 2}, {'ranbu_level': 4}, {'hp_max': 30}])
def test_distinct_same_name_uses_current_visible_values(difference):
    data = _data()
    target = data['sword']['10']
    target.update(level=1, ranbu_level=1, hp_max=29)
    data['sword']['16'] = {**target, 'serial_id': 16}
    target.update(difference)
    _, changes = presets._plan(_preset(), data)
    assert changes[0][1] == '10'
    assert changes[0][3]['tou_level'] == target['ranbu_level']


@pytest.mark.parametrize('difference', [{}, {'scout': 90}, {'ranbu_level': None},
                                       {'hp_max': 31, 'artifact_serial_id1': 1}])
def test_tie_requires_player_and_accepts_manual_resolution(difference):
    data = _data()
    target = data['sword']['10']
    target.update(level=1, ranbu_level=1, hp_max=29, scout=5)
    data['sword']['16'] = {**target, 'serial_id': 16, **difference}
    with pytest.raises(SallyStop, match='第1部队1号位.*乱舞1.*手动'):
        presets._plan(_preset(), data)
    data['party']['1']['slot']['1']['serial_id'] = 10
    _, changes = presets._plan(_preset(), data)
    assert [change[0] for change in changes] == [2]


@pytest.mark.parametrize('second,chosen', [(4, 413), (1, None), (None, None)])
def test_picker_disambiguates_by_ranbu_and_rejects_unclear_rows(monkeypatch, second, chosen):
    monkeypatch.setattr(editor, '_picker_title', lambda image: True)
    monkeypatch.setattr(editor, '_available_row', lambda image, y: True)
    monkeypatch.setattr(editor.jp_ocr, 'read_tokens', lambda image: [
        ('今剣', .99, 90, 92), ('今剣', .99, 90, 199)])
    monkeypatch.setattr(editor, '_picker_numbers', lambda image, y: {
        'level': 1, 'tou_level': 1 if y == 306 else second, 'survival_max': 26})
    target = {'level': 1, 'tou_level': 4, 'survival_max': 26}
    image = Image.new('RGB', (1508, 1003))
    if second is None:
        with pytest.raises(SallyStop):
            editor._picker_candidate(image, '今剣', target)
    else:
        assert editor._picker_candidate(image, '今剣', target) == chosen


def test_picker_title_is_not_battle_formation(monkeypatch):
    image = Image.new('RGB', (1508, 1003))
    monkeypatch.setattr(editor.jp_ocr, 'read', lambda area: [('陣形選択', .99)])
    assert not editor._picker_title(image)
    monkeypatch.setattr(editor.jp_ocr, 'read', lambda area: [('部隊員入替', .99)])
    assert editor._picker_title(image)


def test_max_survival_uses_denominator_and_rejects_partial_ocr(monkeypatch):
    engine = Mock()
    monkeypatch.setattr(editor.jp_ocr, '_get_engine', lambda: engine)
    image = Image.new('RGB', (1508, 1003))
    engine.text_rec.return_value = ([('10', .99), ('5', .99), ('17/29', .99)], None)
    assert editor._picker_numbers(image, 500) == {'level': 10, 'tou_level': 5, 'survival_max': 29}
    engine.text_rec.return_value = ([('10', .8), ('?', .99), ('30/29', .99)], None)
    assert editor._picker_numbers(image, 500) == {}


def test_recheck_changed_stats_cannot_click(monkeypatch):
    nav = Mock()
    image = Image.new('RGB', (1508, 1003))
    nav.device.screenshot.return_value = image
    monkeypatch.setattr(editor, '_picker_title', lambda im: True)
    monkeypatch.setattr(editor, '_available_row', lambda im, y: True)
    monkeypatch.setattr(editor.jp_ocr, 'read_tokens', lambda im: [('今剣', .99, 90, 210)])
    target = {'level': 1, 'tou_level': 4, 'survival_max': 26}
    monkeypatch.setattr(editor, '_picker_numbers', Mock(side_effect=[target, {**target, 'tou_level': 1}]))
    with pytest.raises(SallyStop, match='未停稳'):
        editor._picker_pick(nav, '今剣', verify_row=True, target=target)
    nav.device.click.assert_not_called()


def test_cross_team_verifies_both_teams(monkeypatch):
    initial = _data(10)
    initial['party']['2']['slot']['6'] = {'serial_id': 11}
    picker = Mock()
    monkeypatch.setattr(editor, '_ensure_team_tab', Mock())
    monkeypatch.setattr(editor, '_open_picker', Mock())
    monkeypatch.setattr(editor, '_picker_pick', picker)
    monkeypatch.setattr(presets, '_refresh', Mock(side_effect=[initial, _data(10, 11)]))
    presets.apply_preset(Mock(), None, _preset(), allow=True)
    assert picker.call_args.kwargs['target']['source'] == (2, 6)
    monkeypatch.setattr(presets, '_refresh', Mock(side_effect=[initial, _data(10, 11, 13)]))
    with pytest.raises(SallyStop, match='预期不符'):
        presets.apply_preset(Mock(), None, _preset(), allow=True)


def test_sixth_position_click_hits_button(monkeypatch):
    nav = Mock()
    nav.device.screenshot.return_value = Image.new('RGB', (1508, 1003))
    monkeypatch.setattr(editor, '_label_hit', lambda *_: Mock(nx=103/1508, ny=142/1003))
    monkeypatch.setattr(editor, '_picker_title', lambda *_: True)
    monkeypatch.setattr(editor.time, 'sleep', lambda *_: None)
    editor._open_picker(nav, 6)
    assert abs(nav.device.click.call_args.args[0].y - 776) <= 2


@pytest.mark.parametrize('badge', ['二ノ五', '二ノ六', ''])
def test_assigned_row_requires_exact_badge(monkeypatch, badge):
    monkeypatch.setattr(editor, '_picker_title', lambda im: True)
    monkeypatch.setattr(editor, '_enabled_button', lambda im, y: True)
    monkeypatch.setattr(editor.jp_ocr, 'read_tokens', lambda im: (
        [(badge, .98, 32, 60)] if im.width == 88 else [('今剣', .99, 90, 92)]))
    numbers = {'level': 1, 'tou_level': 4, 'survival_max': 26}
    monkeypatch.setattr(editor, '_picker_numbers', lambda *_: numbers)
    target = dict(numbers, source=(2, 6))
    image = Image.new('RGB', (1508, 1003))
    if badge == '二ノ六':
        assert editor._picker_candidate(image, '今剣', target) == 306
    else:
        with pytest.raises(SallyStop, match='未确认所属位置'):
            editor._picker_candidate(image, '今剣', target)

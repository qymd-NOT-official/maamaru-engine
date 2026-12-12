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
    monkeypatch.setattr(editor.jp_vision, 'find', lambda *_: True)
    matches = [('小狐丸', .8 if case == 'weak' else .99, 50, 100)]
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

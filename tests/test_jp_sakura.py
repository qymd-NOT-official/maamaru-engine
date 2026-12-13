from unittest.mock import Mock

import pytest

from touken import jp_sakura as s


def roster():
    slots = {str(i): {'serial_id': None} for i in range(1, 7)}
    return {'party': {'3': {'status': 1, 'slot': slots}},
            'sword': {str(i): dict(serial_id=i, sword_id=85, protect=1, level=i+1,
                                   fatigue=49-i, hp=33, hp_max=33, status=0,
                                   burnout_status=0, equip_serial_id1=21, equip_serial_id2=22)
                      for i in range(1, 5)}}


def test_order_and_exclusions():
    data = roster()
    data['party']['3']['slot']['1']['serial_id'] = 4
    assert [m.serial for m in s.candidates(data, 3, 'light', {'1'})] == ['3', '2']
    data['party']['3']['status'] = 2
    with pytest.raises(s.SallyStop):
        s.candidates(data, 3, 'light', set())


@pytest.mark.parametrize('change', [dict(fatigue=50), dict(fatigue=None), dict(level=1),
                                    dict(protect=0), dict(status=2), dict(hp=29),
                                    dict(hp_max=None), dict(burnout_status=1)])
def test_skip_ineligible(change):
    data = roster()
    data['sword']['4'].update(change)
    assert s.candidates(data, 3, 'light', set())[0].serial == '3'


def test_solo_and_equipment_protection():
    data = roster()
    t = s.candidates(data, 3, 'light', set())[0]
    party = data['party']['3']['slot']
    party['1']['serial_id'] = 4
    row = s.solo(data, 3, t, 'light', equipped=True)
    row['level'] += 1
    assert s.solo(data, 3, t, 'light') == row
    row['hp'] = 9
    with pytest.raises(s.SallyStop):
        s.solo(data, 3, t, 'heavy')
    row.update(hp=33, equip_serial_id1=None)
    with pytest.raises(s.SallyStop):
        s.solo(data, 3, t, 'light', equipped=True)
    party['2']['serial_id'] = 1
    with pytest.raises(s.SallyStop):
        s.solo(data, 3, t, 'light')


def test_preview_and_no_implicit_clear(monkeypatch):
    data = roster()
    data['party']['3']['slot']['2']['serial_id'] = 1
    nav = Mock()
    monkeypatch.setattr(s.presets, '_refresh', lambda *_: data)
    assert '未换人' in next(s.train(nav, None, 3, 1, 'light', 'preview'))
    monkeypatch.setattr(s.presets, '_plan', lambda *_: ({}, []))
    with pytest.raises(s.SallyStop, match='队员'):
        list(s.train(nav, None, 3, 1, 'light', 'run'))
    assert not nav.mock_calls


@pytest.mark.parametrize('action', ['run', 'clear'])
def test_train_until_full_then_next(monkeypatch, action):
    data, nav = roster(), Mock()
    monkeypatch.setattr(s.presets, '_refresh', lambda *_: data)
    monkeypatch.setattr(s, 'energy', lambda *args: args[-1]['fatigue'])
    def prepare(nav, watch, data, team, t, threshold, clear):
        assert clear == (action == 'clear')
        data['party']['3']['slot']['1']['serial_id'] = int(t.serial)
        return (21, 22), (21, 22), t.fatigue
    monkeypatch.setattr(s, 'prepare', prepare)
    def fight(team, target, threshold):
        row = data['sword'][target.serial]
        row['fatigue'] = min(100, row['fatigue'] + 30)
    nav.one_round.side_effect = fight
    lines = list(s.train(nav, None, 3, 2, 'light', action))
    assert '完成 2/2' in lines[-1]
    assert [c.args[1].serial for c in nav.one_round.call_args_list] == ['4', '4', '3', '3']


def test_changed_equipment_never_removed():
    data, nav = roster(), Mock()
    t = s.candidates(data, 3, 'light', set())[0]
    data['party']['3']['slot']['1']['serial_id'] = 4
    with pytest.raises(s.SallyStop):
        s.restore(nav, None, data, 3, t, 'light', (21, None), (21, 23))
    assert not nav.mock_calls


@pytest.mark.parametrize('params', [dict(action='auto'), dict(team_no=True), dict(team_no=6),
                                    dict(sword_count=0), dict(repair_threshold='ignore')])
def test_bad_params(params):
    with pytest.raises(s.FlowAborted):
        list(s.run_script(params=params))


def test_prepare_fills_only_after_verified_solo(monkeypatch):
    data, nav = roster(), Mock()
    t = s.candidates(data, 3, 'light', set())[0]
    row = data['sword']['4']
    row['equip_serial_id2'] = None
    monkeypatch.setattr(s.presets, '_plan', lambda *_: ({}, []))
    monkeypatch.setattr(s.presets, '_refresh', lambda *_: data)
    monkeypatch.setattr(s, 'energy', lambda *_: 49)
    def apply(nav, watch, preset):
        assert preset['slots']['1']['observation_id'] == 'jp:4'
        data['party']['3']['slot']['1']['serial_id'] = 4
    def fill(nav, member):
        assert member.serial_id == '4' and member.equipment == (True, False, False)
        row['equip_serial_id2'] = 99
    monkeypatch.setattr(s.presets, 'apply_preset', apply)
    monkeypatch.setattr(s.formation, '_fill_member_equipment', fill)
    result = s.prepare(nav, None, data, 3, t, 'light', False)
    assert result == ((21, None), (21, 99), 49)


def test_light_injury_stops_in_march(monkeypatch):
    data = roster()
    data['party']['3']['status'] = 3
    data['party']['3']['slot']['1']['serial_id'] = 4
    data['sword']['4']['hp'] = 29
    monkeypatch.setattr(s.jp_party.PartyWatch, 'latest', lambda self: (100., data))
    with pytest.raises(s.SallyStop, match='轻伤'):
        s.SakuraWatch(3, 'light').latest()
    assert s.SakuraWatch(3, 'medium').latest() == (100., data)


def test_missing_roster_is_not_empty_success():
    data = roster()
    data.pop('sword')
    with pytest.raises(s.SallyStop):
        s.candidates(data, 3, 'light', set())


def test_scratches_do_not_stop_sakura(monkeypatch):
    data = roster()
    data['sword']['4']['hp'] = 31
    assert s.candidates(data, 3, 'light', set())[0].serial == '4'
    data['party']['3']['status'] = 3
    data['party']['3']['slot']['1']['serial_id'] = 4
    monkeypatch.setattr(s.jp_party.PartyWatch, 'latest', lambda self: (100., data))
    assert s.SakuraWatch(3, 'light').latest() == (100., data)

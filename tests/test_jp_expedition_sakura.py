from unittest.mock import Mock
import time

import pytest

from touken import jp_expedition as expedition, jp_expedition_sakura as e


@pytest.fixture
def data(tmp_path, monkeypatch):
    monkeypatch.setattr(e, 'JP_DATA_DIR', tmp_path)
    rows = {}
    for i, sid in enumerate((85, 3, 7, 9), 1):
        rows[str(i)] = dict.fromkeys(e.GEAR)
        rows[str(i)].update(serial_id=i, sword_id=sid, hp=33, hp_max=33, protect=1,
                            fatigue=40-i, level=10, status=0, burnout_status=0,
                            equip_serial_id1=i+50, horse_serial_id=100+i)
    slots = {str(i): {'serial_id': i if i <= 3 else None} for i in range(1, 7)}
    payload = {'party': {'2': {'status': 1, 'slot': slots}}, 'sword': rows}
    monkeypatch.setattr(e.presets, '_refresh', lambda *_: payload)
    return payload


def simulate(nav, monkeypatch, data, *, interrupt=False):
    nav._preflight.return_value = []
    nav.classify.return_value = 'field'
    def train(nav, watch, body, team, target, threshold, clear):
        assert (team, threshold, clear) == (2, 'light', True)
        assert e.pending(team)
        for k, entry in body['party']['2']['slot'].items():
            entry['serial_id'] = int(target.serial) if k == '1' else None
        yield target.serial
        if interrupt:
            raise e.SallyStop('行军中断')
        body['sword'][target.serial]['fatigue'] = 100
        return body
    def apply(nav, watch, preset):
        _, moves = e.presets._plan(preset, data)
        for slot, serial, *_ in moves:
            data['party']['2']['slot'][str(slot)]['serial_id'] = int(serial)
    monkeypatch.setattr(e.sakura, 'train_one', train)
    monkeypatch.setattr(e.presets, 'apply_preset', apply)


def test_only_current_team_and_restore_order(data, monkeypatch):
    nav = Mock()
    simulate(nav, monkeypatch, data)
    original = e.snapshot(data, 2)
    data['sword']['2']['protect'] = 0
    messages = list(e.prepare(nav, None, 2, True))
    assert [m for m in messages if m.isdigit()] == ['3', '1']
    assert e.snapshot(data, 2) == original
    assert not e.pending(2)


def test_interrupt_no_navigation_in_field_then_recover(data, monkeypatch):
    nav = Mock()
    simulate(nav, monkeypatch, data, interrupt=True)
    original = e.snapshot(data, 2)
    with pytest.raises(e.SallyStop, match='行军中断'):
        list(e.prepare(nav, None, 2, True))
    assert e.pending(2) == original
    with pytest.raises(e.SallyStop, match='尚未恢复'):
        e.guard_team(data, 2)
    with pytest.raises(e.SallyStop, match='尚未还原'):
        list(e.prepare(nav, None, 2, False))
    for row in data['sword'].values():
        row['fatigue'] = 100
    list(e.prepare(nav, None, 2, True))
    assert e.snapshot(data, 2) == original
    assert not e.pending(2)


def test_manual_change_overrides_old_record(data):
    e._save(2, e.snapshot(data, 2))
    data['party']['2']['slot']['1']['serial_id'] = 4
    e.guard_team(data, 2)
    assert not e.pending(2)


def test_gear_mismatch_blocks_dispatch(data):
    record = e.snapshot(data, 2)
    data['sword']['2']['horse_serial_id'] = None
    with pytest.raises(e.SallyStop, match='装备'):
        e._restore(Mock(), None, data, 2, record)


def test_fresh_dispatch_check(data):
    host = Mock()
    host.sakura_expected = (2, e.snapshot(data, 2), time.time()-1)
    host.watch.latest.return_value = (time.time()-2, data)
    assert expedition.JpExpedition._team_snapshot(host, 2)[0] is None
    host.watch.latest.return_value = (time.time(), data)
    assert expedition.JpExpedition._team_snapshot(host, 2)[0]
    data['party']['2']['slot']['1']['serial_id'] = 4
    with pytest.raises(e.SallyStop, match='成员或装备'):
        expedition.JpExpedition._team_snapshot(host, 2)


def test_default_no_navigation(data):
    host = Mock()
    assert list(e.before_dispatch(host, 2, False)) == []
    assert not host.mock_calls
    with pytest.raises(e.SallyStop):
        list(e.before_dispatch(host, 2, 'true'))


def test_preflight_before_changes(data):
    nav = Mock()
    data['sword']['1']['hp'] = 1
    with pytest.raises(e.SallyStop, match='重伤'):
        list(e.prepare(nav, None, 2, True))
    assert not e.pending(2)
    data['sword']['1']['hp'] = 33
    data['sword']['1']['sword_id'] = data['sword']['2']['sword_id']
    nav._preflight.return_value = []
    with pytest.raises(e.SallyStop, match='同名'):
        list(e.prepare(nav, None, 2, True))
    assert not e.pending(2)


def test_real_training_loop_with_simulated_game(data, monkeypatch):
    nav = Mock()
    nav._preflight.return_value = []
    names = []
    for row in data['sword'].values():
        row['equip_serial_id2'] = 201 + row['serial_id']
        row['equip_serial_id3'] = 301 + row['serial_id']
    original = e.snapshot(data, 2)
    slots = data['party']['2']['slot']
    formation = e.sakura.formation
    monkeypatch.setattr(formation, '_ensure_team_tab', lambda *_: None)
    monkeypatch.setattr(formation, '_label_hit', lambda *_: True)
    for index in (3, 2):
        sid = data['sword'][str(index)]['sword_id']
        names.append(e.sword_db.find_game_sword(sid)[1]['name'])
    monkeypatch.setattr(e.sakura.jp_ocr, 'read', lambda *_: [(names.pop(0), 1.)])
    monkeypatch.setattr(e.sakura, 'energy', lambda *args: args[-1]['fatigue'])

    def remove(nav, image, x, y):
        slot = str(1 + (y - 230) // formation.FORMATION_ROW_DY)
        slots[slot]['serial_id'] = None

    def apply(nav, watch, preset):
        _, moves = e.presets._plan(preset, data)
        for slot, serial, *_ in moves:
            slots[str(slot)]['serial_id'] = int(serial)

    def fight(team, target, threshold):
        assert e.sakura.members(data, team) == {1: target.serial}
        assert threshold == 'light'
        data['sword'][target.serial]['fatigue'] = 100

    monkeypatch.setattr(e.sakura, '_remove', remove)
    monkeypatch.setattr(e.presets, 'apply_preset', apply)
    nav.one_round.side_effect = fight
    list(e.prepare(nav, None, 2, True))
    assert [c.args[1].serial for c in nav.one_round.call_args_list] == ['3', '2', '1']
    assert e.snapshot(data, 2) == original
    assert not e.pending(2)


def test_waiting_members_recover_during_training(data, monkeypatch):
    nav = Mock()
    simulate(nav, monkeypatch, data)
    original = e.snapshot(data, 2)
    calls = []
    train = e.sakura.train_one
    def train_with_recovery(nav, watch, body, team, target, threshold, clear):
        calls.append((target.serial, target.fatigue))
        result = yield from train(nav, watch, body, team, target, threshold, clear)
        if target.serial == '3':
            data['sword']['2']['fatigue'] = 49
            data['sword']['1']['fatigue'] = 70
        return result
    monkeypatch.setattr(e.sakura, 'train_one', train_with_recovery)
    list(e.prepare(nav, None, 2, True))
    assert calls == [('3', 37), ('2', 49)]
    assert e.snapshot(data, 2) == original

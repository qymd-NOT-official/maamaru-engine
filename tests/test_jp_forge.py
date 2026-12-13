from datetime import datetime, timedelta
import json
from unittest.mock import Mock

import pytest

from touken import jp_daily, jp_forge as f, jp_ledger
from touken.netlog import Transaction
from touken.telemetry import TelemetryStore


@pytest.fixture
def store(tmp_path):
    db = TelemetryStore(tmp_path / 'forge.db')
    yield db
    db.close()


def balance(bills=20, amount=5000):
    return dict(bill=bills, **dict.fromkeys(f.FORGE_RECIPE_KEYS, amount))


def room(**slots):
    return dict(held=145, slots=slots, resource=balance())


def tx(path, when, **other):
    data = dict(now=when.astimezone(jp_ledger.JST).strftime('%Y-%m-%d %H:%M:%S'), status=0)
    data.update(other)
    return Transaction('', 'POST', path, None, json.dumps(data).encode())


def start_receipt(slot=1, **other):
    data = dict(slot_no=slot, finished_at='2026-12-13 19:42:52',
                resource=balance(19, 4950), assist_item_num=34)
    data.update(other)
    return data


def test_default_and_separate_modes():
    assert f.order({}) == f.Order('preview', 3, (50,)*4, False, False, False)
    p = dict(times=7, ten_batches=2, single_speedup=True, ten_speedup=False)
    assert f.order(p).times == 7 and f.order(p).speed
    job = f.order(dict(p, mode='ten'))
    assert (job.times, job.count, job.bills, job.speed) == (2, 10, 9, False)


@pytest.mark.parametrize('params', [
    dict(mode='other'), dict(action='yes'), dict(single_speedup='false'),
    dict(times=0), dict(times=True), dict(times=201), dict(mode='ten', ten_batches=21),
    dict(recipe_charcoal=49), dict(recipe_whetstone=1000), dict(recipe_steel=50.5),
])
def test_reject_bad_settings(params):
    with pytest.raises(f.FlowAborted):
        f.order(params)


def test_room_and_real_start_format_do_not_double_count(store):
    session = jp_ledger.JpLedgerSession(store, 'jp_listener')
    today = datetime.now().replace(hour=0, minute=0, second=0, microsecond=0)
    session.feed(tx('/forge/start', today-timedelta(seconds=1), **start_receipt()))
    session.feed(tx('/forge', today, resource=balance(), forge={}, sword={'1': {}}))
    event = f.latest(store, 'forge.room')
    assert event['payload']['held'] == 1
    job = f.order({}, daily=True)
    assert f.remaining(store, job) == 3
    bad = tx('/forge/start', today, **start_receipt(status=1))
    session.feed(bad)
    assert f.remaining(store, job) == 3
    for _ in range(2):
        session.feed(tx('/forge/start', today, **start_receipt()))
    assert f.remaining(store, job) == 2
    assert not store.recent_events(event_type='forge.collected')
    session.feed(tx('/forge/start', today+timedelta(seconds=1),
                    **start_receipt(2, resource=balance(18, 4900), sword_id=31, serial_id=123)))
    assert f.remaining(store, job) == 1
    assert f.remaining(store, f.order({})) == 3
    result = f.latest(store, 'forge.collected')['payload']
    assert result['slot_no'] == 2 and result['swords'][0]['name'] == '平野藤四郎'
    assert f.latest(store, 'forge.started')['payload']['count'] == 1


def test_ten_counts_actual_bills(store):
    session = jp_ledger.JpLedgerSession(store, 'jp_listener')
    when = datetime.now()
    session.feed(tx('/forge', when, resource=balance(), forge={}))
    session.feed(tx('/forge/start', when, **start_receipt(resource=balance(11, 4500))))
    assert f.remaining(store, f.order(dict(times=11), daily=True)) == 1


def test_reserve_busy_slots(monkeypatch):
    monkeypatch.setattr(f, 'matches', lambda *_: True)
    monkeypatch.setattr(f.jp_ocr, 'read', lambda _: [('145 / 160', .99)])
    assert f.space(Mock(), room(**{'1': {'multiple': []}, '2': {'multiple': [1]}})) == 4
    with pytest.raises(f.SallyStop):
        f.space(Mock(), dict(room(), held=144))


def test_ten_resource_gate():
    job = f.order(dict(mode='ten'))
    assert '刀位' in f.affordable(job, room(), 9)
    assert '委托符' in f.affordable(job, dict(room(), resource=balance(8)), 10)
    assert '资源' in f.affordable(job, dict(room(), resource=balance(9, 499)), 10)
    assert not f.affordable(job, dict(room(), resource=balance(9, 500)), 10)


def test_bad_or_missing_speed_receipt():
    job = f.order(dict(single_speedup=True))
    data = dict(start_receipt(sword_id=31, serial_id=22), count=1)
    f.verify_start(job, room(), 1, 35, data)
    for change in (dict(slot_no=2), dict(count=10), dict(assist_item_num=35),
                   dict(sword_id=None), dict(resource=balance(19, 4900))):
        with pytest.raises(f.SallyStop):
            f.verify_start(job, room(), 1, 35, dict(data, **change))


@pytest.mark.parametrize('action', ['preview', 'collect', 'start'])
def test_never_speeds_existing_slot(monkeypatch, store, action):
    monkeypatch.setattr(f, 'enter', lambda *_: room())
    monkeypatch.setattr(f, 'leave', Mock())
    monkeypatch.setattr(f, 'screen', Mock())
    monkeypatch.setattr(f, 'space', lambda *_: 1)
    monkeypatch.setattr(f, 'available', lambda *_: [] if action == 'start' else [1])
    monkeypatch.setattr(f, 'ready', lambda *_: [1] if action == 'preview' else [])
    nav = Mock()
    list(f.execute(nav, store, f.order(dict(action=action, single_speedup=True))))
    nav.device.click.assert_not_called()


def test_last_frame_mismatch_or_missing_receipt_no_retry(monkeypatch, store):
    nav = Mock()
    for name in ('screen', 'wait', 'set_recipe'):
        monkeypatch.setattr(f, name, Mock())
    monkeypatch.setattr(f, 'recipe_page', Mock())
    monkeypatch.setattr(f, 'amounts', lambda *_: (50,)*4)
    monkeypatch.setattr(f, 'check_box', lambda *_: False)
    monkeypatch.setattr(f, 'available', lambda *_: [1])
    monkeypatch.setattr(f, 'space', lambda *_: 1)
    monkeypatch.setattr(f.time, 'sleep', lambda _: None)
    monkeypatch.setattr(f, 'cost_check', Mock(side_effect=[35, f.SallyStop('changed'), 35, 35]))
    monkeypatch.setattr(f, 'receipt', Mock(side_effect=f.SallyStop('missing')))
    for clicks in (1, 2):
        with pytest.raises(f.SallyStop):
            f.start(nav, store, room(), f.order(dict(action='start')), 1)
        assert nav.device.click.call_count == clicks
        nav.reset_mock()


def test_daily_opt_in(monkeypatch):
    assert '锻刀' not in jp_daily.DEFAULT_STEPS
    monkeypatch.setattr(jp_daily, '_home', Mock())
    monkeypatch.setattr(jp_daily, '_record', Mock())
    dispatch = Mock(return_value=[])
    list(jp_daily.run(None, dict(steps=['锻刀'], forge_times=5, recipe_steel=100), dispatch))
    script, _, params = dispatch.call_args.args
    assert script == 'jp-forge' and params['_daily']
    assert f.order(params, True) == f.Order('preview', 5, (50, 100, 50, 50), False, False, True)


def test_daily_only_fills_gap_after_manual_start(monkeypatch, store):
    for _ in range(2):
        store.record_event('forge.started', {'count': 1})
    nav = Mock()
    job = f.order({'action': 'start'}, daily=True)
    monkeypatch.setattr(f, 'enter', Mock(side_effect=[room(), room(**{'1': {'multiple': []}})]))
    monkeypatch.setattr(f, 'leave', Mock())
    monkeypatch.setattr(f, 'screen', Mock())
    monkeypatch.setattr(f, 'space', lambda *_: 3)
    monkeypatch.setattr(f, 'available', lambda *_: [1, 2])
    monkeypatch.setattr(f, 'ready', lambda *_: [])
    mock_start = Mock(return_value='已开炉')
    monkeypatch.setattr(f, 'start', mock_start)
    assert '开炉 1 次' in list(f.execute(nav, store, job))[-1]
    mock_start.assert_called_once()


def test_recipe_only_paired_with_matching_cost(store):
    session = jp_ledger.JpLedgerSession(store, 'jp_listener')
    when = datetime.now()
    session.feed(tx('/forge', when, resource=balance(), forge={}))
    store.record_event('forge.requested', {'slot_no': 1, 'count': 1, 'recipe': [50]*4})
    session.feed(tx('/forge/start', when, **start_receipt()))
    assert f.latest(store, 'forge.started')['payload']['steel'] == 50
    session.feed(tx('/forge/start', when+timedelta(seconds=10),
                    **start_receipt(resource=balance(18, 4700))))
    assert 'steel' not in f.latest(store, 'forge.started')['payload']


def test_ready_capacity_full_never_clicks(monkeypatch, store):
    nav = Mock()
    monkeypatch.setattr(f, 'screen', Mock())
    monkeypatch.setattr(f, 'capacity', lambda *_: 0)
    with pytest.raises(f.SallyStop):
        f.collect(nav, store, room(), 1)
    nav.device.click.assert_not_called()


def test_targets_match_exact_catalog_names_only():
    job = f.order({'watch_names': '平野藤四郎、薬研藤四郎\n药研藤四郎，平野藤四郎'})
    assert list(map(f._name, job.targets)) == ['平野藤四郎', '药研藤四郎']
    assert job.watching and not f.order({}).watching
    for params in [dict(watch_names='藤四郎'), dict(watch_names=['平野藤四郎', 1]),
                   dict(watch_names='平野藤四郎', action='start', mode='ten'),
                   dict(stop_on_hit='false')]:
        with pytest.raises(f.FlowAborted):
            f.order(params)


@pytest.fixture
def watched(monkeypatch):
    from touken import notify
    calls = Mock()
    for key in ('enter', 'leave', 'screen', 'space', 'available', 'ready', 'collect', 'start'):
        monkeypatch.setattr(f, key, getattr(calls, key))
    monkeypatch.setattr(notify, 'notify', calls.notify)
    calls.space.return_value = 10
    calls.available.return_value = [1, 2]
    calls.ready.return_value = []
    return calls


@pytest.mark.parametrize('stop', [True, False])
def test_hit_after_miss_stops_or_notifies_only(store, watched, stop):
    calls = watched
    target = f._targets('平野藤四郎')[0]
    miss = f._targets('加州清光')[0]
    calls.start.side_effect = [miss, target, miss]
    calls.enter.side_effect = [dict(room(), held=i) for i in range(145, 149)]
    job = f.order(dict(action='start', single_speedup=True, watch_names='平野藤四郎',
                       times=3, stop_on_hit=stop))
    lines = list(f.execute(Mock(), store, job))
    assert calls.start.call_count == (2 if stop else 3)
    assert any('按设定收手' in line for line in lines) == stop
    calls.notify.assert_called_once()
    assert '平野藤四郎' in calls.notify.call_args.args[0]


def test_collect_hit_stops_before_spending_even_if_notification_fails(store, watched):
    watched.enter.side_effect = [room(**{'1': {'multiple': []}}), dict(room(), held=146)]
    watched.ready.return_value = [1]
    watched.collect.return_value = f._targets('加州清光')[0]
    watched.notify.side_effect = OSError()
    job = f.order(dict(action='start', watch_names='加州清光'))
    assert '开炉 0 次，收刀 1 振' in list(f.execute(Mock(), store, job))[-1]
    watched.start.assert_not_called()


def test_pending_target_avoids_parallel_forges(store, watched):
    watched.enter.side_effect = [room(), room(**{'1': {'multiple': []}})]
    watched.start.return_value = '已开炉'
    job = f.order(dict(action='start', watch_names='加州清光'))
    lines = list(f.execute(Mock(), store, job))
    assert any('下次确认' in line for line in lines)
    watched.start.assert_called_once()
    watched.collect.assert_not_called()


def test_daily_detects_manual_target_today_only(store, watched, monkeypatch):
    monkeypatch.setattr(jp_daily, '_home', Mock())
    monkeypatch.setattr(jp_daily, '_record', Mock())
    dispatch = Mock(return_value=[])
    list(jp_daily.run(None, dict(steps=['锻刀'], forge_watch_names='平野藤四郎',
                                 forge_action='start'), dispatch))
    job = f.order(dispatch.call_args.args[2], daily=True)
    session = jp_ledger.JpLedgerSession(store, 'jp_listener')
    for age in (1, 0):
        session.feed(tx('/forge/complete', datetime.now()-timedelta(days=age),
                        slot_no=1, serial_id=11+age, sword_id=31))
        assert bool(f._daily_hit(store, job)) == (age == 0)
    assert '今天已锻出目标' in list(f.execute(Mock(), store, job))[-1]
    watched.enter.assert_not_called()
    watched.notify.assert_not_called()


@pytest.mark.parametrize('held,limit,score,expected', [
    (150, 150, .999, 0), (149, 150, .999, None), (150, 160, .999, None),
    (150, 150, .9, None),
])
def test_capacity_fallback_requires_two_independent_matches(monkeypatch, held, limit, score, expected):
    from PIL import Image
    frame = Image.new('RGB', (1508, 1003))
    monkeypatch.setattr(f, 'matches', lambda *_: True)
    def read(crop):
        if crop.width == 165:
            return [('150/ 150', .904)]
        return [(str(held if crop.width in (60, 180) else limit), score)]
    monkeypatch.setattr(f.jp_ocr, 'read', read)
    if expected is None:
        with pytest.raises(f.SallyStop):
            f.capacity(frame, {'held': 150})
    else:
        assert f.capacity(frame, {'held': 150}) == expected


def test_target_collection_bad_receipt_aborts(monkeypatch, store):
    monkeypatch.setattr(f, 'screen', Mock())
    monkeypatch.setattr(f, 'capacity', lambda *_: 1)
    monkeypatch.setattr(f, 'ready', lambda *_: [1])
    monkeypatch.setattr(f, 'receipt', lambda *_: {'payload': {'slot_no': 1, 'count': 1, 'swords': []}})
    with pytest.raises(f.SallyStop, match='结果不完整'):
        f.collect(Mock(), store, room(), 1)


def test_cleanup_defaults_and_daily(monkeypatch):
    assert f.order({}).capacity_action == 'stop'
    with pytest.raises(f.FlowAborted):
        f.order(dict(capacity_action=True))
    monkeypatch.setattr(jp_daily, '_home', Mock())
    monkeypatch.setattr(jp_daily, '_record', Mock())
    dispatch = Mock(return_value=[])
    list(jp_daily.run(None, dict(steps=['锻刀'], forge_capacity_action='sugar'), dispatch))
    assert f.order(dispatch.call_args.args[2], daily=True).capacity_action == 'sugar'


def test_shortage_counts_ready_once_and_reserves_running(monkeypatch):
    job = f.order(dict(mode='ten', action='start', capacity_action='dismantle'))
    busy = room(**{'1': {'multiple': []}})
    monkeypatch.setattr(f, 'capacity', lambda im, _: im)
    assert f.shortage(0, busy, job, [1], [], 0) == 1
    assert f.shortage(1, busy, job, [1], [], 0) == 0
    assert f.shortage(9, busy, job, [], [2], 1) == 2
    assert f.shortage(9, busy, job, [], [], 1) == 0
    assert f.shortage(9, busy, job, [], [2], 0) == 0
    busy['resource']['bill'] = 8
    assert f.shortage(9, busy, job, [], [2], 1) == 0
    job = f.order(dict(action='collect', capacity_action='sugar'))
    assert f.shortage(0, room(), job, [], [2], 1) == 0


@pytest.fixture
def cleanup(monkeypatch, watched):
    from unittest.mock import MagicMock
    monkeypatch.setattr(f.jp_party, 'PartyWatch', MagicMock())
    monkeypatch.setattr(f.jp_formation_preset, '_refresh', lambda *_: {})
    monkeypatch.setattr(f, 'original_members', lambda *_: {'11'})
    monkeypatch.setattr(f, 'capacity', lambda im, state: 150 - state['held'])
    monkeypatch.setattr(f, 'space', lambda im, state: max(0, 150-state['held']-f.reserved(state)))
    monkeypatch.setattr(f, '_clear_one', watched.clear)
    watched.clear.return_value = '已核对'
    return watched


@pytest.mark.parametrize('method', ['dismantle', 'sugar'])
def test_full_collect_one_only(store, cleanup, method):
    full = dict(room(**{'1': {'multiple': []}}), held=150)
    cleanup.enter.side_effect = [full, dict(full, held=149), dict(room(), held=150)]
    cleanup.ready.side_effect = lambda im, state: [1] if state['slots'] else []
    cleanup.collect.return_value = f._targets('加州清光')[0]
    job = f.order(dict(action='collect', capacity_action=method))
    assert '收刀 1 振' in list(f.execute(Mock(), store, job))[-1]
    cleanup.clear.assert_called_once()
    cleanup.collect.assert_called_once()
    cleanup.start.assert_not_called()


def test_no_retry_when_capacity_did_not_change(store, cleanup):
    cleanup.enter.return_value = dict(room(), held=150)
    job = f.order(dict(action='start', capacity_action='dismantle'))
    with pytest.raises(f.SallyStop, match='未确认单独腾出'):
        list(f.execute(Mock(), store, job))
    cleanup.clear.assert_called_once()
    cleanup.start.assert_not_called()


def test_ten_frees_only_shortfall(store, cleanup):
    cleanup.enter.side_effect = [dict(room(), held=n) for n in (142, 141, 140)] + [
        dict(room(**{'1': {'multiple': [1]}}), held=140)]
    job = f.order(dict(action='start', mode='ten', capacity_action='sugar'))
    list(f.execute(Mock(), store, job))
    assert [call.args[-1] for call in cleanup.clear.call_args_list] == [2, 1]
    cleanup.start.assert_called_once()


def test_cleanup_protects_targets_and_later_arrivals(monkeypatch, store, tmp_path):
    from copy import deepcopy
    row = dict(serial_id=11, sword_id=31, protect=0, status=0, role_id=0, evol_num=0,
               level=1, ranbu_level=1, exp=0, ranbu_exp=0, hp=30, hp_max=30,
               horse_serial_id=None, item_id=None, artifact_serial_id1=None,
               artifact_serial_id2=None, **{f'equip_serial_id{i}': None for i in range(1, 5)})
    data = {'party': {'1': {'slot': {'1': {'serial_id': 12}}}},
            'sword': {'11': row, '12': dict(row, serial_id=12, protect=1, level=22)}}
    cfg = tmp_path / 'cfg.json'
    cfg.write_text(json.dumps({'dismantle': {'whitelist': ['平野藤四郎']}}))
    monkeypatch.setattr(f.jp_dismantle, 'STATE', tmp_path / 'state')
    monkeypatch.setattr(f.jp_formation_preset, '_refresh', lambda *_: deepcopy(data))
    nav = Mock()
    for action in ('dismantle', 'sugar'):
        job = f.order(dict(action='start', capacity_action=action))
        for allowed in (f.original_members(data, f._targets('平野藤四郎')), {'12'}):
            with pytest.raises(f.SallyStop, match='还需'):
                f._clear_one(nav, None, store, job, cfg, allowed, 2, 1)
    nav.device.click.assert_not_called()


def test_cleanup_distinguishes_previous_completion_from_uncertain(store, monkeypatch, tmp_path):
    monkeypatch.setattr(f.jp_dismantle, 'STATE', tmp_path / 'state')
    store.record_event('dismantle.completed', {})
    assert f._progress(store, 'dismantle')[0]
    f.jp_dismantle.remember('pending', 'test')
    with pytest.raises(f.SallyStop):
        f._progress(store, 'dismantle')
    store.record_event('union.pending', {})
    with pytest.raises(f.SallyStop):
        f._progress(store, 'union')
    store.record_event('union.verified', {})
    assert f._progress(store, 'union')[1]


def test_impossible_capacity_is_not_a_cleanup_trigger(monkeypatch):
    monkeypatch.setattr(f, 'matches', lambda *_: True)
    monkeypatch.setattr(f.jp_ocr, 'read', lambda *_: [('150/100', .999)])
    with pytest.raises(f.SallyStop, match='刀位上限'):
        f.capacity(Mock(), {'held': 150})


def test_forge_cleanup_preview_no_collect_or_start(store, cleanup):
    cleanup.enter.return_value = dict(room(), held=150)
    job = f.order(dict(capacity_action='dismantle'))
    list(f.execute(Mock(), store, job))
    assert cleanup.clear.call_args.args[3].action == 'preview'
    cleanup.clear.assert_called_once()
    cleanup.collect.assert_not_called()
    cleanup.start.assert_not_called()


def test_forge_dismantle_confirm_requires_fresh_progress(store, monkeypatch, tmp_path):
    from PIL import Image
    d = f.jp_dismantle
    monkeypatch.setattr(d, 'STATE', tmp_path / 'state')
    monkeypatch.setattr(d, 'label', lambda *_: True)
    monkeypatch.setattr(d.time, 'sleep', lambda _: None)
    nav = Mock()
    nav.device.screenshot.return_value = Image.new('RGB', (1508, 1003))
    def stale():
        raise f.SallyStop('记录变化')
    with pytest.raises(f.SallyStop, match='记录变化'):
        d.confirm_one(nav, '前田藤四郎', forge_check=stale)
    nav.device.click.assert_not_called()
    assert not d.STATE.exists()


def test_whitelist_does_not_expand_partial_names(tmp_path):
    cfg = tmp_path / 'test.json'
    cfg.write_text(json.dumps({'dismantle': {'whitelist': ['藤四郎', '平野藤四郎']}}))
    assert f.jp_dismantle.whitelist(cfg) == {f._targets('平野藤四郎')[0]}


def test_yesterdays_failed_cleanup_does_not_block_fresh_roster(store, tmp_path, monkeypatch):
    state = tmp_path / 'state.json'
    monkeypatch.setattr(f.jp_dismantle, 'STATE', state)
    yesterday = datetime.now()-timedelta(days=1)
    state.write_text(json.dumps(dict(date=yesterday.date().isoformat(), status='pending')))
    for event in ('union.pending', 'union.unconfirmed', 'dismantle.unconfirmed'):
        store.record_event(event, {})
    store._conn().execute('UPDATE events SET ts=?', (yesterday.timestamp(),))
    store._conn().commit()
    for kind in ('union', 'dismantle'):
        assert f._progress(store, kind) == (0, 0, 0, 0)
        store.record_event(kind+'.unconfirmed', {})
        with pytest.raises(f.SallyStop, match='未确认'):
            f._progress(store, kind)


def test_sugar_uses_split_capacity_on_two_full_frames(monkeypatch):
    from PIL import Image
    c = f.jp_composition
    im = Image.new('RGB', (1508, 1003))
    for name in ('directory', 'wait', 'leave'):
        monkeypatch.setattr(c, name, Mock())
    monkeypatch.setattr(c.time, 'sleep', lambda *_: None)
    monkeypatch.setattr(c, 'screen', Mock(return_value=im))
    monkeypatch.setattr(c, 'matches', lambda *_: True)
    monkeypatch.setattr(f, 'matches', lambda *_: True)
    monkeypatch.setattr(c.jp_party, '_sword_map', lambda *_: range(150))
    monkeypatch.setattr(c.jp_ocr, 'read', lambda crop: [('150/ 150', .904)] if crop.width == 165
                        else [('150', .99)])
    assert c.slots(Mock(), {}) == 0
    assert c.screen.call_count == 2

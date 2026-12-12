import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from panel import server  # register workflow nodes
from panel import day_conductor as dc, day_plan as dp, expedition_choices as ec
from panel.today_execution import compose_daily_plan, compose_plan, execute_today
from tests.test_day_conductor import DAY, FakeRunner, timeline


class TodayExecutionTests(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        root = Path(self.folder.name)
        self.paths = dict(state_path=root / 'conductor.json', plan_path=root / 'plan.json',
                          choices_path=root / 'choices.json')
        self.runner = FakeRunner()
        self.day = {**timeline(now=DAY + 600 * 60), 'expeditions': [], 'runs': [],
                    'expedition_suggestions': [{'team_no': 4, 'map_code': 'B2',
                        'start_min': 600, 'duration_min': 180,
                        'formation_id': 'preset', 'formation_name': '我的远征队',
                        'formation_signature': 'unchanged'}]}
        self.day['activity']['target_runs'] = 8
        self.cfg = patch('panel.scheduler.load_config', return_value={'automation': {}, 'state': {}})
        self.cfg.start()
        self.addCleanup(self.cfg.stop)

    def execute(self):
        return execute_today(self.runner, lambda: self.day, lambda: {}, **self.paths)

    def test_adopts_expeditions_raid_and_daily_once_and_survives_reload(self):
        self.execute()
        plan = dp.load_plan(self.paths['plan_path'])
        state = dc.load_state(self.paths['state_path'])
        self.assertEqual([b['kind'] for b in plan['blocks']], ['raid', 'daily'])
        self.assertEqual(plan['blocks'][0]['runs'], 8)
        self.assertGreater(plan['blocks'][0]['start_min'], 600)
        self.assertTrue(plan['blocks'][1]['after_raids'])
        self.assertTrue(state['blocks'][1]['after_raids'])
        forced = ec.load_choice_sets(self.paths['choices_path'])[1]
        self.assertEqual(len(forced), 1)
        self.assertEqual(next(iter(forced.values()))['formation_signature'], 'unchanged')
        original = {p: p.read_bytes() for p in self.paths.values()}
        self.day['now'] += 1800
        self.day['expedition_suggestions'][0]['start_min'] += 30
        self.execute()
        self.assertEqual({p: p.read_bytes() for p in self.paths.values()}, original)
        self.assertEqual(self.runner.calls, [])

    def test_daily_only_without_activity(self):
        self.day['activity'] = None
        self.day['expedition_suggestions'] = []
        self.execute()
        self.assertEqual(dp.load_plan(self.paths['plan_path'])['blocks'],
                         [{'start_min': 600, 'kind': 'daily'}])

    def test_already_completed_daily_is_not_repeated(self):
        self.day['runs'] = [{'script': 'daily', 'status': 'completed', 'started_at': DAY + 3600}]
        self.execute()
        self.assertEqual([b['kind'] for b in dp.load_plan(self.paths['plan_path'])['blocks']], ['raid'])

    def test_busy_and_interrupted_jobs_do_not_enable_anything(self):
        self.runner.is_running = True
        with self.assertRaisesRegex(ValueError, '正在执行'):
            self.execute()
        self.assertFalse(any(p.exists() for p in self.paths.values()))
        self.runner.is_running = False
        dc._save({'version': 2, 'day_start': DAY, 'enabled': False,
                  'blocks': [{'kind': 'raid', 'start_min': 600, 'runs': 26,
                              'status': 'interrupted', 'run_id': 'old'}]}, self.paths['state_path'])
        with self.assertRaisesRegex(ValueError, '中断'):
            self.execute()
        self.assertFalse(self.paths['choices_path'].exists())

    def test_invalid_settings_do_not_write_expeditions(self):
        with patch.object(dc, 'workflow_spec', side_effect=ValueError('设置不完整')):
            with self.assertRaisesRegex(ValueError, '设置不完整'):
                self.execute()
        self.assertFalse(any(p.exists() for p in self.paths.values()))

    def test_failed_save_restores_original_files_and_keeps_backup(self):
        for path in self.paths.values():
            path.write_text('null\n', encoding='utf-8')
        original = {p: p.read_bytes() for p in self.paths.values()}
        with patch.object(ec, '_write_sets', side_effect=OSError('disk full')):
            with self.assertRaisesRegex(ValueError, '原来的安排已保留'):
                self.execute()
        self.assertEqual({p: p.read_bytes() for p in self.paths.values()}, original)
        self.assertEqual(self.paths['plan_path'].with_suffix('.json.bak').read_bytes(), original[self.paths['plan_path']])

    def test_saved_arrangements_are_kept_and_daily_follows_them(self):
        self.day['expedition_suggestions'] = []
        old = dp.save_plan(DAY, DAY + 24 * 3600,
                           [{'start_min': 620, 'kind': 'raid', 'runs': 4}], self.paths['plan_path'])
        plan = compose_plan(self.day, old, {})
        self.assertEqual(plan['blocks'][0], old['blocks'][0])
        self.assertEqual(plan['blocks'][1], {'start_min': 648, 'kind': 'daily', 'after_raids': True})

    def test_daily_waits_for_all_raid_blocks_even_while_parked(self):
        self.execute()
        state = dc.load_state(self.paths['state_path'])
        state['blocks'][0].update(status='running', run_id='parked')
        dc._save(state, self.paths['state_path'])
        with patch('panel.workflow_waits.resume_due'), patch('panel.workflow_waits.load', return_value={
                'parked': {'status': 'waiting'}}):
            dc.tick(DAY + 900 * 60, self.runner, lambda: self.day, lambda: {}, 'config.json',
                    lambda *args: None, self.paths['state_path'], self.paths['plan_path'])
        self.assertEqual(self.runner.calls, [])
        state['blocks'][0]['status'] = 'ended'
        dc._save(state, self.paths['state_path'])
        with patch('panel.workflow_waits.resume_due'), patch('panel.workflow_waits.load', return_value={}):
            # Actual completion beats the estimated clock: daily starts immediately.
            dc.tick(DAY + 615 * 60, self.runner, lambda: self.day, lambda: {}, 'config.json',
                    lambda *args: None, self.paths['state_path'], self.paths['plan_path'])
        self.assertEqual(self.runner.calls[0][0], 'daily')

    def test_unified_today_uses_daily_preset_without_extra_raid_and_waits_for_departure(self):
        preset = {'id': 'builtin-daily', 'name': '一键日课', 'after': 'logout',
                  'daily_mode': True, 'nodes': [{'type': 'signin', 'params': {}, 'on_error': 'stop'}]}
        self.day['expeditions'] = [{'key': 'running:5:C4', 'kind': 'running', 'will_run': True, 'state': 'running', 'time_min': 500}]
        self.day['expedition_suggestions'].append({'team_no': 5, 'map_code': 'C4', 'start_min': 900, 'duration_min': 480})
        with patch.object(dc.workflow, 'find_preset', return_value=preset):
            execute_today(self.runner, lambda: self.day, lambda: {}, daily_preset=preset, **self.paths)
            plan = dp.load_plan(self.paths['plan_path'])
            self.assertEqual(plan['blocks'], [{'kind': 'workflow', 'workflow_id': 'builtin-daily', 'start_min': 600}])
            state = dc.load_state(self.paths['state_path'])
            keys = list(ec.load_choice_sets(self.paths['choices_path'])[1])
            with patch('panel.scheduler.due_jobs', return_value=[{'key': keys[0]}]), patch('panel.workflow_waits.resume_due'), patch('panel.workflow_waits.load', return_value={}), patch(
                    'panel.scheduler.load_config', return_value={'automation': {'slot_states': {
                        keys[0]: {'state': 'ready', 'expires_at': self.day['now'] + 30}}}}):
                dc.tick(self.day['now'], self.runner, lambda: self.day, lambda: {}, 'config.json',
                        lambda *args: None, self.paths['state_path'], self.paths['plan_path'])
                self.assertEqual(self.runner.calls, [])
                with patch('panel.scheduler.load_config', return_value={'automation': {'slot_states': {
                        keys[0]: {'state': 'dispatched'}}}}):
                    dc.tick(self.day['now'], self.runner, lambda: self.day, lambda: {}, 'config.json',
                            lambda *args: None, self.paths['state_path'], self.paths['plan_path'])
            self.assertEqual(self.runner.calls[0][0], 'workflow')
            self.assertEqual(self.runner.calls[0][2]['workflow_id'], 'builtin-daily')

    def test_unified_failed_departure_does_not_stop_daily(self):
        preset = {'id': 'builtin-daily', 'name': '一键日课', 'nodes': [{'type': 'signin', 'params': {}}]}
        with patch.object(dc.workflow, 'find_preset', return_value=preset):
            execute_today(self.runner, lambda: self.day, lambda: {}, daily_preset=preset, **self.paths)
        state = dc.load_state(self.paths['state_path'])
        key = next(iter(ec.load_choice_sets(self.paths['choices_path'])[1]))
        # 老版本的等待名单也不能连带停止无关任务。
        state['initial_expedition_keys'] = [key]
        dc._save(state, self.paths['state_path'])
        with patch('panel.workflow_waits.resume_due'), patch('panel.workflow_waits.load', return_value={}), patch(
                'panel.scheduler.load_config', return_value={'automation': {'slot_states': {key: {'state': 'failed_unknown'}}}}), patch.object(
                dc.workflow, 'find_preset', return_value=preset):
            dc.tick(self.day['now'], self.runner, lambda: self.day, lambda: {}, 'config.json',
                    lambda *args: None, self.paths['state_path'], self.paths['plan_path'])
        self.assertTrue(dc.load_state(self.paths['state_path'])['enabled'])
        self.assertEqual(self.runner.calls[0][0], 'workflow')

    def test_unified_daily_start_time_and_opt_out_preserve_existing_departures(self):
        from panel.today_execution import compose_daily_plan
        preset = {'id': 'builtin-daily', 'name': '一键日课', 'nodes': [{'type': 'signin', 'params': {}}],
                  'daily_ui': {'startTime': '11:00', 'plannedExpeditions': False}}
        self.assertEqual(compose_daily_plan(self.day, preset)['blocks'][0]['start_min'], 660)
        with patch.object(dc.workflow, 'find_preset', return_value=preset):
            execute_today(self.runner, lambda: self.day, lambda: {}, daily_preset=preset, **self.paths)
        self.assertEqual(ec.load_choice_sets(self.paths['choices_path'])[1], {})
        self.assertNotIn('initial_expedition_keys', dc.load_state(self.paths['state_path']))

    def test_recommended_runs_are_refreshed_when_today_is_armed(self):
        preset = {'id': 'builtin-daily', 'name': '日课', 'nodes': [{'type': 'raid', 'params': {'runs': 3}}],
                  'daily_ui': {'useRecommendedRuns': True, 'plannedExpeditions': False}}
        self.day['suggestions'] = [{'runs': 5}, {'runs': 7}]
        with patch.object(dc.workflow, 'find_preset', return_value=preset):
            execute_today(self.runner, lambda: self.day, lambda: {}, daily_preset=preset, **self.paths)
            state = dc.load_state(self.paths['state_path'])
            self.assertEqual(state['blocks'][0]['daily_recommended_runs'], 12)
            with patch('panel.workflow_waits.resume_due'), patch('panel.workflow_waits.load', return_value={}):
                dc.tick(self.day['now'], self.runner, lambda: self.day, lambda: {}, 'config.json',
                        lambda *args: None, self.paths['state_path'], self.paths['plan_path'])
        self.assertEqual(self.runner.calls[0][2]['daily_recommended_runs'], 12)
        self.assertEqual(preset['nodes'][0]['params']['runs'], 3)

    def test_missing_recommendation_does_not_arm_or_adopt_departures(self):
        preset = {'id': 'builtin-daily', 'nodes': [{'type': 'raid', 'params': {}}],
                  'daily_ui': {'useRecommendedRuns': True}}
        self.day['suggestions'] = []
        with self.assertRaisesRegex(ValueError, '建议圈数'):
            execute_today(self.runner, lambda: self.day, lambda: {}, daily_preset=preset, **self.paths)
        self.assertFalse(any(p.exists() for p in self.paths.values()))

    def test_ledger_endpoint_is_blocked(self):
        from fastapi.testclient import TestClient
        with patch.object(server, '_ledger_mode', return_value=True):
            self.assertEqual(TestClient(server.app).post('/api/today/execute').status_code, 403)


    def test_existing_daily_is_moved_after_new_raid_suggestions(self):
        self.day['expedition_suggestions'] = []
        old = dp.save_plan(DAY, None,
                           [{'start_min': 600, 'kind': 'daily'}], self.paths['plan_path'])
        plan = compose_plan(self.day, old, {})
        self.assertEqual([b['kind'] for b in plan['blocks']], ['raid', 'daily'])
        self.assertEqual(plan['blocks'][1]['start_min'], 656)
        self.assertTrue(plan['blocks'][1]['after_raids'])
        self.assertEqual(plan['event_end_at'], self.day['activity']['event_end_at'])

    def test_completed_old_raid_is_not_replayed_from_saved_plan(self):
        self.day['expedition_suggestions'] = []
        self.day['activity']['target_runs'] = 0
        old = dp.save_plan(DAY, DAY + 24 * 3600,
                           [{'start_min': 500, 'kind': 'raid', 'runs': 8}], self.paths['plan_path'])
        state = {'blocks': [{'kind': 'raid', 'start_min': 500, 'status': 'ended'}]}
        plan = compose_plan(self.day, old, {}, state)
        self.assertEqual(plan['blocks'], [{'kind': 'daily', 'start_min': 600}])

    def test_paused_expeditions_do_not_prevent_todays_arrangements(self):
        with patch('panel.scheduler.load_config', return_value={
                'automation': {'paused_until': '2999-01-01 00:00:00'}}):
            self.execute()
        self.assertTrue(dc.load_state(self.paths['state_path'])['enabled'])
        self.assertTrue(self.paths['choices_path'].exists())

    def test_new_raid_collision_with_planned_dispatch_does_not_save(self):
        dp.save_plan(DAY, DAY + 24 * 3600,
                     [{'start_min': 600, 'kind': 'raid', 'runs': 8}], self.paths['plan_path'])
        with self.assertRaisesRegex(ValueError, '会撞上'):
            self.execute()
        self.assertFalse(self.paths['choices_path'].exists())


    def test_next_game_day_gets_a_new_receipt_and_old_expeditions_are_kept(self):
        self.execute()
        original_forced = ec.load_choice_sets(self.paths['choices_path'])[1]
        self.day['day_start'] += 86400
        self.day['now'] += 86400
        self.day['activity']['event_end_at'] += 86400
        self.execute()
        state = dc.load_state(self.paths['state_path'])
        self.assertEqual(state['day_start'], DAY + 86400)
        forced = ec.load_choice_sets(self.paths['choices_path'])[1]
        self.assertEqual(len(forced), 2)
        self.assertTrue(set(original_forced).issubset(forced))

    def test_unified_plan_adopts_generic_activity_suggestions(self):
        """一键执行/autoExecutePlan 同一条 unified 链路吃进非代币活动建议。"""
        self.day['activity'] = None
        self.day['suggestions'] = [{
            'start_min': 700, 'duration_min': 30, 'runs': 6, 'note': '',
            'script': 'edocastle', 'label': '江户城潜入调查',
            'event_key': 'evt-edocastle', 'basis': 'saved'}]
        self.day['gameplay_options'] = [{
            'script': 'edocastle', 'label': '江户城潜入调查', 'available': True,
            'event_key': 'evt-edocastle', 'end_at': None}]
        preset = {'id': 'builtin-daily', 'name': '一键日课',
                  'nodes': [{'type': 'signin', 'params': {}}],
                  'daily_ui': {'startTime': '03:20'}}
        settings = {'params': {'edocastle': {'team_no': '2', 'runs': 6}}}
        with patch.object(dc.workflow, 'find_preset', return_value=preset), \
                patch.object(server, '_load_panel_settings', return_value=settings):
            result = execute_today(self.runner, lambda: self.day, lambda: {},
                                   daily_preset=preset, **self.paths)
        plan = dp.load_plan(self.paths['plan_path'])
        # 03:20 早于现在（10:00），日课块按既有口径顺到次日凌晨窗口
        self.assertEqual(plan['blocks'], [
            {'start_min': 700, 'kind': 'activity', 'script': 'edocastle',
             'event_key': 'evt-edocastle', 'runs': 6},
            {'kind': 'workflow', 'workflow_id': 'builtin-daily', 'start_min': 1640}])
        state = dc.load_state(self.paths['state_path'])
        activity_state = next(b for b in state['blocks'] if b['kind'] == 'activity')
        self.assertEqual(activity_state['label'], '江户城潜入调查 6 次')
        self.assertEqual(activity_state['status'], 'pending')
        self.assertIn('江户城潜入调查 6 次', result['message'])

    def test_unified_plan_keeps_daily_only_without_suggestions(self):
        self.day['activity'] = None
        self.day['suggestions'] = None
        preset = {'id': 'builtin-daily', 'name': '一键日课',
                  'nodes': [{'type': 'signin', 'params': {}}],
                  'daily_ui': {'startTime': ''}}
        with patch.object(dc.workflow, 'find_preset', return_value=preset):
            result = execute_today(self.runner, lambda: self.day, lambda: {},
                                   daily_preset=preset, **self.paths)
        plan = dp.load_plan(self.paths['plan_path'])
        self.assertEqual(plan['blocks'], [
            {'kind': 'workflow', 'workflow_id': 'builtin-daily', 'start_min': 600}])
        self.assertNotIn('还收下', result['message'])

    def test_automatic_activity_does_not_also_queue_its_recommendation(self):
        self.day['suggestions'] = [
            {'script': 'hyakki', 'start_min': 700, 'runs': 3, 'event_key': 'hyakki-test'},
            {'script': 'osaka', 'start_min': 750, 'runs': 2, 'event_key': 'osaka-test'},
        ]
        preset = {'nodes': [{'type': 'auto_activity', 'params': {}}], 'daily_ui': {}}
        plan = compose_daily_plan(self.day, preset)
        self.assertEqual([b['script'] for b in plan['blocks'] if b['kind'] == 'activity'], ['osaka'])

    def test_compose_plan_adopts_generic_suggestion_once(self):
        self.day['suggestions'] = [{
            'start_min': 700, 'duration_min': 30, 'runs': 6, 'note': '',
            'script': 'edocastle', 'label': '江户城潜入调查',
            'event_key': 'evt-edocastle', 'basis': 'saved'}]
        plan = compose_plan(self.day, None, {})
        adopted = [b for b in plan['blocks'] if b['kind'] == 'activity']
        self.assertEqual(adopted, [{'start_min': 700, 'kind': 'activity',
                                    'script': 'edocastle', 'event_key': 'evt-edocastle',
                                    'runs': 6}])
        # 手动已排同玩法的不再重复收
        old = dp.save_plan(DAY, None, [
            {'start_min': 650, 'kind': 'activity', 'script': 'edocastle',
             'event_key': 'evt-edocastle', 'runs': 3}], self.paths['plan_path'])
        plan = compose_plan(self.day, old, {})
        adopted = [b for b in plan['blocks'] if b['kind'] == 'activity']
        self.assertEqual(len(adopted), 1)
        self.assertEqual(adopted[0]['runs'], 3)

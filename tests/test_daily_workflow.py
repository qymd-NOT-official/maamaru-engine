"""默认日课、旧流程投影/回滚和结束动作契约。所有游戏和电源动作均使用替身。"""
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from test_workflow import _FakeAgent, _node, workflow
from panel import server
from panel.daily_workflow import make_template
from touken.flows.daily import DailyMixin


class DailyWorkflowTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.status = patch.object(workflow, "STATUS_DIR", self.root)
        self.status.start()
        self.addCleanup(self.status.stop)
        self.settings = patch.object(server, "_load_panel_settings", return_value={})
        self.settings.start()
        self.addCleanup(self.settings.stop)

    def run_plan(self, nodes, after="none", agent=None, daily_mode=False):
        agent = agent or _FakeAgent()
        with patch.object(workflow, "_finale", return_value=iter(())):
            messages = list(workflow.run_workflow("fake.json", nodes, lambda _: agent,
                                                 after=after, daily_mode=daily_mode))
        return agent, messages

    def test_osaka_daily_api_save_reloads_execution_and_checklist_together(self):
        from fastapi.testclient import TestClient
        node = _node("osaka", params={"team_no": "3", "floors": 60, "select_floor": True, "target_floor": 88})
        body = {"id": "builtin-daily", "name": "一键日课", "daily_mode": True,
                "parameter_version": 1, "nodes": [node], "after": "none",
                "daily_ui": {"startTime": "", "useRecommendedRuns": False,
                             "rows": [{"id": "activity", "label": "当期活动", "enabled": True, "nodes": [node]}]}}
        workflow.save_presets([body])
        client = TestClient(server.app)
        result = client.put("/api/workflows/builtin-daily", json=body)
        self.assertEqual(result.status_code, 200)
        self.assertEqual(result.json()["preset"]["daily_ui"], body["daily_ui"])
        reloaded = workflow.load_presets()[0]
        self.assertEqual(reloaded["nodes"], [node])
        self.assertEqual(reloaded["daily_ui"], body["daily_ui"])
        reopened = next(p for p in client.get("/api/workflows").json()["presets"] if p["id"] == "builtin-daily")
        self.assertEqual(reopened["nodes"], [node])
        self.assertEqual(reopened["daily_ui"], body["daily_ui"])

    def test_builtin_is_read_only_until_saved_and_copy_keeps_daily_behavior(self):
        default = workflow.list_presets()[0]
        self.assertEqual(default["id"], workflow.DAILY_PRESET_ID)
        self.assertEqual(default["after"], "none")
        self.assertTrue(default["daily_mode"])
        self.assertFalse((self.root / "workflows.json").exists())
        types = [n["type"] for n in default["nodes"]]
        self.assertEqual(types, ["login", "signin", "free_gift", "practice", "expedition",
                                 "naihanka", "forge", "dismantle", "synthesize", "daily_sortie",
                                 "daily_repair", "sugar", "task_rewards", "inbox_scan", "snapshot",
                                 "ledger_sync"])
        copy = workflow.create_preset({**default, "name": "我的日课"})
        self.assertNotEqual(copy["id"], default["id"])
        self.assertTrue(copy["daily_mode"])
        workflow.update_preset(default["id"], {**default, "name": "早课", "after": "logout"})
        self.assertEqual(workflow.find_preset(default["id"])["after"], "logout")
        self.assertEqual(workflow.find_preset(copy["id"])["after"], "none")
        with self.assertRaises(workflow.WorkflowError):
            workflow.delete_preset(default["id"])

    def test_daily_checklist_retains_disabled_parameters_and_discards_stale_projection(self):
        nodes = [_node("practice")]
        ui = {"startTime": "08:00", "rows": [
            {"id": "practice", "label": "演练", "enabled": True, "nodes": nodes},
            {"id": "sugar", "label": "炼糖", "enabled": False, "nodes": [_node("sugar")]},
        ]}
        saved = workflow.create_preset({"name": "日课设置", "nodes": nodes, "daily_ui": ui})
        self.assertEqual(workflow.find_preset(saved["id"])["daily_ui"], ui)
        renamed = workflow.update_preset(saved["id"], {"name": "早课"})
        self.assertEqual(renamed["daily_ui"], ui)
        changed = workflow.update_preset(saved["id"], {"nodes": [_node("signin")]})
        self.assertIsNone(changed["daily_ui"])

    def test_daily_bootstrap_is_automatic_and_legacy_resume_keeps_node_positions(self):
        preset = {"id": "builtin-daily", "name": "日课", "daily_mode": True,
                  "nodes": [_node("login"), _node("signin")], "after": "none"}
        params = {"workflow_id": "builtin-daily"}
        with patch.object(workflow, "find_preset", return_value=preset), patch.object(
                workflow, "run_workflow", return_value=iter(())) as run:
            list(server._build_workflow("fake.json", params))
            self.assertEqual([n['type'] for n in run.call_args.args[1]], ['boot_emulator', 'login', 'signin'])
            self.assertEqual(params['daily_bootstrap_version'], 1)
            legacy = {"workflow_id": "builtin-daily", "workflow_resume": {"index": 1},
                      "workflow_preset_signature": params['workflow_preset_signature']}
            list(server._build_workflow("fake.json", legacy))
            self.assertEqual([n['type'] for n in run.call_args.args[1]], ['login', 'signin'])

    def test_daily_recommendation_always_enables_ticket_refill_in_worker(self):
        preset = {'id': 'builtin-daily', 'name': '日课', 'nodes': [_node('raid', params={'runs':3, 'auto_refill':False})]}
        with patch.object(workflow, 'find_preset', return_value=preset), patch.object(
                workflow, 'run_workflow', return_value=iter(())) as run:
            list(server._build_workflow('fake.json', {'workflow_id': 'builtin-daily', 'daily_recommended_runs': 12}))
            raid = next(n for n in run.call_args.args[1] if n['type'] == 'raid')
            self.assertEqual(raid['params']['runs'], 12)
            self.assertIs(raid['params']['auto_refill'], True)
        self.assertFalse(preset['nodes'][0]['params']['auto_refill'])

    def test_template_imports_selected_steps_and_day_specific_parameters(self):
        saved = {"params": {"daily": {"steps": ["演练", "锻刀", "出阵"], "after": "shutdown",
                    "sortie_mode": "yosari", "yosari_runs": 8, "team_no": "2"}}}
        template = make_template(saved, {"daily": {"forge_times": 5}}, server._DAILY_STEPS)
        self.assertEqual([n["type"] for n in template["nodes"]],
                         ["practice", "forge", "daily_sortie", "ledger_sync"])
        self.assertEqual(template["nodes"][0]["params"], {})
        self.assertEqual(template["nodes"][1]["params"], {"times": 5})
        self.assertEqual(template["nodes"][2]["params"]["yosari_runs"], 8)
        self.assertEqual(template["after"], "shutdown")

    def test_repair_step_in_default_template_between_sortie_and_rewards(self):
        template = make_template({"params": {}}, {}, server._DAILY_STEPS)
        types = [n["type"] for n in template["nodes"]]
        self.assertEqual(types.index("daily_repair"),
                         types.index("daily_sortie") + 1)
        self.assertLess(types.index("daily_repair"), types.index("task_rewards"))

    def test_repair_step_not_forced_into_old_saved_steps(self):
        # 存量用户：已保存的步骤清单里没有「手入」，模板不会替他们加上
        # （安全默认不自动执行新步骤）；默认清单（新用户）才含它。
        old_saved = {"params": {"daily": {
            "steps": ["登录", "签到", "出阵", "任务奖励"]}}}
        template = make_template(old_saved, {}, server._DAILY_STEPS)
        self.assertNotIn("daily_repair", [n["type"] for n in template["nodes"]])

    def test_sugar_step_in_default_template_between_repair_and_rewards(self):
        template = make_template({"params": {}}, {}, server._DAILY_STEPS)
        types = [n["type"] for n in template["nodes"]]
        self.assertEqual(types.index("sugar"),
                         types.index("daily_repair") + 1)
        self.assertLess(types.index("sugar"), types.index("task_rewards"))
        sugar = next(n for n in template["nodes"] if n["type"] == "sugar")
        # 日课炼糖不加新参数：习合上锁保护/七级跳过全在 sugar_stream 里
        self.assertEqual(sugar["params"], {})

    def test_sugar_step_not_forced_into_old_saved_steps(self):
        old_saved = {"params": {"daily": {
            "steps": ["登录", "签到", "出阵", "任务奖励"]}}}
        template = make_template(old_saved, {}, server._DAILY_STEPS)
        self.assertNotIn("sugar", [n["type"] for n in template["nodes"]])

    def test_default_step_list_has_sugar_after_repair_before_rewards(self):
        field = next(f for f in server._SCRIPTS["daily"]["params"]
                     if f["key"] == "steps")
        self.assertEqual(field["default"].index("炼糖"),
                         field["default"].index("手入") + 1)
        self.assertLess(field["default"].index("炼糖"),
                        field["default"].index("任务奖励"))

    def test_saved_daily_steps_pass_through_and_default_list_has_repair(self):
        # 面板执行层同理：老用户保存的 steps 原样下发（不强行塞手入）；
        # 没保存过的新用户拿到默认清单，手入紧跟出阵、在任务奖励之前。
        with patch("panel.scheduler.load_config",
                   return_value={"common_plan": []}):
            steps, _, _, _, _ = server._daily_plan_inputs(
                {"steps": ["登录", "出阵", "任务奖励"]})
        self.assertEqual(steps, ["登录", "出阵", "任务奖励"])
        field = next(f for f in server._SCRIPTS["daily"]["params"]
                     if f["key"] == "steps")
        self.assertEqual(field["options"], server._DAILY_STEPS)
        self.assertEqual(field["default"], server._DAILY_STEPS)
        self.assertEqual(field["default"].index("手入"),
                         field["default"].index("出阵") + 1)
        self.assertLess(field["default"].index("手入"),
                        field["default"].index("任务奖励"))

    def test_daily_repair_node_runs_daily_step_without_speedup_params(self):
        from touken.flows.report_judge import _repair_report_status
        defn = server._workflow.NODE_REGISTRY["daily_repair"]
        self.assertTrue(defn["template_only"])
        self.assertEqual(defn["detail"], [_repair_report_status])
        agent = Mock()
        agent._daily_repair_step.return_value = iter(["[日课] ✓ 没有伤刀要修，本步跳过"])
        messages = list(defn["run"](agent, {"speedup_teams": ["部队三"]}, None))
        agent._daily_repair_step.assert_called_once_with()
        self.assertTrue(any("没有伤刀" in m for m in messages))

    def test_ledger_sync_appended_last_and_can_opt_out(self):
        template = make_template({"params": {"daily": {"steps": ["登录"]}}},
                                 {}, server._DAILY_STEPS)
        self.assertEqual(template["nodes"][-1]["type"], "ledger_sync")
        self.assertNotIn("on_error", template["nodes"][-1])

        off = make_template({"params": {"daily": {"steps": ["登录"],
                                                  "ledger_sync": False}}},
                            {}, server._DAILY_STEPS)
        self.assertNotIn("ledger_sync",
                         [n["type"] for n in off["nodes"]])

    def test_ledger_sync_node_writes_then_burns(self):
        from touken import youzu_log
        run = server._workflow.NODE_REGISTRY["ledger_sync"]["run"]
        log_file = self.root / "pulled.log"
        log_file.write_text("x", encoding="utf-8")
        agent = Mock()
        agent.device.adb_path = "adb"
        agent.device.adb_address = "127.0.0.1:16384"
        with patch.object(youzu_log, "pull_log", return_value=log_file), \
             patch.object(youzu_log, "write_ledger",
                          return_value={"observations_written": 2,
                                        "changes_written": 5}) as write:
            messages = list(run(agent, {}, None))
        write.assert_called_once()
        self.assertFalse(log_file.exists())  # 原档阅后即焚
        self.assertTrue(any("收支 5 条" in m for m in messages))

    def test_ledger_sync_node_failure_never_breaks_daily(self):
        from touken import youzu_log
        run = server._workflow.NODE_REGISTRY["ledger_sync"]["run"]
        agent = Mock()
        agent.device.adb_path = "adb"
        agent.device.adb_address = "127.0.0.1:16384"
        with patch.object(youzu_log, "pull_log",
                          side_effect=RuntimeError("adb 炸了")):
            messages = list(run(agent, {}, None))
        self.assertTrue(any("账本同步失败" in m and "adb 炸了" in m
                            for m in messages))

    def test_template_uses_saved_forge_values_without_leaking_them_into_sortie(self):
        saved = {"params": {"daily": {
            "steps": ["锻刀", "出阵"], "forge_times": 7,
            "recipe_charcoal": 333, "recipe_steel": 444,
            "recipe_coolant": 555, "recipe_whetstone": 666,
            "sortie_mode": "sortie", "chapter": 2, "map_no": 3,
        }}}
        template = make_template(
            saved, {"daily": {"forge_times": 5}}, server._DAILY_STEPS)
        forge = next(n for n in template["nodes"] if n["type"] == "forge")
        sortie = next(n for n in template["nodes"]
                      if n["type"] == "daily_sortie")
        self.assertEqual(forge["params"], {
            "times": 7, "recipe_charcoal": 333, "recipe_steel": 444,
            "recipe_coolant": 555, "recipe_whetstone": 666,
        })
        self.assertEqual(sortie["params"], {
            "sortie_mode": "sortie", "chapter": 2, "map_no": 3,
        })

    def test_legacy_last_logout_projects_without_writing_then_backs_up_on_save(self):
        path = self.root / "workflows.json"
        original = json.dumps({"presets": [{"id": "old", "name": "旧流程", "nodes": [
            _node("signin"), _node("logout", params={"mode": "sleep"})]}]})
        path.write_text(original, encoding="utf-8")
        projected = workflow.find_preset("old")
        self.assertEqual(projected["after"], "sleep")
        self.assertEqual([n["type"] for n in projected["nodes"]], ["signin"])
        self.assertEqual(path.read_text(encoding="utf-8"), original)
        workflow.update_preset("old", projected)
        self.assertEqual(path.with_suffix(".json.bak").read_text(encoding="utf-8"), original)
        # Restoring the backup re-opens with the same meaning and order.
        path.write_bytes(path.with_suffix(".json.bak").read_bytes())
        self.assertEqual(workflow.find_preset("old"), projected)

    def test_middle_logout_is_never_reordered_and_conflicting_finish_is_rejected(self):
        nodes = [_node("logout"), _node("signin")]
        old = workflow.present_preset({"id": "old", "name": "旧", "nodes": nodes})
        self.assertEqual(old["nodes"], nodes)
        self.assertEqual(old["after"], "none")
        with self.assertRaises(workflow.WorkflowError):
            workflow.create_preset({"name": "重复下班", "nodes": nodes, "after": "sleep"})
        with self.assertRaises(workflow.WorkflowError):
            workflow.create_preset({"name": "非法", "nodes": [_node("signin")], "after": "shutdown_pc"})

    def test_failed_atomic_replace_leaves_original_and_backup_intact(self):
        preset = workflow.create_preset({"name": "原版", "nodes": [_node("signin")]})
        path = self.root / "workflows.json"
        original = path.read_bytes()
        with patch.object(workflow.os, "replace", side_effect=OSError("disk unavailable")):
            with self.assertRaises(OSError):
                workflow.update_preset(preset["id"], {"name": "新版"})
        self.assertEqual(path.read_bytes(), original)
        self.assertEqual(path.with_suffix(".json.bak").read_bytes(), original)

    def test_finish_modes_call_exact_flags_and_skip_navigation(self):
        for mode in ("none", "logout", "shutdown", "sleep"):
            with self.subTest(mode=mode):
                agent, messages = self.run_plan([_node("signin")], after=mode)
                calls = [c for c in agent.calls if c[0] == "logout_stream"]
                if mode == "none":
                    self.assertFalse(calls)
                    self.assertTrue(any(c[0] == "quick_peek" for c in agent.calls))
                else:
                    self.assertEqual(calls[0][2], {"kill_game": True,
                        "close_emulator": mode in ("shutdown", "sleep"), "sleep_pc": False})
                    if mode == "sleep":
                        self.assertEqual(calls[1][2], {"kill_game": False, "close_emulator": False, "sleep_pc": True})
                    else:
                        self.assertEqual(len(calls), 1)
                    self.assertFalse(any(c[0] == "quick_peek" for c in agent.calls))

    def test_recovered_failure_reaches_finish_but_lost_control_does_not(self):
        """翻车智能（2026-10-20 老大亲定）：翻车但回得去本丸 = 后续照跑，
        结束后的安排也照常执行；回本丸失败（现场失控）才一刀切不许下班。"""
        agent = _FakeAgent({"signin_stream": ["[fake] ✗ 失败"]})
        self.run_plan([_node("signin")], after="sleep", agent=agent)
        self.assertTrue(any(c[0] == "logout_stream" for c in agent.calls))

        class LostAgent(_FakeAgent):
            def __init__(self, script=None):
                super().__init__(script)
                self.current_location = "迷子"

            def navigate_to_stream(self, target):
                yield "[fake] 回不去本丸"

        agent = LostAgent({"signin_stream": ["[fake] ✗ 失败"]})
        # 现场失控收摊会抛 WorkflowFailed（断点交给面板续跑），且不许下班
        with self.assertRaises(workflow.WorkflowFailed):
            self.run_plan([_node("signin")], after="sleep", agent=agent)
        self.assertFalse(any(c[0] == "logout_stream" for c in agent.calls))

    def test_daily_uses_own_practice_settings_expedition_and_snapshot(self):
        agent = _FakeAgent()
        agent._daily_expedition_step = Mock(return_value=iter(["✓"]))
        agent._closing_snapshot_stream = Mock(return_value=iter(["✓"]))
        agent._dismantle_step = Mock(return_value=iter(["✓"]))
        with patch.object(server, "_load_panel_settings", return_value={"params": {
                "practice": {"team_no": "4", "formation_mode": "auto", "formation": "横队阵"}}}), \
             patch("panel.scheduler.load_config", return_value={"common_plan": []}):
            self.run_plan([_node("practice", params={"team_no": "4", "formation_mode": "auto", "formation": "横队阵"}), _node("expedition"), _node("forge", params={"times": 5}),
                           _node("dismantle"), _node("snapshot")], agent=agent, daily_mode=True)
        call = next(c for c in agent.calls if c[0] == "practice_stream")
        self.assertEqual(call[2], {"dry_run": False, "team_no": 4, "formation_mode": "auto", "formation": "横队阵"})
        agent._daily_expedition_step.assert_called_once_with([])
        agent._closing_snapshot_stream.assert_called_once_with(True)
        agent._dismantle_step.assert_called_once_with()

    def test_daily_practice_reuses_the_normal_preset_team_resolver(self):
        agent = _FakeAgent()

        def choose_preset(_agent, params, default=3):
            self.assertEqual(params["team_no"], "preset:pf1")
            yield "[部队预设] 已套用"
            return 4

        with patch.object(server, "_load_panel_settings", return_value={
                "params": {"practice": {"team_no": "preset:pf1"}}}), \
             patch.object(server, "_team_with_preset_stream", choose_preset):
            _, messages = self.run_plan(
                [_node("practice", params={"team_no": "preset:pf1"})], agent=agent, daily_mode=True)
        call = next(c for c in agent.calls if c[0] == "practice_stream")
        self.assertEqual(call[2]["team_no"], 4)
        self.assertIn("[部队预设] 已套用", messages)

    def test_daily_sortie_does_not_depart_when_preset_application_fails(self):
        class Host(DailyMixin):
            pass

        host = Host()
        host.raid_stream = Mock(side_effect=AssertionError(
            "预设失败后不应进入活动"))

        def rejected(*args, **kwargs):
            yield "[部队预设] ✗ 档案有歧义，没有动游戏"
            return False

        report = []
        with patch("touken.custom_formations.apply_formation_preset_by_id_stream",
                   rejected):
            messages = list(host._sortie_step({"sortie": {
                "mode": "raid", "team_no": 3, "formation_id": "pf1",
            }}, report))
        host.raid_stream.assert_not_called()
        self.assertEqual(report, [("出阵", "✗ 部队预设未套用")])
        self.assertTrue(any("本次出阵不开始" in message for message in messages))

    def test_report_precedes_pc_sleep(self):
        agent = _FakeAgent()
        def finale(report, payload, *, notify_report=True):
            self.assertTrue(payload["finished"])
            self.assertFalse(any(c[2].get("sleep_pc") for c in agent.calls))
            yield "已记录成绩单"
        with patch.object(workflow, "_finale", side_effect=finale):
            messages = list(workflow.run_workflow("fake.json", [_node("signin")], lambda _: agent, after="sleep"))
        self.assertLess(messages.index("已记录成绩单"), messages.index("【工作流】成绩单已记录，准备休眠电脑"))

    def test_daily_sortie_uses_own_battle_settings_not_config_page(self):
        # issue#7：日课与「配置」页彻底切割。配置页的值不再继承；
        # 战斗行为只认日课节点自己的参数，缺键回落硬默认。
        agent = _FakeAgent()
        agent._sortie_step = Mock(return_value=iter(["✓"]))
        with patch.object(server, "_load_panel_settings", return_value={"params": {
                "yosari": {"formation": "横队阵", "repair_on_injury": "return"}}}), \
             patch("panel.scheduler.load_config", return_value={"common_plan": []}):
            self.run_plan([_node("daily_sortie", params={"sortie_mode": "yosari",
                "team_no": "2", "yosari_runs": 6})], agent=agent, daily_mode=True)
        plan = agent._sortie_step.call_args.args[0]["sortie"]
        self.assertEqual((plan["team_no"], plan["loops"]), (2, 6))
        # 配置页存的 横队阵/return 不再漏进日课
        self.assertEqual((plan["formation"], plan["repair_on_injury"]), ("鱼鳞阵", "continue"))

        agent2 = _FakeAgent()
        agent2._sortie_step = Mock(return_value=iter(["✓"]))
        with patch("panel.scheduler.load_config", return_value={"common_plan": []}):
            self.run_plan([_node("daily_sortie", params={"sortie_mode": "yosari",
                "formation": "横队阵", "repair_on_injury": "repair_stop"})],
                agent=agent2, daily_mode=True)
        plan2 = agent2._sortie_step.call_args.args[0]["sortie"]
        self.assertEqual((plan2["formation"], plan2["repair_on_injury"]),
                         ("横队阵", "repair_stop"))

    def test_daily_sortie_kyouka_branch_calls_kyouka_stream(self):
        class Host(DailyMixin):
            pass

        host = Host()
        calls = []

        def kyouka_stream(**kwargs):
            calls.append(kwargs)
            yield "[强化训练] 全部 2 局跑完，收工"

        host.kyouka_stream = kyouka_stream
        report = []
        messages = list(host._sortie_step({"sortie": {
            "mode": "kyouka", "difficulty": 4, "loops": 2,
            "auto_refill": True, "stop_on_fatigue": False}}, report))
        self.assertEqual(calls, [{"difficulty": 4, "max_rounds": 2,
                                  "auto_refill": True, "stop_on_fatigue": False}])
        self.assertEqual(report, [("出阵(强化训练)", "✓")])
        self.assertIn("[强化训练] 全部 2 局跑完，收工", messages)

    def test_daily_sortie_kyouka_branch_marks_failures_red(self):
        class Host(DailyMixin):
            pass

        host = Host()

        def kyouka_stream(**kwargs):
            yield "[强化训练] 部队选择界面没打开，已留图并停止"

        host.kyouka_stream = kyouka_stream
        report = []
        list(host._sortie_step({"sortie": {"mode": "kyouka"}}, report))
        self.assertEqual(report, [("出阵(强化训练)", "✗")])

    def test_daily_sortie_node_kyouka_uses_own_settings(self):
        agent = _FakeAgent()
        agent._sortie_step = Mock(return_value=iter(["✓"]))
        with patch("panel.scheduler.load_config", return_value={"common_plan": []}):
            self.run_plan([_node("daily_sortie", params={
                "sortie_mode": "kyouka", "kyouka_difficulty": "2",
                "kyouka_runs": 4, "kyouka_auto_refill": True,
                "kyouka_stop_on_fatigue": False})], agent=agent, daily_mode=True)
        plan = agent._sortie_step.call_args.args[0]["sortie"]
        self.assertEqual(plan["mode"], "kyouka")
        self.assertEqual((plan["difficulty"], plan["loops"]), (2, 4))
        self.assertTrue(plan["auto_refill"])
        self.assertFalse(plan["stop_on_fatigue"])
        self.assertNotIn("team_no", plan)

    def test_no_sortie_is_reported_as_planned_skip(self):
        agent = _FakeAgent()
        agent._sortie_step = Mock(side_effect=AssertionError("不出阵不能调用玩法"))
        self.run_plan([_node("daily_sortie", params={"sortie_mode": "none"})], agent=agent)
        agent._sortie_step.assert_not_called()
        report = json.loads((self.root / "latest_report.json").read_text(encoding="utf-8"))
        self.assertEqual(report["steps"][0]["status"], "⏭ 按安排不出阵")

    def test_daily_login_failure_and_update_gate_stop_even_with_continue(self):
        agent = _FakeAgent()
        agent._popup_sweep = lambda *a, **kw: False
        # 翻车收摊会抛 WorkflowFailed（断点交给面板续跑），不许漏到调用方
        with self.assertRaises(workflow.WorkflowFailed):
            self.run_plan([_node("login", "continue"), _node("signin")], "sleep", agent, True)
        self.assertFalse(any(c[0] in ("signin_stream", "logout_stream") for c in agent.calls))
        agent = _FakeAgent()
        agent._daily_update_gate = lambda: iter(())
        with self.assertRaises(workflow.WorkflowFailed):
            self.run_plan([_node("signin", "continue")], "sleep", agent, True)
        self.assertFalse(any(c[0] in ("signin_stream", "logout_stream") for c in agent.calls))

    def test_legacy_daily_after_overrides_conflicting_old_logout_config(self):
        class Host(DailyMixin):
            config = {"emulator_manager": "fake-manager", "daily": {"logout": {
                "kill_game": False, "close_emulator": True, "sleep_pc": True}}}
            def _daily_update_gate(self):
                yield from ()
                return True
            def _flush_report(self, *args, **kwargs):
                return None
        for mode in ("none", "logout", "shutdown", "sleep"):
            host = Host()
            host.logout_stream = Mock(return_value=iter(()))
            with patch("touken.notify.notify_destination", return_value=""), \
                 patch("touken.emulator.shutdown_emulator", return_value=True) as shutdown, \
                 patch("touken.emulator.sleep_computer", return_value=True) as sleep_pc, \
                 patch("touken.flows.daily.time.sleep"), \
                 patch("subprocess.Popen", side_effect=AssertionError("测试禁止启动真实进程")) as process:
                list(host.daily_stream(only=["不运行任务"], after=mode))
                process.assert_not_called()
            self.assertEqual(shutdown.call_count, int(mode in ("shutdown", "sleep")))
            self.assertEqual(sleep_pc.call_count, int(mode == "sleep"))
            if mode == "none":
                host.logout_stream.assert_not_called()
            else:
                host.logout_stream.assert_called_once_with(kill_game=True,
                    close_emulator=False, sleep_pc=False)


if __name__ == "__main__":
    unittest.main()

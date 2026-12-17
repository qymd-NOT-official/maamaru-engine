import asyncio
import os
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from touken.telemetry import TELEMETRY_SCHEMA_VERSION, TelemetryStore


class TelemetryStoreTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.store = TelemetryStore(Path(self.temp.name) / "telemetry.db")
        self.env = patch.dict(os.environ, {
            "MAAMARU_RUN_ID": "run-1",
            "MAAMARU_SCRIPT": "osaka",
        })
        self.env.start()

    def tearDown(self):
        self.env.stop()
        self.store.close()
        self.temp.cleanup()

    def test_records_run_ocr_and_event_with_stable_context(self):
        self.store.start_run("run-1", "osaka")
        self.store.record_ocr(
            kind="match", roi=[1, 2, 3, 4], expected="当前层数",
            match_mode="contains", matched=True,
            tokens=[{"text": "当前层数", "score": 0.98,
                     "center": [10, 20], "box": [1, 2, 3, 4]}],
        )
        self.store.record_event("osaka.floor_completed", {"completed": 1})
        self.store.finish_run("run-1", "completed")

        observation = self.store.recent_observations()[0]
        self.assertEqual(observation["run_id"], "run-1")
        self.assertEqual(observation["roi"], [1, 2, 3, 4])
        self.assertTrue(observation["matched"])
        self.assertEqual(observation["tokens"][0]["text"], "当前层数")

        event = self.store.recent_events()[0]
        self.assertEqual(event["event_type"], "osaka.floor_completed")
        self.assertEqual(event["payload"]["completed"], 1)

        summary = self.store.summary()
        self.assertEqual(summary["schema_version"], TELEMETRY_SCHEMA_VERSION)
        self.assertEqual(summary["runs"]["by_status"]["completed"], 1)
        self.assertEqual(summary["ocr"]["match_rate"], 1.0)
        self.assertEqual(summary["events"]["by_type"]["osaka.floor_completed"], 1)

    def test_filters_and_limits_are_machine_fields_not_log_parsing(self):
        self.store.record_event("repair.completed", {"repaired": 2})
        self.store.record_event("inventory.captured", {"resources": {"小判": 10}})
        self.store.record_ocr(kind="match", roi=[0, 0, 1, 1],
                              expected="登录", match_mode="exact",
                              matched=False, tokens=[])

        events = self.store.recent_events(event_type="repair.completed")
        misses = self.store.recent_observations(matched=False)
        self.assertEqual([e["event_type"] for e in events], ["repair.completed"])
        self.assertEqual([o["expected"] for o in misses], ["登录"])

    def test_manual_inventory_accepts_partial_resources_and_feeds_ledger(self):
        first = self.store.add_manual_inventory(
            {"小判": 1000, "木炭": 500}, observed_at=100)
        second = self.store.add_manual_inventory(
            {"小判": 1250}, observed_at=200)

        self.assertEqual(first["source"], "manual_entry")
        self.assertEqual(second["resources"], {"小判": 1250})
        events = self.store.recent_events(event_type="inventory.captured")
        self.assertTrue(all(event["run_id"] is None for event in events))
        ledger = self.store.resource_ledger(50, 250)
        koban = next(row for row in ledger["per_resource"]
                     if row["resource"] == "小判")
        charcoal = next(row for row in ledger["per_resource"]
                        if row["resource"] == "木炭")
        self.assertEqual(koban["opening"], 1000)
        self.assertEqual(koban["closing"], 1250)
        self.assertEqual(koban["total_delta"], 250)
        self.assertIsNone(charcoal["total_delta"])

    def test_manual_inventory_rejects_empty_unknown_negative_and_future(self):
        for resources, observed_at in (
                ({}, 100), ({"不存在": 1}, 100), ({"小判": -1}, 100),
                ({"小判": 1}, time.time() + 600)):
            with self.subTest(resources=resources, observed_at=observed_at):
                with self.assertRaises(ValueError):
                    self.store.add_manual_inventory(resources, observed_at)

    def test_manual_inventory_history_can_update_and_delete_only_manual_entries(self):
        first = self.store.add_manual_inventory({"小判": 1000}, observed_at=100)
        second = self.store.add_manual_inventory({"小判": 1200}, observed_at=200)

        updated = self.store.update_manual_inventory(
            first["id"], {"小判": 900, "木炭": 500}, observed_at=90)
        self.assertEqual(updated["resources"], {"小判": 900, "木炭": 500})
        self.assertEqual([item["id"] for item in self.store.manual_inventory()],
                         [second["id"], first["id"]])
        ledger = self.store.resource_ledger(80, 250)
        koban = next(row for row in ledger["per_resource"] if row["resource"] == "小判")
        self.assertEqual((koban["opening"], koban["closing"], koban["total_delta"]),
                         (900, 1200, 300))

        machine_id = self.store.record_event(
            "inventory.captured", {"source": "game", "resources": {"小判": 9999}})
        self.assertFalse(self.store.delete_manual_inventory(machine_id))
        with self.assertRaises(ValueError):
            self.store.update_manual_inventory(machine_id, {"小判": 1}, observed_at=50)
        self.assertTrue(self.store.delete_manual_inventory(first["id"]))
        self.assertFalse(self.store.delete_manual_inventory(first["id"]))

    def test_manual_sessions_stay_separate_from_machine_runs(self):
        item = self.store.add_manual_session(
            script="osaka", started_at=100, ended_at=700, loops=2,
            note="自己打的",
        )

        self.assertEqual(item["activity"], "大阪城")
        self.assertEqual(item["average_loop_seconds"], 300)
        self.assertEqual(item["source"], "manual")
        self.assertEqual(self.store.recent_run_summaries(), [])
        self.assertEqual(self.store.summary(days=365)["runs"]["total"], 0)
        self.assertEqual(self.store.manual_sessions()[0]["note"], "自己打的")

    def test_manual_session_validates_time_activity_and_loops(self):
        cases = [
            {"script": "unknown", "started_at": 100, "ended_at": 200, "loops": 1},
            {"script": "osaka", "started_at": 200, "ended_at": 100, "loops": 1},
            {"script": "osaka", "started_at": 100, "ended_at": 200, "loops": 0},
            {"script": "osaka", "started_at": 100, "ended_at": 200, "loops": 1.5},
        ]
        for value in cases:
            with self.subTest(value=value), self.assertRaises(ValueError):
                self.store.add_manual_session(**value)

    def test_manual_sessions_filter_and_delete(self):
        first = self.store.add_manual_session(
            script="raid", started_at=100, ended_at=200, loops=1)
        second = self.store.add_manual_session(
            script="osaka", started_at=300, ended_at=500, loops=2)

        self.assertEqual(
            [item["id"] for item in self.store.manual_sessions(from_ts=250, to_ts=600)],
            [second["id"]],
        )
        self.assertTrue(self.store.delete_manual_session(first["id"]))
        self.assertFalse(self.store.delete_manual_session(first["id"]))

    def test_manual_session_can_be_corrected_in_place(self):
        item = self.store.add_manual_session(
            script="raid", started_at=100, ended_at=400, loops=1, note="写错了")
        updated = self.store.update_manual_session(
            item["id"], script="edocastle", started_at=120, ended_at=720,
            loops=3, note="改好了")

        self.assertEqual(updated["activity"], "江户城")
        self.assertEqual(updated["average_loop_seconds"], 200)
        self.assertEqual(self.store.manual_sessions()[0]["note"], "改好了")
        with self.assertRaises(ValueError):
            self.store.update_manual_session(
                9999, script="raid", started_at=100, ended_at=200, loops=1)

    def test_run_summary_counts_upkeep_speed_and_resource_delta(self):
        self.store.start_run("run-1", "osaka", started_at=100)
        conn = self.store._conn()
        samples = [
            (110, "inventory.captured", {"phase": "before", "resources": {"小判": 1000, "加速符": 20}}),
            (120, "osaka.floor_completed", {"selected_floor": 88}),
            (180, "repair.session_completed", {"repaired": 2, "speedups": 2}),
            (200, "equipment.restored", {"record_no": 1}),
            (210, "equipment.refilled", {"team_no": 1}),
            (220, "osaka.floor_completed", {"selected_floor": 88}),
            (320, "osaka.floor_completed", {"selected_floor": 88}),
            (330, "inventory.captured", {"phase": "after", "resources": {"小判": 1300, "加速符": 18}}),
        ]
        for ts, kind, payload in samples:
            conn.execute("INSERT INTO events(ts, run_id, script, event_type, payload) VALUES (?, 'run-1', 'osaka', ?, ?)",
                         (ts, kind, __import__('json').dumps(payload)))
        conn.commit()
        self.store.finish_run("run-1", "completed", ended_at=340)

        result = self.store.run_summary("run-1")
        self.assertEqual(result["loops"], 3)
        self.assertEqual(result["average_loop_seconds"], 100)
        self.assertEqual(result["estimated_6h_loops"], 216)
        self.assertEqual(result["play_duration_seconds"], 220)
        self.assertEqual(result["repair_sessions"], 1)
        self.assertEqual(result["repaired_swords"], 2)
        self.assertEqual(result["speedups"], 2)
        self.assertEqual(result["equipment_restores"], 2)
        self.assertEqual(result["resource_delta"], {"小判": 300, "加速符": -2})

    def test_run_summary_counts_edocastle_key_settlements_as_loops(self):
        self.store.start_run("edo-1", "edocastle", started_at=100)
        conn = self.store._conn()
        for ts, run_no, keys in ((160, 1, 17), (260, 2, 26)):
            conn.execute(
                "INSERT INTO events(ts, run_id, script, event_type, payload) "
                "VALUES (?, 'edo-1', 'edocastle', 'edocastle.run_completed', ?)",
                (ts, __import__('json').dumps({"run_no": run_no, "keys": keys})),
            )
        conn.commit()
        self.store.finish_run("edo-1", "completed", ended_at=280)

        result = self.store.run_summary("edo-1")
        self.assertEqual(result["loops"], 2)
        self.assertEqual(result["play_duration_seconds"], 160)
        self.assertEqual(result["average_loop_seconds"], 100)

    def test_run_summary_counts_hanafuda_settlements_as_loops(self):
        self.store.start_run("hana-1", "workflow", started_at=100)
        conn = self.store._conn()
        for ts, run_no, tama in ((160, 1, 307), (460, 2, 666)):
            conn.execute(
                "INSERT INTO events(ts, run_id, script, event_type, payload) "
                "VALUES (?, 'hana-1', 'workflow', 'hanafuda.run_completed', ?)",
                (ts, __import__('json').dumps({"run_no": run_no, "tama": tama})),
            )
        conn.commit()
        self.store.finish_run("hana-1", "completed", ended_at=480)

        result = self.store.run_summary("hana-1")
        self.assertEqual(result["loops"], 2)
        self.assertEqual(result["average_loop_seconds"], 300)

    def test_hyakki_run_summary_counts_rounds_and_distinguishes_difficulty(self):
        self.store.start_run("run-1", "hyakki")
        with patch.dict(os.environ, {"MAAMARU_SCRIPT": "hyakki"}):
            for sequence in (1, 2):
                self.store.record_event("hyakki.round_completed", {
                    "route": "低", "enemy": "丙", "sequence": sequence,
                })
            result = self.store.run_summary("run-1")
            self.assertEqual(result["loops"], 2)
            self.assertTrue(result["loop_pace_unified"])

            self.store.record_event("hyakki.round_completed", {
                "route": "低", "enemy": "乙", "sequence": 3,
            })
        result = self.store.run_summary("run-1")
        self.assertEqual(result["loops"], 3)
        self.assertFalse(result["loop_pace_unified"])

    def test_mixed_gameplay_run_pace_marked_not_unified(self):
        # 混合 workflow（异去+秘宝之里）：任务级平均混入玩法切换时间，
        # 必须标记成"非统一口径"，前端不许把它当圈速展示
        self.store.start_run("run-mix", "workflow", started_at=100)
        conn = self.store._conn()
        samples = [
            (160, "sortie.completed",
             {"mode": "yosari", "chapter": 1, "map_no": 4, "sequence": 1,
              "outcome": "completed"}),
            (400, "hanafuda.run_completed", {"run_no": 1, "tama": 307}),
        ]
        for ts, kind, payload in samples:
            conn.execute(
                "INSERT INTO events(ts, run_id, script, event_type, payload) "
                "VALUES (?, 'run-mix', 'workflow', ?, ?)",
                (ts, kind, __import__('json').dumps(payload)))
        conn.commit()
        self.store.finish_run("run-mix", "completed", ended_at=420)
        result = self.store.run_summary("run-mix")
        self.assertFalse(result["loop_pace_unified"])
        # 逐圈配对只管出阵圈；秘宝之里那圈走它自己的事件展示
        self.assertEqual(len(result["loop_records"]), 1)

    def test_same_run_crossing_maps_not_unified(self):
        # 同是异去，但一圈 1-4 一圈 2-1：相邻间隔跨图，也不算统一口径
        self.store.start_run("run-cross", "workflow", started_at=100)
        conn = self.store._conn()
        for ts, map_no in ((160, 4), (400, 1)):
            conn.execute(
                "INSERT INTO events(ts, run_id, script, event_type, payload) "
                "VALUES (?, 'run-cross', 'workflow', 'sortie.completed', ?)",
                (ts, __import__('json').dumps(
                    {"mode": "yosari", "chapter": 1, "map_no": map_no,
                     "sequence": 1, "outcome": "completed"})))
        conn.commit()
        self.store.finish_run("run-cross", "completed", ended_at=420)
        self.assertFalse(
            self.store.run_summary("run-cross")["loop_pace_unified"])

    def test_single_map_run_pace_stays_unified(self):
        # 同一玩法、同一张图（中断不算圈）：圈速口径统一，照常显示
        self.store.start_run("run-same", "sortie", started_at=100)
        conn = self.store._conn()
        for ts, seq in ((160, 1), (460, 2)):
            conn.execute(
                "INSERT INTO events(ts, run_id, script, event_type, payload) "
                "VALUES (?, 'run-same', 'sortie', 'sortie.completed', ?)",
                (ts, __import__('json').dumps(
                    {"mode": "yosari", "chapter": 1, "map_no": 4,
                     "sequence": seq, "outcome": "completed"})))
        conn.commit()
        self.store.finish_run("run-same", "completed", ended_at=480)
        result = self.store.run_summary("run-same")
        self.assertTrue(result["loop_pace_unified"])
        self.assertEqual(result["average_loop_seconds"], 300)

    def test_run_summary_does_not_count_empty_repair_visit(self):
        self.store.start_run("run-1", "osaka", started_at=100)
        self.store.record_event("osaka.floor_completed", {"selected_floor": 88})
        self.store.record_event("repair.session_completed", {
            "repaired": 0, "speedups": 0, "session_count": 1,
        })
        self.store.finish_run("run-1", "completed", ended_at=200)

        result = self.store.run_summary("run-1")
        self.assertEqual(result["repair_sessions"], 0)
        self.assertEqual(result["repaired_swords"], 0)

    def test_run_summary_exposes_confirmed_changes_without_snapshots(self):
        self.store.start_run("run-1", "daily")
        self.store.record_event("resource.change", {
            "resource": "木炭", "delta": -700, "attribution": "confirmed",
        })
        self.store.record_event("resource.change", {
            "resource": "木炭", "delta": 1050, "attribution": "confirmed",
        })
        self.store.record_event("resource.change", {
            "resource": "委托符", "delta": -1, "attribution": "confirmed",
        })
        self.store.record_event("resource.change", {
            "resource": "玉钢", "delta": None, "attribution": "unknown",
        })
        self.store.finish_run("run-1", "completed")

        result = self.store.run_summary("run-1")
        self.assertEqual(result["attributed_resource_delta"], {
            "木炭": 350, "委托符": -1,
        })
        self.assertEqual(result["resource_change_count"], 3)
        self.assertFalse(result["has_resource_comparison"])

    def test_run_summary_counts_boss_retreat_and_keeps_latest_inventory_peek(self):
        self.store.start_run("run-1", "sortie", started_at=100)
        self.store.record_event("inventory.peek", {
            "tag": "sortie", "木炭": 100, "玉钢": 200,
            "冷却材": 300, "砥石": 400, "小判": 500,
        })
        self.store.record_event("sortie.retreated_before_boss", {
            "chapter": 5, "map_no": 4, "sequence": 1,
        })
        self.store.finish_run("run-1", "completed", ended_at=200)

        result = self.store.run_summary("run-1")
        self.assertEqual(result["loops"], 1)
        self.assertEqual(result["inventory_observation_count"], 1)
        self.assertEqual(result["inventory_observation"]["小判"], 500)
        self.assertFalse(result["has_resource_comparison"])

    def test_manual_inventory_snapshot_completes_run_comparison(self):
        self.store.start_run("run-1", "osaka", started_at=100)
        conn = self.store._conn()
        conn.execute(
            "INSERT INTO events(ts, run_id, script, event_type, payload) "
            "VALUES (110, 'run-1', 'osaka', 'inventory.captured', ?)",
            (__import__('json').dumps({"phase": "before", "resources": {"小判": 1000}}),),
        )
        conn.commit()
        self.store.finish_run("run-1", "completed", ended_at=200)

        result = self.store.attach_inventory_snapshot(
            "run-1", {"resources": {"小判": 1300}}, captured_ts=220)

        self.assertTrue(result["has_resource_comparison"])
        self.assertEqual(result["resource_delta"], {"小判": 300})
        event = self.store.recent_events(event_type="inventory.captured")[0]
        self.assertEqual(event["run_id"], "run-1")
        self.assertEqual(event["payload"]["source"], "manual_attach")

    def test_manual_inventory_snapshot_rejects_stale_data(self):
        self.store.start_run("run-1", "osaka", started_at=100)
        self.store.finish_run("run-1", "completed", ended_at=200)

        with self.assertRaisesRegex(ValueError, "早于这轮收工"):
            self.store.attach_inventory_snapshot(
                "run-1", {"resources": {"小判": 1300}}, captured_ts=190)

    def test_manual_inventory_snapshot_rejects_older_run(self):
        conn = self.store._conn()
        for run_id, started_at, ended_at in (("old", 100, 150), ("latest", 200, 250)):
            self.store.start_run(run_id, "osaka", started_at=started_at)
            conn.execute(
                "INSERT INTO events(ts, run_id, script, event_type, payload) "
                "VALUES (?, ?, 'osaka', 'inventory.captured', ?)",
                (started_at + 1, run_id,
                 __import__('json').dumps({"phase": "before", "resources": {"小判": 1000}})),
            )
            conn.commit()
            self.store.finish_run(run_id, "completed", ended_at=ended_at)

        with self.assertRaisesRegex(ValueError, "只能给最近一条"):
            self.store.attach_inventory_snapshot(
                "old", {"resources": {"小判": 1300}}, captured_ts=300)

    def test_inventory_gap_can_be_explained_without_changing_run_delta(self):
        self.store.start_run("first", "osaka", started_at=100)
        self.store.start_run("second", "osaka", started_at=300)
        conn = self.store._conn()
        samples = [
            (200, "first", {"phase": "after", "resources": {"小判": 1000, "木炭": 500}}),
            (310, "second", {"phase": "before", "resources": {"小判": 1200, "木炭": 480}}),
        ]
        for ts, run_id, payload in samples:
            conn.execute(
                "INSERT INTO events(ts, run_id, script, event_type, payload) "
                "VALUES (?, ?, 'osaka', 'inventory.captured', ?)",
                (ts, run_id, __import__('json').dumps(payload)),
            )
        conn.commit()

        gap = self.store.inventory_gaps()[0]
        self.assertEqual(gap["resource_delta"], {"小判": 200, "木炭": -20})
        self.assertFalse(gap["reported"])
        report = self.store.add_human_report(
            occurred_at=300, activities=["领邮箱"], source="gap",
            gap_key=gap["gap_key"])
        self.assertEqual(report["activities"], ["领邮箱"])
        self.assertTrue(self.store.inventory_gaps()[0]["reported"])
        self.assertEqual(self.store.recent_events(event_type="human.report"), [])

    def test_prune_only_removes_expired_observations_and_events(self):
        self.store.record_event("keep", {})
        conn = self.store._conn()
        old = time.time() - 100 * 86400
        conn.execute(
            "INSERT INTO events(ts, run_id, script, event_type, payload) "
            "VALUES (?, NULL, NULL, 'old', '{}')", (old,),
        )
        conn.commit()

        self.store.prune(retention_days=90)

        self.assertEqual([e["event_type"] for e in self.store.recent_events()], ["keep"])

    def test_default_prune_keeps_long_term_results_but_removes_old_ocr(self):
        old = time.time() - 100 * 86400
        conn = self.store._conn()
        conn.execute(
            "INSERT INTO events(ts, run_id, script, event_type, payload) "
            "VALUES (?, NULL, NULL, 'old.result', '{}')", (old,),
        )
        conn.execute(
            "INSERT INTO observations(ts, run_id, script, kind, roi, tokens) "
            "VALUES (?, NULL, NULL, 'match', '[]', '[]')", (old,),
        )
        conn.execute(
            "INSERT INTO human_reports(created_at, occurred_at, source, activities, note) "
            "VALUES (?, ?, 'manual', '[]', 'old report')", (old, old),
        )
        conn.commit()

        self.store.prune()

        self.assertEqual(self.store.recent_events()[0]["event_type"], "old.result")
        self.assertEqual(self.store.recent_observations(), [])
        self.assertEqual(self.store.human_reports()[0]["note"], "old report")

    def test_summary_aggregates_full_activity_without_recent_page_limit(self):
        conn = self.store._conn()
        now = time.time()
        for index in range(1005):
            conn.execute(
                "INSERT INTO events(ts, run_id, script, event_type, payload) "
                "VALUES (?, NULL, 'osaka', 'osaka.floor_completed', ?)",
                (now - index, __import__('json').dumps({"selected_floor": 88})),
            )
        conn.execute(
            "INSERT INTO events(ts, run_id, script, event_type, payload) "
            "VALUES (?, NULL, 'practice', 'practice.result', ?)",
            (now, __import__('json').dumps({"result": "胜利"})),
        )
        conn.commit()

        summary = self.store.summary(days=365)

        self.assertEqual(len(self.store.recent_events(limit=1000)), 1000)
        self.assertEqual(summary["activity"]["sorties"], 1005)
        self.assertEqual(summary["activity"]["practice"]["wins"], 1)
        self.assertEqual(summary["activity"]["sortie_groups"][0]["count"], 1005)

    def test_summary_counts_edocastle_runs_as_sorties(self):
        conn = self.store._conn()
        now = time.time()
        for run_no in (1, 2):
            conn.execute(
                "INSERT INTO events(ts, run_id, script, event_type, payload) "
                "VALUES (?, 'edo-1', 'edocastle', 'edocastle.run_completed', ?)",
                (now - run_no, __import__('json').dumps({
                    "run_no": run_no, "difficulty": 4, "keys": 10 + run_no,
                })),
            )
        conn.commit()

        summary = self.store.summary(days=1)

        self.assertEqual(summary["activity"]["sorties"], 2)
        self.assertEqual(summary["activity"]["sortie_groups"], [{
            "event_type": "edocastle.run_completed",
            "payload": {"run_no": 1, "difficulty": 4, "keys": 11},
            "count": 2,
        }])

    def test_record_pages_accept_stable_cursors(self):
        first = self.store.record_event("first", {})
        second = self.store.record_event("second", {})

        self.assertEqual(self.store.recent_events(limit=1)[0]["id"], second)
        self.assertEqual(self.store.recent_events(limit=1, before_id=second)[0]["id"], first)

    def test_record_pages_can_filter_one_day_without_losing_cursors(self):
        conn = self.store._conn()
        for ts, event_type in ((100, "old"), (200, "target"), (300, "new")):
            conn.execute(
                "INSERT INTO events(ts, run_id, script, event_type, payload) "
                "VALUES (?, NULL, 'daily', ?, '{}')", (ts, event_type),
            )
        for run_id, started_at in (("old", 100), ("target", 200), ("new", 300)):
            self.store.start_run(run_id, "daily", started_at=started_at)
            self.store.finish_run(run_id, "completed", ended_at=started_at + 10)
        conn.commit()

        events = self.store.recent_events(from_ts=150, to_ts=250)
        runs = self.store.recent_run_summaries(from_ts=150, to_ts=250)

        self.assertEqual([event["event_type"] for event in events], ["target"])
        self.assertEqual([run["run_id"] for run in runs], ["target"])

    def test_run_pages_can_filter_failed_status(self):
        self.store.start_run("completed", "daily", started_at=100)
        self.store.finish_run("completed", "completed", ended_at=110)
        self.store.start_run("failed", "daily", started_at=200)
        self.store.finish_run("failed", "failed", ended_at=210)

        runs = self.store.recent_run_summaries(status="failed")

        self.assertEqual([run["run_id"] for run in runs], ["failed"])

    def test_old_database_without_label_column_migrates_in_place(self):
        import sqlite3
        db_path = Path(self.temp.name) / "old.db"
        conn = sqlite3.connect(str(db_path))
        # v7 及更早的 runs 表没有 label 列，老数据照样能打开
        conn.execute(
            "CREATE TABLE runs (run_id TEXT PRIMARY KEY, script TEXT NOT NULL, "
            "started_at REAL NOT NULL, ended_at REAL, "
            "status TEXT NOT NULL DEFAULT 'running')")
        conn.execute(
            "INSERT INTO runs(run_id, script, started_at, ended_at, status) "
            "VALUES ('old-run', 'workflow', 100, 200, 'completed')")
        conn.commit()
        conn.close()

        store = TelemetryStore(db_path)
        try:
            result = store.run_summary("old-run")
            self.assertIsNone(result["label"])
            self.assertEqual(result["script"], "workflow")
            self.assertEqual(
                [run["run_id"] for run in store.recent_run_summaries()],
                ["old-run"])
        finally:
            store.close()

    def test_start_run_stores_workflow_label_and_summary_exposes_it(self):
        self.store.start_run("wf-1", "workflow", started_at=100, label="每日挖地+日课")
        self.store.record_event("osaka.floor_completed", {"selected_floor": 88})
        self.store.finish_run("wf-1", "completed", ended_at=200)

        result = self.store.run_summary("wf-1")
        self.assertEqual(result["label"], "每日挖地+日课")

        self.store.start_run("daily-1", "daily", started_at=300)
        self.store.finish_run("daily-1", "completed", ended_at=400)
        self.assertIsNone(self.store.run_summary("daily-1")["label"])

    def test_delete_run_removes_run_and_its_events_and_observations(self):
        self.store.start_run("run-1", "osaka", started_at=100)
        conn = self.store._conn()
        conn.execute(
            "INSERT INTO events(ts, run_id, script, event_type, payload) "
            "VALUES (110, 'run-1', 'osaka', 'osaka.floor_completed', '{}')")
        conn.execute(
            "INSERT INTO observations(ts, run_id, script, kind, roi, tokens) "
            "VALUES (111, 'run-1', 'osaka', 'match', '[]', '[]')")
        conn.commit()
        self.store.finish_run("run-1", "failed", ended_at=200)

        self.assertTrue(self.store.delete_run("run-1"))
        self.assertFalse(self.store.delete_run("run-1"))
        self.assertIsNone(self.store.run_summary("run-1"))
        self.assertEqual(self.store.recent_events(
            event_type="osaka.floor_completed"), [])
        self.assertEqual(self.store.recent_observations(), [])

    def test_delete_run_api_follows_store_contract(self):
        from panel.server import api_delete_run

        self.store.start_run("run-1", "daily", started_at=100)
        self.store.record_event("task_rewards.claimed", {"tab": "当前"})
        self.store.finish_run("run-1", "completed", ended_at=200)

        with patch("touken.telemetry._store", self.store):
            response = asyncio.run(api_delete_run("run-1"))
            missing = asyncio.run(api_delete_run("run-1"))

        self.assertTrue(response["ok"])
        self.assertEqual(missing.status_code, 404)
        self.assertEqual(self.store.recent_events(
            event_type="task_rewards.claimed"), [])

    def test_public_api_contract_uses_versioned_store(self):
        from panel.server import api_data_events, api_data_ocr, api_data_summary

        self.store.record_event("repair.queued", {"name": "测试刀"})
        self.store.record_ocr(kind="match", roi=[0, 0, 10, 10],
                              expected="确定", match_mode="exact",
                              matched=True, tokens=[])
        with patch("touken.telemetry._store", self.store), \
                patch("panel.server.STATUS_DIR", Path(self.temp.name)):
            summary = asyncio.run(api_data_summary(days=30))
            events = asyncio.run(api_data_events(
                limit=10, event_type="repair.queued", script=""))
            observations = asyncio.run(api_data_ocr(
                limit=10, script="", matched=True))

        self.assertEqual(summary["schema_version"], TELEMETRY_SCHEMA_VERSION)
        self.assertIn("current_state", summary)
        self.assertEqual(events["items"][0]["payload"]["name"], "测试刀")
        self.assertEqual(observations["items"][0]["expected"], "确定")

    def test_latest_sword_inventory_api_keeps_duplicate_copies(self):
        from panel.server import api_latest_sword_inventory

        self.store.save_sword_snapshot([
            {"sword_id": "touken_029_maeda", "name_zh": "前田藤四郎", "level": 99},
            {"sword_id": "touken_029_maeda", "name_zh": "前田藤四郎", "level": 1},
        ], owned=2, capacity=300, missing=0, captured_at=100,
            source="owned_inventory")
        with patch("touken.telemetry._store", self.store):
            response = asyncio.run(api_latest_sword_inventory())

        self.assertEqual(response["schema_version"], TELEMETRY_SCHEMA_VERSION)
        self.assertEqual(response["snapshot"]["owned"], 2)
        self.assertEqual([row["level"] for row in response["snapshot"]["swords"]],
                         [99, 1])

    def test_latest_sword_inventory_api_never_serves_album(self):
        """图鉴快照再新也不是所持刀剑盘点，不得冒充候选池地基。"""
        from panel.server import api_latest_sword_inventory

        owned_id = self.store.save_sword_snapshot(
            [{"sword_id": "touken_003_mikazuki", "name_zh": "三日月宗近"}],
            owned=1, capacity=300, missing=0, captured_at=100,
            source="owned_inventory")
        self.store.save_sword_snapshot(
            [{"sword_id": "album_003", "name_zh": "三日月宗近"}],
            owned=204, capacity=208, missing=0, captured_at=200, source="album")
        with patch("touken.telemetry._store", self.store):
            response = asyncio.run(api_latest_sword_inventory())
        self.assertEqual(response["snapshot"]["id"], owned_id)

        # 只有图鉴/来源不明快照时：如实没有，不拿图鉴顶替
        store2 = TelemetryStore(Path(tempfile.mkdtemp()) / "telemetry.db")
        store2.save_sword_snapshot(
            [{"sword_id": "album_003", "name_zh": "三日月宗近"}],
            owned=204, capacity=208, missing=0, captured_at=200, source="album")
        with patch("touken.telemetry._store", store2):
            response2 = asyncio.run(api_latest_sword_inventory())
        self.assertIsNone(response2["snapshot"])

    def test_manual_session_api_roundtrip_keeps_own_contract(self):
        from panel.server import (api_add_manual_session, api_manual_sessions,
                                  api_update_manual_session)

        class _Req:
            def __init__(self, body=None):
                self.body = body

            async def json(self):
                return self.body or {
                    "script": "raid", "started_at": 100, "ended_at": 400,
                    "loops": 2, "note": "自己打的",
                }

        with patch("touken.telemetry._store", self.store):
            created = asyncio.run(api_add_manual_session(_Req()))
            updated = asyncio.run(api_update_manual_session(created["item"]["id"], _Req({
                "script": "edocastle", "started_at": 120, "ended_at": 720,
                "loops": 3, "note": "改好了",
            })))
            listing = asyncio.run(api_manual_sessions(limit=10))

        self.assertTrue(created["ok"])
        self.assertEqual(created["item"]["average_loop_seconds"], 150)
        self.assertEqual(updated["item"]["activity"], "江户城")
        self.assertEqual(listing["items"][0]["source"], "manual")
        self.assertEqual(listing["items"][0]["note"], "改好了")

    def test_manual_inventory_api_supports_listing_and_correction(self):
        from panel.server import (api_add_manual_inventory,
                                  api_delete_manual_inventory,
                                  api_manual_inventory,
                                  api_update_manual_inventory)

        class _Req:
            def __init__(self, body):
                self.body = body

            async def json(self):
                return self.body

        with patch("touken.telemetry._store", self.store):
            created = asyncio.run(api_add_manual_inventory(
                _Req({"resources": {"小判": 1000}, "observed_at": 100})))
            event_id = created["snapshot"]["id"]
            updated = asyncio.run(api_update_manual_inventory(
                event_id, _Req({"resources": {"小判": 1200}, "observed_at": 200})))
            listing = asyncio.run(api_manual_inventory(limit=10))
            deleted = asyncio.run(api_delete_manual_inventory(event_id))

        self.assertEqual(updated["snapshot"]["resources"], {"小判": 1200})
        self.assertEqual(listing["items"][0]["id"], event_id)
        self.assertTrue(deleted["ok"])


class SwordAnnotationStoreTests(unittest.TestCase):
    """刀帐人工标注（sword_annotations，schema v12）：同指纹 upsert、
    软删后同指纹可重建；校验失败抛 ValueError。"""

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.store = TelemetryStore(Path(self.temp.name) / "telemetry.db")

    def tearDown(self):
        self.store.close()
        self.temp.cleanup()

    def test_save_creates_with_defaults_and_lists(self):
        ann = self.store.save_sword_annotation(
            "touken_011_imagiri_no_toshiro", "2024-5-1",
            level_at_mark=99, form_confirmed="kiwame",
            keeper=True, note="要练")

        self.assertEqual(ann["sword_catalog_id"],
                         "touken_011_imagiri_no_toshiro")
        self.assertEqual(ann["kiwame_date"], "2024-5-1")
        self.assertEqual(ann["level_at_mark"], 99)
        self.assertEqual(ann["form_confirmed"], "kiwame")
        self.assertTrue(ann["keeper"])
        self.assertEqual(ann["note"], "要练")
        self.assertFalse(ann["revoked"])
        self.assertIsNotNone(ann["created_at"])
        self.assertIsNotNone(ann["updated_at"])
        listed = self.store.sword_annotations()
        self.assertEqual([a["id"] for a in listed], [ann["id"]])

    def test_same_fingerprint_upserts_only_non_none_fields(self):
        first = self.store.save_sword_annotation(
            "touken_011_imagiri_no_toshiro", "2024-5-1",
            form_confirmed="kiwame", keeper=True, note="第一版")
        second = self.store.save_sword_annotation(
            "touken_011_imagiri_no_toshiro", "2024-5-1", note="改备注")

        self.assertEqual(second["id"], first["id"])  # 更新而非新建
        self.assertEqual(second["form_confirmed"], "kiwame")  # 没传的保持
        self.assertTrue(second["keeper"])
        self.assertEqual(second["note"], "改备注")
        self.assertEqual(second["created_at"], first["created_at"])
        self.assertGreaterEqual(second["updated_at"], first["updated_at"])
        self.assertEqual(len(self.store.sword_annotations()), 1)

    def test_revoked_fingerprint_is_free_for_new_record(self):
        first = self.store.save_sword_annotation(
            "touken_011_imagiri_no_toshiro", "2024-5-1",
            form_confirmed="normal")
        revoked = self.store.revoke_sword_annotation(first["id"])
        self.assertTrue(revoked["revoked"])
        self.assertEqual(self.store.sword_annotations(), [])
        self.assertEqual(len(self.store.sword_annotations(
            include_revoked=True)), 1)

        second = self.store.save_sword_annotation(
            "touken_011_imagiri_no_toshiro", "2024-5-1",
            form_confirmed="kiwame")
        self.assertNotEqual(second["id"], first["id"])
        self.assertEqual(second["form_confirmed"], "kiwame")

    def test_validation_rejects_bad_values(self):
        for bad in (0, 100, -1, "88", True, 88.5):
            with self.subTest(bad=bad):
                with self.assertRaises(ValueError):
                    self.store.save_sword_annotation(
                        "touken_011_x", "2024-5-1", level_confirmed=bad)
        with self.assertRaises(ValueError):
            self.store.save_sword_annotation("", "2024-5-1")
        with self.assertRaises(ValueError):
            self.store.save_sword_annotation("touken_011_x", "")
        with self.assertRaises(ValueError):
            self.store.save_sword_annotation(None, None)
        with self.assertRaises(ValueError):
            self.store.save_sword_annotation(
                "touken_011_x", "2024-5-1", form_confirmed="极")
        with self.assertRaises(ValueError):
            self.store.save_sword_annotation(
                "touken_011_x", "2024-5-1", level_at_mark="九十九")
        with self.assertRaises(ValueError):
            self.store.revoke_sword_annotation(999)

    def test_level_confirmed_saves_and_upserts_like_other_fields(self):
        ann = self.store.save_sword_annotation(
            "touken_011_x", "2024-5-1", level_confirmed=99)
        self.assertEqual(ann["level_confirmed"], 99)
        # upsert：不传就不覆盖
        again = self.store.save_sword_annotation(
            "touken_011_x", "2024-5-1", note="改备注")
        self.assertEqual(again["level_confirmed"], 99)
        self.assertEqual(again["note"], "改备注")
        # 边界值 1 合法
        low = self.store.save_sword_annotation(
            "touken_011_x", "2024-5-1", level_confirmed=1)
        self.assertEqual(low["level_confirmed"], 1)

    def test_sword_annotation_api_roundtrip_and_soft_delete(self):
        from panel.server import (api_revoke_sword_annotation,
                                  api_save_sword_annotation)

        class _Req:
            def __init__(self, body):
                self.body = body

            async def json(self):
                return self.body

        with patch("touken.telemetry._store", self.store):
            created = asyncio.run(api_save_sword_annotation(_Req({
                "sword_catalog_id": "touken_031_hirano_toushirou",
                "kiwame_date": "2024/6/1", "level_at_mark": 99,
                "form_confirmed": "kiwame", "keeper": True,
                "note": "极化毕业",
            })))
            bad = asyncio.run(api_save_sword_annotation(_Req({
                "sword_catalog_id": "touken_031_hirano_toushirou",
                "kiwame_date": "2024/6/1", "form_confirmed": "maybe",
            })))
            with_level = asyncio.run(api_save_sword_annotation(_Req({
                "sword_catalog_id": "touken_031_hirano_toushirou",
                "kiwame_date": "2024/6/1", "level_confirmed": 88,
            })))
            bad_level = asyncio.run(api_save_sword_annotation(_Req({
                "sword_catalog_id": "touken_031_hirano_toushirou",
                "kiwame_date": "2024/6/1", "level_confirmed": 100,
            })))
            deleted = asyncio.run(api_revoke_sword_annotation(
                created["annotation"]["id"]))
            missing = asyncio.run(api_revoke_sword_annotation(
                created["annotation"]["id"]))

        self.assertTrue(created["ok"])
        self.assertTrue(created["annotation"]["keeper"])
        self.assertEqual(created["annotation"]["form_confirmed"], "kiwame")
        self.assertEqual(bad.status_code, 400)
        # level_confirmed 同指纹 upsert 补上，别的字段不动
        self.assertEqual(with_level["annotation"]["level_confirmed"], 88)
        self.assertEqual(with_level["annotation"]["form_confirmed"], "kiwame")
        self.assertEqual(bad_level.status_code, 400)
        self.assertEqual(deleted, {"ok": True})
        self.assertEqual(missing.status_code, 400)


class SchemaV12MigrationTests(unittest.TestCase):
    """v11 老库（没有 sword_annotations 表）原地升级到 v12：
    旧数据一条不丢，新表自动补上，标注照常读写。"""

    def _v11_db(self) -> Path:
        import sqlite3
        db = Path(tempfile.mkdtemp()) / "telemetry.db"
        conn = sqlite3.connect(str(db))
        conn.executescript("""
            CREATE TABLE metadata (key TEXT PRIMARY KEY, value TEXT NOT NULL);
            CREATE TABLE runs (run_id TEXT PRIMARY KEY, script TEXT NOT NULL,
                started_at REAL NOT NULL, ended_at REAL,
                status TEXT NOT NULL DEFAULT 'running', label TEXT);
            CREATE TABLE observations (id INTEGER PRIMARY KEY AUTOINCREMENT,
                ts REAL NOT NULL, run_id TEXT, script TEXT, kind TEXT NOT NULL,
                expected TEXT, match_mode TEXT, matched INTEGER,
                roi TEXT NOT NULL, tokens TEXT NOT NULL, error TEXT);
            CREATE TABLE events (id INTEGER PRIMARY KEY AUTOINCREMENT,
                ts REAL NOT NULL, run_id TEXT, script TEXT,
                event_type TEXT NOT NULL, payload TEXT NOT NULL);
            CREATE TABLE human_reports (id INTEGER PRIMARY KEY AUTOINCREMENT,
                created_at REAL NOT NULL, occurred_at REAL NOT NULL,
                source TEXT NOT NULL, gap_key TEXT, activities TEXT NOT NULL,
                note TEXT NOT NULL DEFAULT '', resource TEXT,
                claimed_delta REAL, group_id TEXT);
            CREATE TABLE manual_sessions (id INTEGER PRIMARY KEY AUTOINCREMENT,
                created_at REAL NOT NULL, script TEXT NOT NULL,
                started_at REAL NOT NULL, ended_at REAL NOT NULL,
                loops INTEGER NOT NULL, note TEXT NOT NULL DEFAULT '');
            CREATE TABLE sword_snapshots (id INTEGER PRIMARY KEY AUTOINCREMENT,
                captured_at REAL NOT NULL, owned INTEGER, capacity INTEGER,
                sword_count INTEGER NOT NULL DEFAULT 0, missing INTEGER,
                source TEXT, completeness TEXT);
            CREATE TABLE sword_snapshot_rows (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                snapshot_id INTEGER NOT NULL, sword_id TEXT NOT NULL,
                name_zh TEXT NOT NULL, level INTEGER, tou_level INTEGER,
                survival INTEGER, survival_max INTEGER, fatigue INTEGER,
                fatigue_max INTEGER, stats TEXT NOT NULL DEFAULT '{}',
                kiwame_date TEXT, locked INTEGER, page_no INTEGER,
                form_fact TEXT);
            INSERT INTO metadata(key, value) VALUES('schema_version', '11');
            INSERT INTO runs(run_id, script, started_at, ended_at, status,
                             label) VALUES ('old-run', 'daily', 100, 200,
                                            'completed', '老任务');
            INSERT INTO sword_snapshots(id, captured_at, owned, capacity,
                sword_count, missing, source, completeness)
                VALUES (1, 100, 2, 300, 2, 0, 'owned_inventory', 'complete');
            INSERT INTO sword_snapshot_rows(snapshot_id, sword_id, name_zh,
                level, kiwame_date, stats, form_fact)
                VALUES (1, 'touken_011_imagiri_no_toshiro', '今剑', 99,
                        '2024-5-1', '{}',
                        '{"status":"normal","evidence":["花数2/基线2"]}');
            INSERT INTO human_reports(created_at, occurred_at, source,
                activities, note) VALUES (50, 50, 'proactive', '[]', '老报备');
        """)
        conn.commit()
        conn.close()
        return db

    def test_v11_database_migrates_in_place_without_data_loss(self):
        db = self._v11_db()
        store = TelemetryStore(db)
        try:
            # 版本号原地升级，老数据原样可读
            self.assertEqual(store.summary()["schema_version"],
                             TELEMETRY_SCHEMA_VERSION)
            self.assertEqual(TELEMETRY_SCHEMA_VERSION, 15)
            self.assertEqual(store.run_summary("old-run")["label"], "老任务")
            self.assertEqual(store.human_reports()[0]["note"], "老报备")
            detail = store.sword_snapshot_detail(1)
            self.assertEqual(detail["swords"][0]["name_zh"], "今剑")
            self.assertEqual(detail["swords"][0]["form_fact"]["status"],
                             "normal")
            # 新表存在且照常读写
            cols = {row["name"] for row in store._conn().execute(
                "PRAGMA table_info(sword_annotations)").fetchall()}
            self.assertIn("form_confirmed", cols)
            self.assertIn("revoked", cols)
            ann = store.save_sword_annotation(
                "touken_011_imagiri_no_toshiro", "2024-5-1",
                form_confirmed="kiwame")
            self.assertEqual(store.sword_annotations()[0]["id"], ann["id"])
        finally:
            store.close()
        # 重复打开幂等：已有标注不丢、不重复建表
        store2 = TelemetryStore(db)
        try:
            self.assertEqual(len(store2.sword_annotations()), 1)
        finally:
            store2.close()


class SchemaV13MigrationTests(unittest.TestCase):
    """v12 老库（sword_annotations 没有 level_confirmed 列）原地升级：
    ALTER 补列，老标注一条不丢（新列为 NULL），重复打开幂等。"""

    def _v12_db(self) -> Path:
        import sqlite3
        db = Path(tempfile.mkdtemp()) / "telemetry.db"
        conn = sqlite3.connect(str(db))
        conn.executescript("""
            CREATE TABLE metadata (key TEXT PRIMARY KEY, value TEXT NOT NULL);
            CREATE TABLE sword_annotations (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                sword_catalog_id TEXT NOT NULL,
                kiwame_date TEXT NOT NULL,
                level_at_mark INTEGER,
                form_confirmed TEXT,
                keeper INTEGER NOT NULL DEFAULT 0,
                note TEXT,
                created_at REAL,
                updated_at REAL,
                revoked INTEGER NOT NULL DEFAULT 0);
            INSERT INTO metadata(key, value) VALUES('schema_version', '12');
            INSERT INTO sword_annotations(sword_catalog_id, kiwame_date,
                form_confirmed, keeper, note, created_at, updated_at, revoked)
                VALUES ('touken_011_imagiri_no_toshiro', '2024-5-1',
                        'kiwame', 1, '老标注', 100, 100, 0);
        """)
        conn.commit()
        conn.close()
        return db

    def test_v12_database_gains_level_confirmed_without_data_loss(self):
        db = self._v12_db()
        store = TelemetryStore(db)
        try:
            self.assertEqual(store.summary()["schema_version"],
                             TELEMETRY_SCHEMA_VERSION)
            cols = {row["name"] for row in store._conn().execute(
                "PRAGMA table_info(sword_annotations)").fetchall()}
            self.assertIn("level_confirmed", cols)
            # 老标注原样在，新列补成 NULL，不回填不猜测
            old = store.sword_annotations()[0]
            self.assertEqual(old["note"], "老标注")
            self.assertTrue(old["keeper"])
            self.assertIsNone(old["level_confirmed"])
            # 老行照常 upsert 补等级，别的字段不动
            updated = store.save_sword_annotation(
                "touken_011_imagiri_no_toshiro", "2024-5-1",
                level_confirmed=88)
            self.assertEqual(updated["level_confirmed"], 88)
            self.assertEqual(updated["form_confirmed"], "kiwame")
            self.assertEqual(updated["note"], "老标注")
        finally:
            store.close()
        # 重复打开幂等：列不重复加、补的值不丢
        store2 = TelemetryStore(db)
        try:
            self.assertEqual(
                store2.sword_annotations()[0]["level_confirmed"], 88)
        finally:
            store2.close()


if __name__ == "__main__":
    unittest.main()

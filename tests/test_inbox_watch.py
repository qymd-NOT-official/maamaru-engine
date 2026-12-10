"""收件箱临期提醒：30 天保存期、两档阈值、每封每档只喊一次。"""
import json
from datetime import datetime
from unittest.mock import Mock

import pytest

from panel import inbox_watch
from panel.daily_workflow import make_template

NOW = datetime(2026, 11, 14, 12, 0, 0).timestamp()


def mail(**overrides):
    base = {"mailbox_id": "100", "item_type": "1", "item_id": "51",
            "item_num": "5000", "name": "小判", "reason": "任务奖励",
            "inbox_at": "2026-11-01 12:00:00"}
    base.update(overrides)
    return base


def test_days_left_uses_thirty_day_retention():
    assert inbox_watch.days_left(mail(), NOW) == 17.0
    assert inbox_watch.days_left(mail(inbox_at="2026-10-18 12:00:00"), NOW) == 3.0
    assert inbox_watch.days_left(mail(inbox_at="2026-10-16 12:00:00"), NOW) == 1.0
    assert inbox_watch.days_left(mail(inbox_at="不是日期"), NOW) is None
    assert inbox_watch.days_left(mail(inbox_at=""), NOW) is None


def test_scan_summary_picks_earliest_future_mail_even_outside_reminder_window():
    mails = [mail(), mail(inbox_at="未知"), mail(inbox_at="2026-10-01 12:00:00"),
             mail(name="委托符", item_num=2, inbox_at="2026-10-22 12:00:00")]
    assert inbox_watch.summarize_scan(mails, NOW) == {
        "pending_count": 4,
        "nearest": {"label": "委托符×2", "expires_at": NOW + 7 * 86400},
    }
    assert inbox_watch.summarize_scan([], NOW) == {"pending_count": 0, "nearest": None}


def test_due_reminders_hit_the_right_threshold():
    fresh = mail(mailbox_id="a")                                   # 剩 17 天
    three = mail(mailbox_id="b", inbox_at="2026-10-18 12:00:00")   # 剩 3 天
    one = mail(mailbox_id="c", inbox_at="2026-10-16 12:00:00")     # 剩 1 天
    due = inbox_watch.due_reminders([fresh, three, one], NOW, {})
    assert [m["mailbox_id"] for m in due.get(3, [])] == ["b"]
    assert [m["mailbox_id"] for m in due.get(1, [])] == ["c"]


def test_three_day_reminder_does_not_silence_the_one_day_one():
    one = mail(mailbox_id="c", inbox_at="2026-10-16 12:00:00")
    # 3 天档喊过，剩 1 天时必须再喊（更急的是新一档，不是重复）
    due = inbox_watch.due_reminders([one], NOW, {"c": [3]})
    assert [m["mailbox_id"] for m in due.get(1, [])] == ["c"]
    # 1 天档也喊过才真正闭嘴
    assert inbox_watch.due_reminders([one], NOW, {"c": [1, 3]}) == {}
    # 同档不重复
    three = mail(mailbox_id="b", inbox_at="2026-10-18 12:00:00")
    assert inbox_watch.due_reminders([three], NOW, {"b": [3]}) == {}


def test_first_delivered_alert_at_one_day_marks_both_thresholds(tmp_path, monkeypatch):
    from panel import broadcaster
    channel = Mock()
    channel.announce.return_value = True
    monkeypatch.setattr(broadcaster, "get_broadcaster", lambda: channel)
    monkeypatch.setattr(inbox_watch, "load_preferences", lambda: {"qq": True, "ntfy": False})
    state = tmp_path / "state.json"
    one = mail(inbox_at="2026-10-16 12:00:00")
    lines = list(inbox_watch.process_scan([one], NOW, path=state))
    assert any("已推送" in line for line in lines)
    assert channel.announce.call_args.args[0]
    assert channel.announce.call_args.kwargs["ntfy_text"] is None
    saved = json.loads(state.read_text(encoding="utf-8"))
    assert sorted(saved["reminded"]["100"]) == [1, 3]
    # 紧接着再查一次：没新邮件临期，安静
    lines = list(inbox_watch.process_scan([one], NOW + 60, path=state))
    assert any("没有需要新提醒的临期邮件" in line for line in lines)
    assert channel.announce.call_count == 1


@pytest.mark.parametrize("ntfy", [False, True])
def test_muted_or_failed_alert_stays_pending(tmp_path, monkeypatch, ntfy):
    from panel import broadcaster
    channel = Mock()
    channel.announce.return_value = False
    monkeypatch.setattr(broadcaster, "get_broadcaster", lambda: channel)
    monkeypatch.setattr(inbox_watch, "load_preferences", lambda: {"qq": False, "ntfy": ntfy})
    state = tmp_path / "inbox.json"
    lines = list(inbox_watch.process_scan([mail(inbox_at="2026-10-16 12:00:00")], NOW, path=state))
    assert inbox_watch.load_state(state)["reminded"] == {}
    assert any(("未送达" if ntfy else "推送关闭") in line for line in lines)
    if ntfy:
        assert channel.announce.call_args.args == (None,)
        assert channel.announce.call_args.kwargs["ntfy_text"]
    else:
        channel.announce.assert_not_called()


def test_process_scan_records_summary_and_prunes_gone_mails(tmp_path):
    state = tmp_path / "state.json"
    three = mail(mailbox_id="b", inbox_at="2026-10-18 12:00:00")
    list(inbox_watch.process_scan([three], NOW, path=state, send=False))
    saved = json.loads(state.read_text(encoding="utf-8"))
    assert saved["pending_count"] == 1
    assert saved["mails"][0]["days_left"] == 3.0
    assert inbox_watch.scanned_today(saved, NOW)
    assert not inbox_watch.scanned_today(saved, NOW + 86400)
    # 邮件被领走/消失了：档案清掉，同编号新邮件不会被旧记录误封口
    list(inbox_watch.process_scan([], NOW + 3600, path=state, send=False))
    saved = json.loads(state.read_text(encoding="utf-8"))
    assert saved["reminded"] == {}
    assert saved["pending_count"] == 0


def test_mail_label_names_items_and_counts():
    assert inbox_watch.mail_label(mail()) == "小判×5000"
    assert inbox_watch.mail_label(mail(item_num="1")) == "小判"
    assert inbox_watch.mail_label(mail(name="", mailbox_id="77", item_num="1")) == "邮件#77"
    sword = mail(item_type="2", item_id="228", item_num="1")
    from touken.inbox_receipts import sword_catalog
    assert inbox_watch.mail_label(sword) == sword_catalog("228")


def test_messages_name_the_mails():
    three = mail(inbox_at="2026-10-18 12:00:00")
    qq, ntfy = inbox_watch._messages(3, [three])
    assert "小判×5000" in qq and "3 天内到期" in ntfy
    qq, ntfy = inbox_watch._messages(1, [three])
    assert "明天前" in qq and "明天前到期" in ntfy
    many = [mail(mailbox_id=str(i)) for i in range(10)]
    _, ntfy = inbox_watch._messages(3, many)
    assert "等 10 封" in ntfy


def test_scan_registered_everywhere_and_old_users_untouched():
    from panel import server, workflow
    assert "inbox_scan" in server.list_scripts()
    assert "inbox_scan" in workflow.NODE_REGISTRY
    assert "收件箱体检" in server._DAILY_STEPS
    template = make_template({"params": {}}, {}, server._DAILY_STEPS)
    assert any(node["type"] == "inbox_scan" for node in template["nodes"])
    # 老用户存过的步骤清单不含体检：保持原样，绝不自动加塞
    saved = {"params": {"daily": {"steps": ["登录", "签到"]}}}
    template = make_template(saved, {}, server._DAILY_STEPS)
    assert not any(node["type"] == "inbox_scan" for node in template["nodes"])


def test_inbox_settings_api_keeps_legacy_clock_and_saves_separately(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient
    from panel import server
    legacy = tmp_path / "panel.json"
    contents = '{"inbox_watch":{"enabled":false,"hour":8,"minute":5},"bot":{"example":"keep"}}'
    legacy.write_text(contents, encoding="utf-8")
    monkeypatch.setattr(inbox_watch, "PANEL_CONFIG_PATH", legacy)
    monkeypatch.setattr(inbox_watch, "PREFERENCES_PATH", tmp_path / "inbox_watch.json")
    monkeypatch.setattr(inbox_watch, "load_state", lambda: {})
    monkeypatch.setattr(server, "_ledger_mode", lambda: False)
    client = TestClient(server.app)
    settings = client.get("/api/inbox-watch").json()["settings"]
    assert settings == {"enabled": False, "time": "08:05", "qq": True, "ntfy": True}
    saved = {**settings, "time": "14:30", "qq": False, "ntfy": False}
    assert client.put("/api/inbox-watch", json=saved).json() == {"settings": saved}
    assert client.put("/api/inbox-watch", json={**saved, "time": "25:60"}).status_code == 400
    assert client.get("/api/inbox-watch").json()["settings"] == saved
    assert legacy.read_text(encoding="utf-8") == contents


def test_worker_relays_scan_and_records_summary_under_its_run(monkeypatch, tmp_path):
    from panel import workflow
    from touken import telemetry
    from types import SimpleNamespace

    def scan():
        yield "checked"
        return [mail()]

    monkeypatch.setenv("MAAMARU_WORKER", "1")
    monkeypatch.setenv("MAAMARU_RUN_ID", "scan-1")
    monkeypatch.setenv("MAAMARU_SCRIPT", "daily")
    database = telemetry.TelemetryStore(tmp_path / "telemetry.db")
    database.start_run("scan-1", "daily")
    monkeypatch.setattr(telemetry, "get_telemetry_store", lambda: database)
    monkeypatch.setattr(workflow.time, "time", lambda: NOW)
    process = Mock()
    monkeypatch.setattr(inbox_watch, "process_scan", process)
    output = list(workflow._run_inbox_scan(SimpleNamespace(inbox_scan_stream=scan), {}, "cfg"))
    assert output[0] == "checked"
    assert json.loads(output[1].removeprefix(inbox_watch.SCAN_OUTPUT_PREFIX)) == [mail()]
    process.assert_not_called()
    assert database.run_summary("scan-1")["inbox_scan"] == inbox_watch.summarize_scan([mail()], NOW)
    database.close()


def test_runs_api_recovers_only_the_matching_old_scan(monkeypatch, tmp_path):
    from fastapi.testclient import TestClient
    from panel import server
    from touken.telemetry import TelemetryStore

    database = TelemetryStore(tmp_path / "telemetry.db")
    for run_id, before, after in [("latest", NOW - 60, NOW + 10), ("older", NOW - 180, NOW - 90)]:
        database.start_run(run_id, "inbox_scan", started_at=before)
        database.finish_run(run_id, "completed", ended_at=after)
    monkeypatch.setattr(server, "_telemetry_store_for", lambda _server: database)
    state_path = tmp_path / "inbox_watch.json"
    state_path.write_text(json.dumps({"scanned_at": NOW, "mails": [mail()]}), encoding="utf-8")
    monkeypatch.setattr(inbox_watch, "load_state", lambda path=state_path: json.loads(path.read_text(encoding="utf-8")))
    client = TestClient(server.app)
    latest, older = client.get("/api/data/runs").json()["items"]
    assert latest["inbox_scan"] == inbox_watch.summarize_scan([mail()], NOW)
    assert older["inbox_scan"] is None
    assert client.get("/api/data/runs?server=jp").json()["items"][0]["inbox_scan"] is None
    list(inbox_watch.process_scan([], NOW + 86400, path=state_path, send=False))
    assert inbox_watch.load_state()["pending_count"] == 0
    assert client.get("/api/data/runs").json()["items"][0]["inbox_scan"] == latest["inbox_scan"]
    database.close()


def test_runner_processes_worker_scan_and_logs_only_result(monkeypatch):
    from panel import script_runner, workflow_waits
    from touken import telemetry

    mails = [mail()]
    message = "[收件箱体检] 剩余邮件已记录"
    store = Mock()
    monkeypatch.setattr(script_runner, "get_store", lambda: store)
    monkeypatch.setattr(workflow_waits, "finish", Mock())
    stats = Mock()
    stats.run_summary.return_value = None
    monkeypatch.setattr(telemetry, "get_telemetry_store", lambda: stats)
    process = Mock(return_value=iter([message]))
    monkeypatch.setattr(inbox_watch, "process_scan", process)
    child = Mock()
    child.stdout = [inbox_watch.SCAN_OUTPUT_PREFIX + json.dumps(mails)]
    child.wait.return_value = 0

    script_runner.ScriptRunner()._pump(child, "test-inbox", "inbox_scan")

    process.assert_called_once_with(mails)
    assert store.append.call_args_list[0].args == ("test-inbox", "inbox_scan", message)
    assert all(not call.args[2].startswith(inbox_watch.SCAN_OUTPUT_PREFIX)
               for call in store.append.call_args_list)

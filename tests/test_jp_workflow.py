import pytest
from fastapi.testclient import TestClient

from panel import jp_workflow, server
from touken.flow_control import FlowAborted


@pytest.mark.parametrize("node", [
    None, {"script": "forge"}, {"script": "jp-workflow"}, {"script": "jp-daily"},
    {"script": "jp-formation-preset", "params": {"preset_id": "obsolete"}},
    {"script": "jp-practice", "params": {"dry_run": "false"}},
    {"script": "jp-edocastle", "params": {"rounds": 51}},
    {"script": "jp-sortie", "params": {"rounds": True}},
    {"script": "jp-sortie", "params": {"rounds": 201}},
    {"script": "jp-sortie", "params": {"team_no": "8"}},
    {"script": "jp-sortie", "params": {"_scheduled_start": True}},
])
def test_workflow_validates_all_steps_before_opening_game(node):
    with pytest.raises(FlowAborted, match="第2步"):
        server._build_jp_workflow(None, {"nodes": [{"script": "jp-duty"}, node]})


def test_workflow_rejects_empty_and_cross_server():
    client = TestClient(server.app)
    body = {"script": "jp-workflow", "params": {"nodes": []}}
    assert client.post("/api/scripts/run", json=body).status_code == 403
    assert client.post("/api/scripts/run?server=jp", json=body).status_code == 400


def test_repeated_steps_get_separate_settings():
    steps = server._jp_workflow_plan({"nodes": [
        {"script": "jp-sortie", "params": {"rounds": 2, "team_no": "2"}},
        {"script": "jp-sortie"}, {"script": "jp-pumpkin"}]})
    assert steps[0][2]["rounds"] == 2
    assert steps[1][2]["rounds"] == 1 and steps[1][2]["team_no"] == "1"
    assert steps[2][2]["max_skips"] == 0


@pytest.mark.parametrize("failure", ["task", "return", None])
def test_workflow_checks_home_and_stops_on_failure(monkeypatch, failure):
    calls = []

    def home(startup=False):
        calls.append("start" if startup else "home")
        if not startup and failure == "return":
            raise jp_workflow.jp_daily.jp_sally.SallyStop("回城失败")

    def check(path, settings):
        calls.append("check")
        if failure == "task":
            raise FlowAborted("安全停止")
        yield "ok"

    monkeypatch.setattr(jp_workflow.jp_daily, "_home", home)
    monkeypatch.setitem(server._SCRIPTS["jp-inbox-scan"], "fn", check)
    stream = server._build_jp_workflow(None, {"nodes": [{"script": "jp-inbox-scan"}] * 2})
    if failure:
        with pytest.raises(FlowAborted, match="工作流已停止"):
            list(stream)
        assert calls == (["start", "check"] if failure == "task" else ["start", "check", "home"])
    else:
        list(stream)
        assert calls == ["start", "check", "home", "check", "home"]


def test_failed_practice_message_cannot_start_next_step(monkeypatch):
    monkeypatch.setattr(jp_workflow.jp_daily, "_home", lambda **kw: None)
    monkeypatch.setitem(server._SCRIPTS["jp-practice"], "fn", lambda *a: iter(["[演练] 到达演练失败"]))
    monkeypatch.setitem(server._SCRIPTS["jp-duty"], "fn", lambda *a: pytest.fail("不应继续"))
    with pytest.raises(FlowAborted, match="到达演练失败"):
        list(server._build_jp_workflow(None, {"nodes": [{"script": "jp-practice"}, {"script": "jp-duty"}]}))

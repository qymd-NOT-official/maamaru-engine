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

    def home(startup=False, collecting=False):
        assert not collecting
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


def test_jp_workshop_isolated_presets_layout_and_run(tmp_path, monkeypatch):
    from unittest.mock import Mock
    monkeypatch.setattr(server, "JP_DATA_DIR", tmp_path / "jp")
    monkeypatch.setattr(server._workflow, "STATUS_DIR", tmp_path)
    monkeypatch.setattr(server._home_layout, "STATUS_DIR", tmp_path)
    client = TestClient(server.app)
    path = "/api/workflows"
    jp = "?server=jp"
    catalog = client.get(path + "/nodes" + jp).json()["nodes"]
    keys = {node["type"] for node in catalog}
    assert keys == set(server.list_scripts("jp")) - {"jp-workflow", "jp-daily"}
    assert all(t.startswith("jp-") for t in keys)
    pumpkin = next(n for n in catalog if n["type"] == "jp-pumpkin")
    assert next(f for f in pumpkin["params"] if f["key"] == "max_skips")["default"] == 0
    body = {"name": "试跑", "nodes": [{"type": "jp-forge", "params": {"watch_names": ""}}]}
    for invalid in ({"after": "sleep"}, {"nodes": [{"type": "forge"}]}, {"nodes": [{"type": "jp-daily"}]}):
        assert client.post(path + jp, json={**body, **invalid}).status_code == 400
    preset = client.post(path + jp, json=body).json()["preset"]
    key = preset["id"]
    assert not any(p["id"] == key for p in client.get(path).json()["presets"])
    item = path + "/" + key + jp
    assert client.put(item, json={**body, "name": "单锻"}).json()["preset"]["name"] == "单锻"
    layout = "/api/home-layout"
    assert client.get(layout + jp).json()["entries"][0]["key"] == "jp-daily"
    data = {"order": ["wf:" + key, "jp-forge"], "hidden": ["jp-duty"]}
    entries = client.put(layout + jp, json=data).json()["entries"]
    assert entries == client.get(layout + jp).json()["entries"]
    assert entries[0]["label"] == "单锻" and entries[1]["key"] == "jp-forge"
    assert not {"daily", "jp-duty", "jp-workflow"} & {e["key"] for e in entries}
    assert not any(e["key"].startswith(("jp-", "wf:")) for e in client.get(layout).json()["entries"])
    runner = Mock(current_workflow=None)
    runner.start.return_value = "test"
    monkeypatch.setattr(server, "get_runner", lambda name: runner if name == "jp" else None)
    launch = {"script": "jp-workflow", "params": {"workflow_id": key, "nodes": [{"script": "jp-duty"}]}}
    assert client.post("/api/scripts/run" + jp, json=launch).status_code == 200
    assert runner.start.call_args.kwargs["params"]["nodes"][0]["script"] == "jp-forge"
    assert client.delete(item).status_code == 200
    assert client.post("/api/scripts/run" + jp, json=launch).status_code == 400
    assert runner.start.call_count == 1
    assert all(e["key"] != "wf:" + key for e in client.get(layout + jp).json()["entries"])


def test_old_jp_steps_are_available_without_rewriting_settings(tmp_path, monkeypatch):
    monkeypatch.setattr(server, "JP_DATA_DIR", tmp_path)
    steps = [{"script": "jp-duty", "params": {}}, None]
    saved = {"params": {"jp-workflow": {"nodes": steps}}}
    monkeypatch.setattr(server, "_load_panel_settings", lambda server: saved)
    client = TestClient(server.app)
    url = "/api/workflows"
    old, = client.get(url + "?server=jp").json()["presets"]
    assert old["nodes"][0]["type"] == "jp-duty" and len(old["nodes"]) == 2
    assert not (tmp_path / "state" / "workflows.json").exists()
    assert client.put(url + "/jp-legacy?server=jp", json=old).status_code == 400
    old["nodes"].pop()
    assert client.put(url + "/jp-legacy?server=jp", json=old).status_code == 200
    assert client.delete(url + "/jp-legacy?server=jp").status_code == 200
    assert client.get(url + "?server=jp").json()["presets"] == []
    assert saved["params"]["jp-workflow"]["nodes"] == steps


def test_explicit_collect_owns_popup_at_start_and_between_steps(monkeypatch):
    calls = []
    monkeypatch.setattr(jp_workflow.jp_daily, "_home", lambda **kw: calls.append(kw))
    script = "jp-expedition-collect"
    monkeypatch.setitem(server._SCRIPTS[script], "fn", lambda *a: iter(["checked"]))
    list(server._build_jp_workflow(None, {"nodes": [{"script": script}] * 2}))
    assert calls == [{"startup": True, "collecting": True}, {"collecting": True}, {"collecting": False}]

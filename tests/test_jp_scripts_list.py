"""日服功能页的脚本列表：日服只露日服脚本，国服永不露日服脚本。"""
from fastapi.testclient import TestClient
from panel import server


def test_jp_scripts_list_only_jp_scripts():
    client = TestClient(server.app)
    data = client.get("/api/scripts?server=jp").json()
    assert set(data["scripts"]) == {"jp-expedition", "jp-pumpkin",
                                    "jp-edocastle", "jp-sortie",
                                    "jp-expedition-collect", "jp-practice", "jp-task-rewards",
                                    "jp-sakura", "jp-forge", "jp-compose", "jp-union", "jp-sugar",
                                    "jp-duty", "jp-dismantle", "jp-inbox-scan", "jp-inbox-supplies", "jp-repair",
                                    "jp-formation-preset", "jp-daily", "jp-workflow"}
    expedition = data["scripts"]["jp-expedition"]
    assert expedition["label"] == "日服远征"
    assert {field["key"] for field in expedition["params"]} == {
        "team_no", "era", "map_slot", "map_name", "sakura_before_dispatch"}
    for key in ("jp-expedition", "jp-expedition-collect", "jp-daily"):
        toggle = next(f for f in data["scripts"][key]["params"] if f["key"] == "sakura_before_dispatch")
        assert toggle["default"] is False
    fields = {field["key"]: field for field in expedition["params"]}
    assert fields["map_name"]["default"] == "鳥羽・伏見"
    for key in ("team_no", "era", "map_slot"):
        assert [option[0] for option in fields[key]["options"]] == (
            ["1", "2", "3", "4", "5"] if key != "map_slot" else ["1", "2", "3", "4"])
    pumpkin = data["scripts"]["jp-pumpkin"]
    assert pumpkin["label"] == "日服南瓜"
    assert {field["key"] for field in pumpkin["params"]} == {
        "team_no", "difficulty", "max_skips"}
    edocastle = data["scripts"]["jp-edocastle"]
    assert edocastle["label"] == "日服江户城"
    assert {field["key"] for field in edocastle["params"]} == {
        "team_no", "difficulty", "rounds"}
    sortie = data["scripts"]["jp-sortie"]
    assert sortie["label"] == "日服合战场"
    assert {field["key"] for field in sortie["params"]} == {
        "chapter", "map_no", "team_no", "rounds",
        "stop_on_fatigue", "fatigue_threshold", "repair_threshold",
        "auto_march", "formation_mode", "formation",
        "rotate_captain", "rotate_captain_margin", "auto_equip",
        "repair_on_injury"}
    collect = data["scripts"]["jp-expedition-collect"]
    assert collect["label"] == "日服收远征"
    assert collect["params"][0]["key"] == "redispatch"
    assert collect["params"][0]["default"] is False
    practice = data["scripts"]["jp-practice"]
    assert practice["label"] == "日服演练"
    assert {field["key"]: field["default"] for field in practice["params"]} == {
        "team_no": "2", "max_wins": 3, "dry_run": True}
    assert data["scripts"]["jp-task-rewards"]["label"] == "日服任务奖励"
    assert data["scripts"]["jp-duty"]["label"] == "日服内番"
    assert data["scripts"]["jp-duty"]["params"][0]["default"] is True
    assert data["scripts"]["jp-inbox-scan"]["label"] == "日服收件箱体检"
    assert data["scripts"]["jp-repair"]["params"][0]["default"] == "2"
    steps = data["scripts"]["jp-daily"]["params"][0]
    assert steps["default"] == ["收远征", "内番", "演练", "手入", "任务奖励", "收杂物箱"]
    assert "锻刀" in steps["options"]
    assert data["scripts"]["jp-sakura"]["params"][0]["default"] == "preview"
    assert data["scripts"]["jp-forge"]["params"][0]["default"] == "preview"
    assert {"刀解", "合成", "炼糖"} <= set(steps["options"])
    for script in ("jp-compose", "jp-union", "jp-sugar"):
        assert data["scripts"][script]["params"][0]["default"] == "preview"
    assert data["scripts"]["jp-dismantle"]["params"][0]["default"] == "preview"


def test_default_scripts_list_never_includes_jp_scripts():
    client = TestClient(server.app)
    data = client.get("/api/scripts").json()
    assert "jp-expedition" not in data["scripts"]
    assert "jp-pumpkin" not in data["scripts"]
    assert "jp-edocastle" not in data["scripts"]
    assert "jp-sortie" not in data["scripts"]
    assert "jp-expedition-collect" not in data["scripts"]
    assert "jp-practice" not in data["scripts"]
    assert "jp-task-rewards" not in data["scripts"]
    assert "jp-duty" not in data["scripts"]
    assert "jp-inbox-scan" not in data["scripts"]
    assert "jp-repair" not in data["scripts"]
    assert "jp-daily" not in data["scripts"]
    assert "daily" in data["scripts"]


def test_scripts_list_rejects_unknown_server():
    client = TestClient(server.app)
    assert client.get("/api/scripts?server=tw").status_code == 400


def test_jp_repair_blacklist_starts_empty_and_saves_separately(monkeypatch, tmp_path):
    from touken import jp_repair

    cn_config = tmp_path / "touken.json"
    cn_config.write_text('{"repair":{"blacklist":["一期一振"]}}', encoding="utf-8")
    monkeypatch.setattr(server, "_CONFIG_PATH", cn_config)
    monkeypatch.setattr(jp_repair, "BLACKLIST_PATH", tmp_path / "jp" / "repair_blacklist.json")
    client = TestClient(server.app)
    assert client.get("/api/config-lists?server=jp").json() == {"repair_blacklist": []}
    assert client.post("/api/config-lists?server=jp", json={"repair_blacklist": [" 三日月宗近 "]}).status_code == 200
    assert client.get("/api/config-lists?server=jp").json() == {"repair_blacklist": ["三日月宗近"]}
    assert client.get("/api/config-lists").json()["repair_blacklist"] == ["一期一振"]
    assert cn_config.read_text(encoding="utf-8") == '{"repair":{"blacklist":["一期一振"]}}'
    assert client.post("/api/config-lists?server=jp", json={"dismantle_whitelist": []}).status_code == 400

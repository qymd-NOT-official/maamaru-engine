import asyncio
from unittest.mock import Mock

import httpx

from panel import server
from panel.log_store import LogStore
from panel.script_runner import get_runner


def test_jp_panel_skips_cn_startup_and_routes_scripts_and_logs(monkeypatch, tmp_path):
    cn = Mock(is_running=True, current_script="inbox_scan", current_run_id="cn-run", current_workflow=None,
              last_run_result=("cn-prev", "completed"))
    cn.player_control.return_value = "yielding"
    jp = Mock(is_running=True, current_script="jp-daily", current_run_id="jp-run", current_workflow=None,
              last_run_result=("jp-prev", "failed"))
    monkeypatch.setattr(server, "get_runner", lambda mode="cn": jp if mode == "jp" else cn)
    migrate = Mock(side_effect=AssertionError("JP startup must not start the CN service"))
    monkeypatch.setattr(server, "_migrate_task_parameters", migrate)
    store = LogStore(tmp_path / "logs.db")
    store.append("jp-run", "jp-daily", "JP")
    store.append("cn-run", "inbox_scan", "CN")
    monkeypatch.setattr(server, "get_store", lambda: store)

    async def check():
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=server.app),
                                     base_url="http://panel") as client:
            server.configure_app_mode(False, jp_mode=True)
            try:
                await server._startup()
                assert (await client.get("/api/app-mode")).json()["mode"] == "jp"
                assert (await client.get("/")).headers["location"] == "/?server=jp"
                status = (await client.get("/api/scripts")).json()
                assert status["run_id"] == "jp-run"
                assert status["player_control"] == "auto"
                assert (await client.post("/api/scripts/player-control", json={"hold": True})).status_code == 403
                cn.player_control.assert_not_called()
                assert status["last_result"] == {"run_id": "jp-prev", "status": "failed"}
                assert "jp-daily" in status["scripts"]
                assert "inbox_scan" not in status["scripts"]
                assert (await client.post("/api/scripts/run", json={"script": "inbox_scan"})).status_code == 403
                assert (await client.post("/api/scripts/stop?server=cn")).status_code == 403
                assert (await client.post("/api/today/execute")).status_code == 403
                assert (await client.post("/api/scripts/stop")).json() == {"ok": True}
                jp.stop.assert_called_once_with(cancel_waits=False)
                cn.stop.assert_not_called()
                assert [row["message"] for row in (await client.get("/api/logs?limit=1")).json()["logs"]] == ["JP"]
                assert (await client.get("/api/logs?run_id=cn-run")).json()["logs"] == []
            finally:
                server.configure_app_mode(None)
            status = (await client.get("/api/scripts")).json()
            assert status["run_id"] == "cn-run"
            assert status["player_control"] == "yielding"
            assert status["last_result"] == {"run_id": "cn-prev", "status": "completed"}
            assert (await client.post("/api/scripts/run", json={"script": "jp-daily"})).status_code == 403
            assert [row["message"] for row in (await client.get("/api/logs")).json()["logs"]] == ["CN"]

    try:
        asyncio.run(check())
    finally:
        store.close()
    migrate.assert_not_called()


def test_runner_instances_are_independent_and_refuse_other_servers():
    assert get_runner() is get_runner("cn")
    assert get_runner() is not get_runner("jp")
    assert get_runner("jp") is get_runner("jp")
    assert get_runner().start("jp-daily", "unused") is None
    assert get_runner("jp").start("inbox_scan", "unused") is None

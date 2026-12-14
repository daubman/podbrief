"""The MCP server is read-only and fails CLOSED.

A second assistant reviewing PodBrief is only an independent check if it cannot
edit what it reviews, and forgetting to configure a token must not silently
publish the database.
"""
import json

import pytest

from routes import mcp as M


@pytest.fixture
def client(monkeypatch):
    from flask import Flask
    app = Flask(__name__)
    app.register_blueprint(M.mcp_bp)
    return app.test_client()


def _rpc(client, method, params=None, token="secret"):
    return client.post("/mcp", json={"jsonrpc": "2.0", "id": 1,
                                     "method": method, "params": params or {}},
                       headers={"Authorization": f"Bearer {token}"})


def test_no_token_configured_refuses_everything(client, monkeypatch):
    monkeypatch.delenv("MCP_BEARER_TOKEN", raising=False)
    assert _rpc(client, "tools/list").status_code == 401


def test_empty_token_configured_still_refuses(client, monkeypatch):
    monkeypatch.setenv("MCP_BEARER_TOKEN", "   ")
    assert _rpc(client, "tools/list").status_code == 401


def test_wrong_token_is_refused(client, monkeypatch):
    monkeypatch.setenv("MCP_BEARER_TOKEN", "secret")
    assert _rpc(client, "tools/list", token="nope").status_code == 401


def test_missing_authorization_header_is_refused(client, monkeypatch):
    monkeypatch.setenv("MCP_BEARER_TOKEN", "secret")
    assert client.post("/mcp", json={"jsonrpc": "2.0", "id": 1,
                                     "method": "tools/list"}).status_code == 401


def test_initialize_reports_the_protocol(client, monkeypatch):
    monkeypatch.setenv("MCP_BEARER_TOKEN", "secret")
    r = _rpc(client, "initialize")
    assert r.status_code == 200
    assert r.get_json()["result"]["protocolVersion"] == M.PROTOCOL_VERSION


def test_tools_are_listed_and_all_read_only(client, monkeypatch):
    monkeypatch.setenv("MCP_BEARER_TOKEN", "secret")
    tools = _rpc(client, "tools/list").get_json()["result"]["tools"]
    names = {t["name"] for t in tools}
    assert {"get_funnel", "get_episode", "get_story", "search_stories",
            "get_source_health", "get_review_queue"} <= names
    # ChatGPT connectors require these two names exactly.
    assert {"search", "fetch"} <= names
    forbidden = ("create", "update", "delete", "set_", "rate", "enable",
                 "start", "run_", "write")
    assert not [n for n in names if n.startswith(forbidden)]


def test_every_tool_has_a_schema(client, monkeypatch):
    monkeypatch.setenv("MCP_BEARER_TOKEN", "secret")
    for t in _rpc(client, "tools/list").get_json()["result"]["tools"]:
        assert t["inputSchema"]["type"] == "object"
        assert t["description"]


def test_unknown_tool_is_a_jsonrpc_error(client, monkeypatch):
    monkeypatch.setenv("MCP_BEARER_TOKEN", "secret")
    r = _rpc(client, "tools/call", {"name": "drop_database", "arguments": {}})
    assert r.get_json()["error"]["code"] == -32601


def test_a_failing_tool_returns_isError_not_a_dead_call(client, monkeypatch):
    monkeypatch.setenv("MCP_BEARER_TOKEN", "secret")
    monkeypatch.setattr(M, "_funnel", lambda d: (_ for _ in ()).throw(RuntimeError("boom")))
    res = _rpc(client, "tools/call",
               {"name": "get_funnel", "arguments": {"date": "2026-09-07"}}).get_json()
    assert res["result"]["isError"] is True
    assert "boom" in res["result"]["content"][0]["text"]


def test_probe_reveals_no_data_without_a_token(client, monkeypatch):
    monkeypatch.setenv("MCP_BEARER_TOKEN", "secret")
    body = client.get("/mcp").get_json()
    assert set(body) == {"server", "protocolVersion", "transport", "configured"}
    assert json.dumps(body).count("secret") == 0


def test_the_module_exposes_no_write_helpers():
    """A reviewer that can edit what it reviews is not one."""
    suspicious = [n for n in dir(M)
                  if n.startswith(("_set", "_create", "_update", "_delete",
                                   "_write", "_rate"))]
    assert not suspicious

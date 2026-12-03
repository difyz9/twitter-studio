"""小红书 MCP：JSON-RPC 参数、错误映射与登录解析。"""

import json

import httpx
import pytest

from app.providers import xhs


def make_client(handler, token=""):
    transport = httpx.MockTransport(handler)
    return xhs.XhsClient(
        url="http://mcp.local/mcp",
        token=token,
        timeout=5,
        http_client=httpx.Client(transport=transport),
    )


def test_publish_sends_mcp_tool_call():
    seen = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["path"] = request.url.path
        seen["auth"] = request.headers.get("authorization")
        body = json.loads(request.content)
        seen["body"] = body
        return httpx.Response(200, json={
            "jsonrpc": "2.0", "id": body["id"],
            "result": {"content": [{"type": "text", "text": "内容发布成功: {NoteID:abc}"}]},
        })

    text = make_client(handler, token="secret").publish(
        title="标题", content="正文", images=["/tmp/a.jpg"], tags=["AI"]
    )

    assert text.startswith("内容发布成功")
    assert seen["path"] == "/mcp"
    assert seen["auth"] == "Bearer secret"
    assert seen["body"]["method"] == "tools/call"
    assert seen["body"]["params"]["name"] == "publish_content"
    assert seen["body"]["params"]["arguments"] == {
        "title": "标题", "content": "正文", "images": ["/tmp/a.jpg"], "tags": ["AI"],
    }


def test_tool_error_becomes_mcp_error():
    def handler(request):
        body = json.loads(request.content)
        return httpx.Response(200, json={
            "jsonrpc": "2.0", "id": body["id"],
            "result": {"isError": True, "content": [{"type": "text", "text": "发布失败: 未登录"}]},
        })

    with pytest.raises(xhs.XhsError) as exc:
        make_client(handler).publish("t", "c", ["/tmp/a.jpg"])
    assert exc.value.reason == "mcp_error"
    assert "未登录" in str(exc.value)


def test_auth_failure_and_unreachable():
    def unauthorized(request):
        return httpx.Response(401, text="no")

    with pytest.raises(xhs.XhsError) as exc:
        make_client(unauthorized).publish("t", "c", ["/tmp/a.jpg"])
    assert exc.value.reason == "auth_failed"

    def broken(request):
        raise httpx.ConnectError("refused")

    with pytest.raises(xhs.XhsError) as exc:
        make_client(broken).publish("t", "c", ["/tmp/a.jpg"])
    assert exc.value.reason == "unreachable"


def test_login_status_and_note_id():
    def handler(request):
        body = json.loads(request.content)
        if body["params"]["name"] == "check_login_status":
            return httpx.Response(200, json={
                "jsonrpc": "2.0", "id": body["id"],
                "result": {"content": [{"type": "text", "text": "❌ 未登录"}]},
            })
        return httpx.Response(200, json={
            "jsonrpc": "2.0", "id": body["id"],
            "result": {"content": [{"type": "text", "text": "ok"}]},
        })

    logged_in, message = make_client(handler).login_status()
    assert logged_in is False
    assert "未登录" in message
    assert xhs.parse_result_note_id("内容发布成功: {NoteID:66aa}") == "66aa"
    assert xhs.parse_result_note_id("no id") == ""


def test_login_qrcode_returns_data_uri():
    def handler(request):
        body = json.loads(request.content)
        return httpx.Response(200, json={
            "jsonrpc": "2.0", "id": body["id"],
            "result": {"content": [
                {"type": "text", "text": "请用小红书 App 扫码登录"},
                {"type": "image", "mimeType": "image/png", "data": "AAAABBBB"},
            ]},
        })

    result = make_client(handler).login_qrcode()
    assert result["logged_in"] is False
    assert result["image"] == "data:image/png;base64,AAAABBBB"
    assert "扫码" in result["message"]


def test_login_qrcode_already_logged_in():
    def handler(request):
        body = json.loads(request.content)
        return httpx.Response(200, json={
            "jsonrpc": "2.0", "id": body["id"],
            "result": {"content": [{"type": "text", "text": "你当前已处于登录状态"}]},
        })

    result = make_client(handler).login_qrcode()
    assert result["logged_in"] is True
    assert result["image"] == ""

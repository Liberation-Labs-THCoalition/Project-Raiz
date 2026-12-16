"""Every dry-run output must say the data is invented: the report text itself, and
every response the MCP server gives in --dry-run mode.

Follows Kat's (AlleyTill) --demo banner, PR #1: her banner labels the CLI; these
labels travel with the report text and the MCP JSON, which an agent can relay
without the banner.
"""
from __future__ import annotations

import json
from datetime import datetime, timezone

import pytest

import raiz_mcp_server
from raiz.community.query import (
    DEMO_REPORT_NOTICE, DEMO_SOURCES_LINE, CommunityQueryEngine, CommunityReport,
)
from raiz_mcp_server import DRY_RUN_NOTICE, label_dry_run

REAL_SOURCES_LINE = "Data sources: EPA ECHO, EPA TRI, AirNow, PurpleAir, US Census ACS, SEC EDGAR."


# -- The report text -------------------------------------------------------

@pytest.mark.asyncio
async def test_dry_run_report_says_it_is_invented_first_and_last():
    report = await CommunityQueryEngine(dry_run=True).query("99999")
    assert report.dry_run is True
    lines = report.summarize().splitlines()
    notice = DEMO_REPORT_NOTICE.format(zip="99999")
    assert lines[0] == notice and lines[-1] == notice
    assert "describes 99999 or anywhere real" in notice
    assert DEMO_SOURCES_LINE in lines
    assert REAL_SOURCES_LINE not in lines        # it must not claim sources it never used


def test_live_report_carries_no_demo_label():
    report = CommunityReport(zip_code="62701", timestamp=datetime.now(timezone.utc))
    assert report.dry_run is False
    text = report.summarize()
    assert "INVENTED" not in text and DEMO_SOURCES_LINE not in text
    assert text.splitlines()[-1] == REAL_SOURCES_LINE


# -- The label function ----------------------------------------------------

def test_label_puts_the_notice_first_in_a_json_object():
    out = json.loads(label_dry_run(json.dumps({"zip_code": "1", "demo": False})))
    assert list(out)[:2] == ["demo", "demo_notice"]
    assert out["demo"] is True and out["demo_notice"] == DRY_RUN_NOTICE
    assert out["zip_code"] == "1"


@pytest.mark.parametrize("text", ["plain text", json.dumps([1, 2]), "", json.dumps("s")])
def test_label_prefixes_anything_that_is_not_a_json_object(text):
    out = label_dry_run(text)
    assert out.startswith(DRY_RUN_NOTICE) and out.endswith(text)


def test_notice_says_the_data_is_invented():
    assert "INVENTED DATA" in DRY_RUN_NOTICE and "no data source was contacted" in DRY_RUN_NOTICE


# -- The MCP server, through its own request handlers ----------------------

def _server(dry_run: bool):
    """create_server needs the MCP SDK with decorator handlers (mcp 1.x)."""
    if not raiz_mcp_server.HAS_MCP:
        pytest.skip("MCP SDK not installed")
    from mcp.server import Server
    if not hasattr(Server, "call_tool"):
        pytest.skip("raiz_mcp_server.py targets the mcp 1.x Server API")
    return raiz_mcp_server.create_server(dry_run=dry_run)


async def _call(server, name, arguments):
    import mcp.types as types
    req = types.CallToolRequest(
        method="tools/call",
        params=types.CallToolRequestParams(name=name, arguments=arguments))
    result = await server.request_handlers[types.CallToolRequest](req)
    return [c.text for c in result.root.content]


async def _read(server, uri):
    import mcp.types as types
    req = types.ReadResourceRequest(
        method="resources/read", params=types.ReadResourceRequestParams(uri=uri))
    result = await server.request_handlers[types.ReadResourceRequest](req)
    return [c.text for c in result.root.contents]


# One call per tool, an unknown tool and a missing argument: every path out of
# call_tool, the error paths included.
TOOL_CALLS = [
    ("raiz_ask", {"zip_code": "99999"}),
    ("raiz_monitor", {"zip_code": "99999"}),
    ("raiz_permits", {"zip_code": "99999"}),
    ("raiz_permits", {"facility_id": "110000000001"}),
    ("raiz_permits", {}),
    ("raiz_foia", {"facility_name": "Springfield Chemical Corp", "state": "IL"}),
    ("raiz_health", {}),
    ("raiz_no_such_tool", {}),
    ("raiz_ask", {"zip_code": ""}),
]


@pytest.mark.asyncio
@pytest.mark.parametrize("name,arguments", TOOL_CALLS)
async def test_every_dry_run_tool_response_says_the_data_is_invented(name, arguments):
    texts = await _call(_server(dry_run=True), name, arguments)
    assert texts
    for text in texts:
        payload = json.loads(text)
        assert payload.get("demo") is True
        assert payload.get("demo_notice") == DRY_RUN_NOTICE


@pytest.mark.asyncio
async def test_dry_run_ask_summary_carries_the_label_on_its_own():
    """An agent may relay only the 'summary' string, so it must be labelled too."""
    (text,) = await _call(_server(dry_run=True), "raiz_ask", {"zip_code": "99999"})
    summary = json.loads(text)["summary"]
    assert summary.startswith(DEMO_REPORT_NOTICE.format(zip="99999"))
    assert REAL_SOURCES_LINE not in summary


@pytest.mark.asyncio
@pytest.mark.parametrize("uri", ["raiz://config", "raiz://values", "raiz://nothing"])
async def test_every_dry_run_resource_says_the_data_is_invented(uri):
    texts = await _read(_server(dry_run=True), uri)
    assert texts
    for text in texts:
        payload = json.loads(text)
        assert payload.get("demo") is True
        assert payload.get("demo_notice") == DRY_RUN_NOTICE


@pytest.mark.asyncio
@pytest.mark.parametrize("name,arguments", [
    ("raiz_health", {}),
    ("raiz_foia", {"facility_name": "X", "state": "IL"}),
    ("raiz_no_such_tool", {}),
])
async def test_live_mode_responses_are_not_labelled(name, arguments):
    """Calls that contact no source even in live mode: the label is dry-run only."""
    for text in await _call(_server(dry_run=False), name, arguments):
        payload = json.loads(text)
        assert "demo" not in payload and "demo_notice" not in payload


# -- Round 2: everything else the server sends in dry run ----------------------
#
# The SDK's own responses (input-validation errors, tools/list, resources/list,
# initialize, an exception raised while handling a request) are labelled at the
# server level, outside the SDK's handlers.

import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
from raiz_mcp_server import DRY_RUN_DESCRIPTION_PREFIX  # noqa: E402


def _says_invented(text: str) -> bool:
    """A JSON object labelled demo, or any other text whose first line is the notice."""
    try:
        payload = json.loads(text)
    except ValueError:
        payload = None
    if isinstance(payload, dict):
        return payload.get("demo") is True and payload.get("demo_notice") == DRY_RUN_NOTICE
    return text.startswith(DRY_RUN_NOTICE + "\n")


async def _call_result(server, name, arguments):
    import mcp.types as types
    req = types.CallToolRequest(
        method="tools/call",
        params=types.CallToolRequestParams(name=name, arguments=arguments))
    return (await server.request_handlers[types.CallToolRequest](req)).root


async def _list(server, kind):
    import mcp.types as types
    if kind == "tools":
        req = types.ListToolsRequest(method="tools/list")
        return (await server.request_handlers[types.ListToolsRequest](req)).root.tools
    req = types.ListResourcesRequest(method="resources/list")
    return (await server.request_handlers[types.ListResourcesRequest](req)).root.resources


# Arguments the SDK rejects against the tool's inputSchema before our handler runs.
SDK_INVALID_CALLS = [
    ("raiz_ask", {}),                                   # zip_code is required
    ("raiz_foia", {"facility_name": "X"}),              # state is required
    ("raiz_ask", {"zip_code": 99999}),                  # not of type 'string'
]


@pytest.mark.asyncio
@pytest.mark.parametrize("name,arguments", SDK_INVALID_CALLS)
async def test_dry_run_sdk_input_validation_errors_say_the_data_is_invented(name, arguments):
    result = await _call_result(_server(dry_run=True), name, arguments)
    assert result.isError is True
    texts = [c.text for c in result.content]
    assert texts and all(_says_invented(t) for t in texts)
    assert any("Input validation error" in t for t in texts)   # the SDK's own error, labelled


@pytest.mark.asyncio
@pytest.mark.parametrize("name,arguments", SDK_INVALID_CALLS)
async def test_live_sdk_input_validation_errors_are_not_labelled(name, arguments):
    result = await _call_result(_server(dry_run=False), name, arguments)
    assert result.isError is True
    for c in result.content:
        assert DRY_RUN_NOTICE not in c.text and "Input validation error" in c.text


@pytest.mark.asyncio
@pytest.mark.parametrize("kind,count", [("tools", 5), ("resources", 2)])
async def test_dry_run_listings_say_every_tool_and_resource_is_invented(kind, count):
    items = await _list(_server(dry_run=True), kind)
    assert len(items) == count
    for item in items:
        assert item.description.startswith(DRY_RUN_DESCRIPTION_PREFIX)
        assert len(item.description) > len(DRY_RUN_DESCRIPTION_PREFIX)   # the real description follows


@pytest.mark.asyncio
@pytest.mark.parametrize("kind", ["tools", "resources"])
async def test_live_listings_are_not_labelled(kind):
    for item in await _list(_server(dry_run=False), kind):
        assert "DRY RUN" not in (item.description or "")


def test_initialize_instructions_are_the_notice_in_dry_run_only():
    assert _server(dry_run=True).create_initialization_options().instructions == DRY_RUN_NOTICE
    assert _server(dry_run=False).create_initialization_options().instructions is None


@pytest.mark.asyncio
async def test_dry_run_set_in_the_config_file_labels_too(tmp_path):
    cfg = tmp_path / "raiz.json"
    cfg.write_text(json.dumps({"dry_run": True}))
    _server(dry_run=False)                      # skips unless the mcp 1.x API is there
    server = raiz_mcp_server.create_server(config_path=str(cfg))
    assert server.create_initialization_options().instructions == DRY_RUN_NOTICE
    result = await _call_result(server, "raiz_ask", {})
    assert all(_says_invented(c.text) for c in result.content)


@pytest.mark.asyncio
async def test_dry_run_exception_while_handling_a_request_says_the_data_is_invented(
        tmp_path, monkeypatch):
    """read_text on a directory raises: the JSON-RPC error's message is labelled."""
    from mcp.shared.exceptions import McpError
    (tmp_path / "VALUES.json").mkdir()
    monkeypatch.setattr(raiz_mcp_server, "CONFIG_DIR", tmp_path)
    try:
        await _read(_server(dry_run=True), "raiz://values")
        error = None
    except McpError as err:
        error = err.error
    assert error is not None, "reading a directory as VALUES.json should have failed"
    assert error.message.startswith(DRY_RUN_NOTICE + " ")


@pytest.mark.asyncio
async def test_live_resource_read_is_not_labelled_and_takes_the_sdks_anyurl():
    """The SDK hands read_resource a pydantic AnyUrl; str(uri) makes that work."""
    try:
        texts = await _read(_server(dry_run=False), "raiz://config")
        failure = None
    except Exception as err:            # e.g. AttributeError: 'AnyUrl' has no 'endswith'
        texts, failure = [], repr(err)
    assert failure is None, f"live resource read raised {failure}"
    (text,) = texts
    payload = json.loads(text)
    assert payload["dry_run"] is False
    assert "demo" not in payload and "demo_notice" not in payload


@pytest.mark.asyncio
async def test_live_engine_report_is_not_labelled():
    """The engine sets report.dry_run from its own mode, not always True.

    The sources are swapped for their offline versions, so nothing is contacted;
    the engine itself is in live mode.
    """
    from raiz.community import query as q
    engine = CommunityQueryEngine(dry_run=False)
    engine.echo = q.EchoSource(dry_run=True)
    engine.tri = q.TriSource(dry_run=True)
    engine.airnow = q.AirNowSource(dry_run=True)
    engine.purpleair = q.PurpleAirSource(dry_run=True)
    engine.census = q.CensusSource(dry_run=True)
    engine.sec = q.SecEdgarSource(dry_run=True)
    report = await engine.query("62701")
    assert report.dry_run is False
    text = report.summarize()
    assert "INVENTED" not in text and text.splitlines()[-1] == REAL_SOURCES_LINE


def _run(*args):
    env = dict(os.environ, PYTHONIOENCODING="utf-8", COLUMNS="200")
    return subprocess.run([sys.executable, *args], cwd=ROOT, capture_output=True,
                          text=True, encoding="utf-8", env=env, timeout=60)


def test_demo_help_says_invented_example_data():
    out = _run("-m", "raiz", "query", "--help")
    assert out.returncode == 0
    assert "Invented example data (no API calls)" in out.stdout


def test_server_dry_run_help_says_invented_example_data():
    if not raiz_mcp_server.HAS_MCP:
        pytest.skip("MCP SDK not installed")
    out = _run("raiz_mcp_server.py", "--help")
    assert out.returncode == 0
    assert "Invented example data instead of real API calls" in " ".join(out.stdout.split())


async def _over_stdio(dry_run: bool):
    """Start the real server process, speak MCP to it over stdio, return what it said."""
    import anyio
    from mcp import ClientSession, StdioServerParameters
    from mcp.client.stdio import stdio_client
    _server(dry_run)                             # skips unless the mcp 1.x API is there
    args = [str(ROOT / "raiz_mcp_server.py")] + (["--dry-run"] if dry_run else [])
    params = StdioServerParameters(command=sys.executable, args=args, cwd=str(ROOT))
    try:
        with anyio.fail_after(60):
            async with stdio_client(params) as (read, write):
                async with ClientSession(read, write) as session:
                    init = await session.initialize()
                    tools = (await session.list_tools()).tools
                    invalid = await session.call_tool("raiz_ask", {})
                    health = await session.call_tool("raiz_health", {})
    except Exception as err:            # e.g. the process died at startup: "Connection closed"
        return None, repr(err)
    return (init, tools, invalid, health), None


@pytest.mark.asyncio
async def test_real_server_process_starts_and_labels_over_stdio_in_dry_run():
    """main() passes the initialization options, so the process starts and answers."""
    said, failure = await _over_stdio(dry_run=True)
    assert failure is None, f"the server process did not answer: {failure}"
    init, tools, invalid, health = said
    assert init.instructions == DRY_RUN_NOTICE
    assert len(tools) == 5
    assert all(t.description.startswith(DRY_RUN_DESCRIPTION_PREFIX) for t in tools)
    assert invalid.isError is True
    assert all(_says_invented(c.text) for c in invalid.content)
    assert all(_says_invented(c.text) for c in health.content)


@pytest.mark.asyncio
async def test_real_server_process_live_mode_is_not_labelled_over_stdio():
    said, failure = await _over_stdio(dry_run=False)
    assert failure is None, f"the server process did not answer: {failure}"
    init, tools, invalid, health = said
    assert init.instructions is None
    assert not any("DRY RUN" in (t.description or "") for t in tools)
    for c in list(invalid.content) + list(health.content):
        assert DRY_RUN_NOTICE not in c.text


# -- The server-level labeller on its own -----------------------------------

def _mcp_types():
    _server(dry_run=True)                        # skips unless the mcp 1.x API is there
    import mcp.types as types
    return types


def test_tool_result_with_no_text_gets_a_notice_item_first():
    types = _mcp_types()
    image = types.ImageContent(type="image", data="AAAA", mimeType="image/png")
    result = types.ServerResult(types.CallToolResult(content=[image], isError=False))
    content = raiz_mcp_server._label_dry_run_result(result).root.content
    assert getattr(content[0], "text", None) == DRY_RUN_NOTICE
    assert list(content[1:]) == [image]


def test_structured_tool_content_is_labelled_first():
    types = _mcp_types()
    result = types.ServerResult(types.CallToolResult(
        content=[types.TextContent(type="text", text="{}")],
        structuredContent={"zip_code": "1", "demo": False}, isError=False))
    structured = raiz_mcp_server._label_dry_run_result(result).root.structuredContent
    assert list(structured)[:2] == ["demo", "demo_notice"]
    assert structured["demo"] is True and structured["zip_code"] == "1"


@pytest.mark.asyncio
async def test_an_mcp_error_raised_by_a_handler_is_relabelled():
    types = _mcp_types()
    from mcp.shared.exceptions import McpError

    async def failing(req):
        raise McpError(types.ErrorData(code=-32602, message="bad params"))

    class FakeServer:
        request_handlers = {types.CallToolRequest: failing}

    raiz_mcp_server._label_all_dry_run_responses(FakeServer)
    try:
        await FakeServer.request_handlers[types.CallToolRequest](None)
        error = None
    except McpError as err:
        error = err.error
    assert error is not None
    assert error.code == -32602
    assert error.message == f"{DRY_RUN_NOTICE} bad params"

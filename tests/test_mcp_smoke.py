"""Test the smoke client's exit status against a scripted MCP stdio peer."""

import json
from pathlib import Path
import subprocess
import sys

import pytest

SCRIPT = Path(__file__).with_name("mcp_smoke.py")
PEER = """
import json, sys
replies = iter(json.loads(sys.argv[1]))
for line in sys.stdin:
    msg = json.loads(line)
    if 'id' in msg:
        print(json.dumps({'jsonrpc': '2.0', 'id': msg['id'], **next(replies)}), flush=True)
"""
INIT = {"result": {"serverInfo": {"name": "example", "version": "0.1"}}}
LIST = {"result": {"tools": [{"name": "example"}]}}


def reply(text, **fields):
    return {"result": {"content": [{"type": "text", "text": text}], **fields}}


def run_smoke(options, *replies):
    return subprocess.run([sys.executable, str(SCRIPT), *options, "--",
                           sys.executable, "-c", PEER, json.dumps(replies)],
                          capture_output=True, text=True, timeout=10)


def test_expectations_use_full_text_before_print_limit():
    completed = run_smoke(["--call", "example", "--expect", "example=ответ", "--expect", "example=key=value"],
                          INIT, LIST, reply("x" * 70000 + "ответ key=value"))
    assert completed.returncode == 0, completed.stderr
    assert "key=value" not in completed.stdout


def test_missing_expectation_in_second_call_fails():
    completed = run_smoke(["--call", "example", "--call", "example", "--expect", "example=success"],
                          INIT, LIST, reply("success"), reply("different"))
    assert completed.returncode == 1
    assert "missing 'success'" in completed.stderr


@pytest.mark.parametrize("failure", [
    pytest.param(reply("expected", isError=True), id="mcp-isError"),
    pytest.param(reply('Tool execution failed\n\nTool: example\nError: expected'), id="client-error"),
    pytest.param(reply('API request failed\n\nTool: example\nStatus: 500\nMessage:\nexpected'), id="portal-error"),
    pytest.param(reply('{"error": "expected"}'), id="seaf-json-error"),
    pytest.param(reply('[{"answer": []}, {"error": "expected"}]'), id="partial-batch-error"),
    pytest.param(reply("expected", structuredContent={"error": "expected"}), id="structured-error"),
])
def test_tool_errors_fail_even_if_expectation_matches(failure):
    completed = run_smoke(["--call", "example", "--expect", "example=expected"], INIT, LIST, failure)
    assert completed.returncode == 1
    assert "TOOL ERROR" in completed.stdout


@pytest.mark.parametrize("tool", ["inspect_sections", "example"])
def test_section_row_errors_are_specific_to_inspect_sections(tool):
    completed = run_smoke(["--call", tool, "--expect", f"{tool}=expected"], INIT, LIST,
                          reply('{"sections":[{"section":"expected"},{"error":"not found"}]}'))
    assert completed.returncode == (1 if tool == "inspect_sections" else 0)


def test_server_truncation_fails_even_if_expectation_matches():
    text = '[{"id": "expected"}, {"error"\n\n[truncated: showing 29 of 40 chars — narrow your query]'
    completed = run_smoke(["--call", "example", "--expect", "example=expected"], INIT, LIST, reply(text))
    assert completed.returncode == 1
    assert "SERVER-TRUNCATED OUTPUT" in completed.stdout


@pytest.mark.parametrize(("tool", "payload", "truncated"), [
    ("list_problems", {"items_truncated": True, "items": [], "total": 2}, True),
    ("answer_business_question", [{"question": 1, "answer_count": 3, "omitted": "ask separately"}], True),
    ("find_relation_paths", {"paths": [], "count": 10, "truncated": True}, True),
    ("get_relations", {"outgoing": [], "note": "Some groups truncated to 20 items (see count)."}, True),
    ("get_relations", {"outgoing": [], "note": "regular note"}, False),
    ("example", {"items_truncated": True, "omitted": "regular data field", "truncated": True,
                 "note": "Some groups truncated to 20 items"}, False),
])
def test_json_truncation_markers_are_tool_specific(tool, payload, truncated):
    marker = list(payload[0] if isinstance(payload, list) else payload)[-1]
    completed = run_smoke(["--call", tool, "--expect", f"{tool}={marker}"], INIT, LIST, reply(json.dumps(payload)))
    assert completed.returncode == (1 if truncated else 0)
    assert ("SERVER-TRUNCATED OUTPUT" in completed.stdout) is truncated


def test_nested_data_error_field_is_not_a_tool_error():
    completed = run_smoke(["--call", "example", "--expect", "example=expected"], INIT, LIST,
                          reply('{"entity": {"error": "expected"}}'))
    assert completed.returncode == 0, completed.stderr


@pytest.mark.parametrize("index", [0, 1, 2], ids=["initialize", "tools-list", "tools-call"])
def test_protocol_errors_fail(index):
    replies = [INIT, LIST, reply("success")]
    replies[index] = {"error": {"code": -32603, "message": "peer error"}}
    completed = run_smoke(["--call", "example"], *replies)
    assert completed.returncode == 1
    assert "PROTOCOL ERROR" in completed.stdout + completed.stderr


@pytest.mark.parametrize("spec", ["example", "example=", "missing=value"])
def test_invalid_or_unmatched_expectation_is_rejected(spec):
    completed = run_smoke(["--call", "example", "--expect", spec])
    assert completed.returncode == 2
    assert "--expect" in completed.stderr

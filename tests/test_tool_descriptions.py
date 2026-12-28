"""Tests for tool descriptions."""

import os
import re
import sys
from pathlib import Path

import pytest
from mcp.types import ListToolsRequest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from seaf_mcp import __version__
from seaf_mcp.config import Config
from seaf_mcp.endpoint_catalog import load_catalog
from seaf_mcp.server import SeafMCPServer

BASE = "http://seaf.test"
CATALOG = os.path.join(os.path.dirname(__file__), "..", "endpoints.json")

TRIGGER_MARKER = "Когда вызывать:"
NEXT_STEP_MARKER = "Дальше:"

PAIRS = [
    ("describe_section", "inspect_sections"),
    ("seaf_jsonata_query", "query_dataset"),
    ("list_entities", "find_entities"),
]

pytestmark = pytest.mark.anyio


@pytest.fixture
def anyio_backend():
    return "asyncio"


async def get_tools():
    server = SeafMCPServer(
        Config(api_base_url=BASE, max_response_chars=50000, health_check_path="/h"),
        load_catalog(CATALOG))
    try:
        handler = server.server.request_handlers[ListToolsRequest]
        result = await handler(ListToolsRequest(method="tools/list"))
        return result.root.tools
    finally:
        await server.cleanup()


async def test_server_reports_package_version():
    server = SeafMCPServer(Config(api_base_url=BASE, health_check_path="/h"), load_catalog(CATALOG))
    try:
        assert server.server.create_initialization_options().server_version == __version__
    finally:
        await server.cleanup()


async def test_every_description_has_trigger_and_next_step():
    tools = await get_tools()
    assert tools
    for t in tools:
        assert TRIGGER_MARKER in t.description, t.name
        assert NEXT_STEP_MARKER in t.description, t.name


async def test_every_tool_is_listed_in_readme():
    readme = (Path(__file__).resolve().parents[1] / "README.md").read_text(encoding="utf-8")
    section = readme.split("## Доступные tools\n", 1)[1].split("\n## ", 1)[0]
    names = set(re.findall(r"^\| `([a-z0-9_]+)` \|", section, re.MULTILINE))
    missing = sorted({t.name for t in await get_tools()} - names)
    assert not missing, f"Tools missing from README.md: {', '.join(missing)}"


async def test_paired_tools_cross_reference():
    tools = await get_tools()
    desc = {t.name: t.description for t in tools}
    for a, b in PAIRS:
        assert b in desc[a], f"{a} не ссылается на {b}"
        assert a in desc[b], f"{b} не ссылается на {a}"


async def test_search_tools_entity_first():
    tools = await get_tools()
    desc = {t.name: t.description for t in tools}
    # в описаниях поиска сущности/разделы идут раньше имён функций JSONata
    for name in ("find_entities", "list_entities"):
        d = desc[name]
        first_section = min(d.find(x) for x in ("раздел", "система", "объект") if d.find(x) >= 0)
        for fn in ("$lookup", "$filter", "$sift"):
            assert fn not in d or d.find(fn) > first_section, name


async def test_schemas_unchanged():
    tools = await get_tools()
    for t in tools:
        assert t.inputSchema.get("additionalProperties") is False, t.name


async def test_list_problems_describes_coverage_and_filtered_zero():
    tools = {tool.name: tool for tool in await get_tools()}
    t = tools["list_problems"]
    for marker in ("coverage", "total: 0", "по фильтру", "правила могут быть отключены"):
        assert marker in t.description
    assert "get_seaf_core_api_core_storage_problems" in t.description
    assert "get_seaf_core_api_core_storage_problems" in tools
    assert t.inputSchema["required"] == []
    args = t.inputSchema["properties"]
    assert set(args) == {"group", "rule_id", "object_id", "mode", "include_empty", "limit"}
    assert args["mode"]["enum"] == ["Пробел", "Условие допуска", "Нарушение"]
    assert args["include_empty"]["default"] is False and args["limit"]["default"] == 50


async def test_business_question_describes_selector_parameters_and_followup():
    t = next(tool for tool in await get_tools() if tool.name == "answer_business_question")
    for marker in ("вариант", "эффект", "риск", "трасс", "answer", "unknown", "omitted",
                   "get_entity", "get_relations"):
        assert marker in t.description
    assert t.inputSchema["required"] == ["question"]
    args = t.inputSchema["properties"]
    assert set(args) == {"question", "change", "system", "date"}
    assert args["question"]["anyOf"] == [
        {"type": "integer", "minimum": 1, "maximum": 14}, {"type": "string", "enum": ["all"]},
    ]
    assert "13 — Что разбор изменил; что осталось без разбора" in args["question"]["description"]
    assert "1–13" in args["change"]["description"]
    assert "seaf.company.systems" in args["system"]["description"]
    assert "дата правил портала" in args["date"]["description"]

"""Tests for the high-level validation problems tool."""

import json
import os
import sys
from pathlib import Path
from unittest.mock import AsyncMock

import httpx
import pytest
import respx
import yaml

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from seaf_mcp.config import Config
from seaf_mcp.endpoint_catalog import load_catalog
from seaf_mcp.problems import load_business_rules
from seaf_mcp.seaf_tools import SeafTools
from seaf_mcp.server import SeafMCPServer

BASE = "http://seaf.test"
PROBLEMS_PATH = "/seaf-core/api/core/storage/problems/"
GROUP = "seaf.metamodel.business"
R06, SCHEMA = f"{GROUP}.r06", f"{GROUP}.schema"
CORE = "example.validator.core"
WARMUP_HINT = "портал, возможно, ещё прогревается: повторите через несколько минут"

pytestmark = pytest.mark.anyio


@pytest.fixture
def anyio_backend():
    return "asyncio"


@pytest.fixture
async def server():
    s = SeafMCPServer(Config(api_base_url=BASE, _env_file=None), load_catalog(ROOT / "endpoints.json"))
    s.rest_client.retry_delays = (0, 0, 0)
    try:
        yield s
    finally:
        await s.cleanup()


@pytest.fixture
def demo_rows():
    return json.loads((ROOT / "tests/fixtures/business/problems.json").read_text(encoding="utf-8"))


def fake_tools(rows, *, business=True):
    catalog = {"root_keys": ["seaf.company.business.changes" if business else "seaf.company.systems"],
               "sections": []}
    return SeafTools(AsyncMock(return_value=catalog), read_problems=AsyncMock(return_value=rows))


def validator(validator_id, *items):
    return {"id": validator_id, "title": f"Title for {validator_id}", "items": list(items)}


def problem(validator_id, object_id, mode, rule_id, detail):
    return {
        "uid": f"{validator_id}.{object_id}.{detail}",
        "title": f"{mode}: нужно проверить — тестовый объект",
        "location": f"/entities/seaf.company.business.options/card?id={object_id}",
        "correction": "Исправьте объект.",
        "description": "Описание проблемы.",
        "object_id": object_id,
        "rule_id": rule_id,
        "mode": mode,
    }


@pytest.fixture
def mixed_rows():
    return [
        validator(GROUP),
        validator(R06, problem(R06, "demo.option.a", "Пробел", "R-06", "d01"),
                  problem(R06, "demo.option.a", "Пробел", "R-06", "d02"),
                  problem(R06, "demo.option.b", "Условие допуска", "R-06", "d03")),
        validator(SCHEMA, problem(SCHEMA, "demo.option.a", "Нарушение", "schema", "required")),
        validator(CORE, {"uid": "example.validator.core.demo.option.a", "title": "Проблема другого пакета",
                         "object_id": "demo.option.a"}),  # no rule_id or mode
        validator("example.validator.empty"),
    ]


@pytest.mark.parametrize(("filters", "expected"), [
    ({}, {R06: 3, SCHEMA: 1, CORE: 1}),
    ({"group": GROUP}, {R06: 3, SCHEMA: 1}),
    ({"group": "example.validator"}, {CORE: 1}),
    ({"rule_id": "R-06"}, {R06: 3}),
    ({"rule_id": "schema"}, {SCHEMA: 1}),
    ({"object_id": "demo.option.a"}, {R06: 2, SCHEMA: 1, CORE: 1}),
    ({"object_id": "demo.option.b"}, {R06: 1}),
    ({"mode": "Условие допуска"}, {R06: 1}),
    ({"mode": "Нарушение"}, {SCHEMA: 1}),
    ({"mode": "Пробел"}, {R06: 2}),
    ({"group": GROUP, "rule_id": "R-06", "object_id": "demo.option.a", "mode": "Пробел"}, {R06: 2}),
    ({"rule_id": "R-05"}, {}),
    ({"rule_id": "schema", "mode": "Пробел"}, {}),
])
async def test_exact_filters_and_counts(mixed_rows, filters, expected):
    response = await fake_tools(mixed_rows).list_problems(filters)
    assert response["summary"] == [
        {"validator": validator_id, "title": f"Title for {validator_id}", "count": count}
        for validator_id, count in expected.items()
    ]
    assert response["total"] == len(response["items"]) == sum(expected.values())
    for item in response["items"]:
        for field in ("rule_id", "object_id", "mode"):
            if field in filters:
                assert item[field] == filters[field]


async def test_include_empty_applies_after_group_and_item_filters(mixed_rows):
    mixed_rows[0]["items"] = [{"uid": "demo.group-not-a-validator"}]
    response = await fake_tools(mixed_rows).list_problems(
        {"group": GROUP, "rule_id": "schema", "include_empty": True})
    assert [(r["validator"], r["count"]) for r in response["summary"]] == [(R06, 0), (SCHEMA, 1)]
    assert response["total"] == 1


@pytest.mark.parametrize(("args", "length"), [({}, 50), ({"limit": 1}, 1), ({"limit": 2.0}, 2), ({"limit": 0}, 0)])
async def test_global_limit_does_not_shorten_counts(args, length):
    items = [{"uid": f"demo.problem.{i}"} for i in range(53)]
    rows = [validator(CORE, *items[:51]), validator("example.validator.more", *items[51:])]
    response = await fake_tools(rows, business=False).list_problems(args)
    assert len(response["items"]) == length
    assert [i["uid"] for i in response["items"]] == [i["uid"] for i in items[:length]]
    assert response["total"] == 53 and [s["count"] for s in response["summary"]] == [51, 2]


@pytest.mark.parametrize("limit", [-1, 1.5, True, "3"])
async def test_limit_rejects_invalid_input_without_portal_call(limit):
    tools = fake_tools([])
    assert "error" in await tools.list_problems({"limit": limit})
    tools.read_problems.assert_not_awaited()


async def test_business_items_keep_portal_fields_and_include_rule(mixed_rows):
    response = await fake_tools(mixed_rows).list_problems({})
    first, *_, core = response["items"]
    assert first == {**mixed_rows[1]["items"][0], "validator": R06, "rule": load_business_rules()[R06]}
    assert first["rule"]["uid"] == "SEAF-BUSINESS-R06"
    assert core == {**mixed_rows[-2]["items"][0], "validator": CORE}
    assert "rule" not in mixed_rows[1]["items"][0]


@pytest.mark.parametrize("group", [GROUP, R06, "seaf.metamodel.bus", ""])
async def test_complete_coverage_does_not_depend_on_filters(demo_rows, group):
    response = await fake_tools(demo_rows).list_problems({"group": group, "rule_id": "R-05"})
    assert response == {"summary": [], "items": [], "total": 0,
                        "coverage": {"expected": 21, "present": 21, "missing": []}}


async def test_partial_coverage_lists_missing_even_with_no_matching_problems(demo_rows):
    rows = [row for row in demo_rows if row["id"] != R06]
    rows.append(validator(f"{GROUP}.extra"))  # unknown rules do not count toward coverage
    response = await fake_tools(rows).list_problems({"group": GROUP})
    assert response["total"] == 0
    assert response["coverage"] == {"expected": 21, "present": 20, "missing": [R06]}
    assert "r06" in response["note"] and WARMUP_HINT not in response["note"]


async def test_business_group_row_is_not_a_validator():
    response = await fake_tools([validator(GROUP)]).list_problems({"group": GROUP, "include_empty": True})
    assert response["summary"] == response["items"] == [] and response["total"] == 0
    assert response["coverage"] == {"expected": 21, "present": 0, "missing": sorted(load_business_rules())}
    assert WARMUP_HINT in response["note"] and "r06" in response["note"]


async def test_excluded_business_group_skips_catalog_lookup(mixed_rows):
    tools = fake_tools(mixed_rows)
    response = await tools.list_problems({"group": "example.validator"})
    assert response["total"] == 1 and "coverage" not in response and "note" not in response
    tools.run_query.assert_not_awaited()


async def test_without_business_module_lists_other_groups(mixed_rows):
    tools = fake_tools(mixed_rows[-2:], business=False)
    response = await tools.list_problems({"include_empty": True})
    assert [(r["validator"], r["count"]) for r in response["summary"]] == [(CORE, 1), ("example.validator.empty", 0)]
    assert response["total"] == 1 and "coverage" not in response and "note" not in response
    tools.run_query.assert_awaited_once()


@respx.mock
async def test_nonempty_portal_response_is_filtered_and_enriched(server, mixed_rows):
    route = respx.get(f"{BASE}{PROBLEMS_PATH}").respond(200, json=mixed_rows)
    catalog = respx.post(f"{BASE}/seaf-core/api/core/storage/jsonata").respond(
        200, json={"root_keys": ["seaf.company.business.changes"], "sections": []})
    response = json.loads(await server._execute_tool(
        "list_problems", {"group": GROUP, "rule_id": "R-06", "mode": "Пробел", "limit": 1}))
    assert response["summary"] == [{"validator": R06, "title": f"Title for {R06}", "count": 2}]
    assert response["total"] == 2
    item, = response["items"]
    assert item == {**mixed_rows[1]["items"][0], "validator": R06, "rule": load_business_rules()[R06]}
    assert response["coverage"]["present"] == 2
    assert route.call_count == catalog.call_count == 1


@respx.mock
async def test_empty_array_is_warmup_and_raw_tool_remains_available(server):
    route = respx.get(f"{BASE}{PROBLEMS_PATH}").respond(200, json=[])
    response = json.loads(await server._execute_tool("list_problems", {}))
    assert response["error"] and response["hint"] == WARMUP_HINT and "total" not in response
    raw = await server._execute_tool("get_seaf_core_api_core_storage_problems", {})
    assert "Status:\n200" in raw and "result is empty ([])" in raw
    assert route.call_count == 2


@pytest.mark.parametrize(("exc_type", "calls"), [(httpx.ReadTimeout, 1), (httpx.ConnectTimeout, 4)])
@respx.mock
async def test_real_rest_timeout_is_warmup(server, exc_type, calls):
    route = respx.get(f"{BASE}{PROBLEMS_PATH}").mock(side_effect=exc_type("slow"))
    response = json.loads(await server._execute_tool("list_problems", {}))
    assert "timed out" in response["error"] and response["hint"] == WARMUP_HINT and "total" not in response
    assert route.call_count == calls


@respx.mock
async def test_connection_error_has_no_warmup_hint(server):
    route = respx.get(f"{BASE}{PROBLEMS_PATH}").mock(side_effect=httpx.ConnectError("refused"))
    response = await server._execute_tool("list_problems", {})
    assert "Cannot connect" in response and WARMUP_HINT not in response
    assert route.call_count == 4


@respx.mock
async def test_http_error_has_no_warmup_hint(server):
    respx.get(f"{BASE}{PROBLEMS_PATH}").respond(403, json={"message": "Forbidden"})
    response = await server._execute_tool("list_problems", {})
    assert "403" in response and "Forbidden" in response and WARMUP_HINT not in response


@pytest.mark.parametrize("payload", [{}, "[]", [{"id": CORE, "title": "Core", "items": ""}]])
@respx.mock
async def test_bad_response_shape_has_no_warmup_hint(server, payload):
    respx.get(f"{BASE}{PROBLEMS_PATH}").respond(200, json=payload)
    response = await server._execute_tool("list_problems", {})
    assert "Invalid validation problems response" in response and WARMUP_HINT not in response


@respx.mock
async def test_raw_json_without_content_type_is_parsed(server):
    rows = [validator(CORE)]
    respx.get(f"{BASE}{PROBLEMS_PATH}").respond(200, content=json.dumps(rows))
    response = json.loads(await server._execute_tool(
        "list_problems", {"group": CORE, "include_empty": True}))
    assert response["summary"] == [{"validator": CORE, "title": rows[0]["title"], "count": 0}]


@respx.mock
async def test_response_size_cap_keeps_json_and_counts(server):
    items = [{"uid": f"demo.problem.{i}", "description": "т" * 1100} for i in range(55)]
    respx.get(f"{BASE}{PROBLEMS_PATH}").respond(200, json=[validator(CORE, *items)])
    text = await server._execute_tool("list_problems", {"group": CORE})
    assert len(text) <= server.config.max_response_chars
    response = json.loads(text)
    assert response["items_truncated"] is True
    assert 0 < len(response["items"]) < 50
    assert response["items"] == [{**i, "validator": CORE} for i in items[:len(response["items"])]]
    assert response["total"] == response["summary"][0]["count"] == 55


@respx.mock
async def test_warmup_coverage_fits_minimum_response_cap(server):
    server.config.max_response_chars = 1000
    respx.get(f"{BASE}{PROBLEMS_PATH}").respond(200, json=[validator(GROUP)])
    respx.post(f"{BASE}/seaf-core/api/core/storage/jsonata").respond(
        200, json={"root_keys": ["seaf.company.business.changes"], "sections": []})
    text = await server._execute_tool("list_problems", {"group": GROUP, "include_empty": True})
    assert len(text) <= 1000
    response = json.loads(text)
    assert response["coverage"] == {"expected": 21, "present": 0, "missing": sorted(load_business_rules())}
    assert response["summary"] == response["items"] == [] and response["total"] == 0
    assert WARMUP_HINT in response["note"]
    assert all(validator_id.rsplit(".", 1)[-1] in response["note"] for validator_id in load_business_rules())


@respx.mock
async def test_oversized_summary_explains_how_to_get_counts(server):
    server.config.max_response_chars = 1000
    prefixes = [f"{CORE}.{i}." for i in range(5)]
    rows = [validator(f"{prefix}{i}", {"uid": f"demo.problem.{group}.{i}"})
            for group, prefix in enumerate(prefixes) for i in range(5)]
    respx.get(f"{BASE}{PROBLEMS_PATH}").respond(200, json=rows)
    text = await server._execute_tool("list_problems", {"group": CORE, "limit": 0})
    assert len(text) <= 1000
    response = json.loads(text)
    assert response["total"] == 25 and response["error"]
    assert "group" in response["hint"] and "MAX_RESPONSE_CHARS" in response["hint"]

    counts = {}
    for prefix in prefixes:
        subset = json.loads(await server._execute_tool("list_problems", {"group": prefix, "limit": 0}))
        assert subset["items"] == [] and subset["total"] == 5
        counts.update({row["validator"]: row["count"] for row in subset["summary"]})
    assert counts == {row["id"]: 1 for row in rows}


@pytest.mark.skipif(not os.getenv("SEAF_METAMODEL_PATH"), reason="SEAF_METAMODEL_PATH not set")
def test_business_rules_match_registry():
    path = Path(os.environ["SEAF_METAMODEL_PATH"]) / "docs/business-module/registry.yaml"
    registry = yaml.safe_load(path.read_text(encoding="utf-8"))
    prefix = registry["package"]["validators_group"] + "."
    uid_prefix = registry["package"]["validators_uid_prefix"]
    expected = {prefix + v["name"]: (uid_prefix + v["uid"], v["title"]) for v in registry["validators"]}
    rules = load_business_rules()
    assert len(expected) == len(rules) == 21
    assert {rule_id: (rule["uid"], rule["title"]) for rule_id, rule in rules.items()} == expected
    assert all(rule["checks"].strip() and rule["correction"].strip() for rule in rules.values())


@pytest.mark.skipif(not os.getenv("SEAF_NOBIZ_IT_URL"), reason="SEAF_NOBIZ_IT_URL not set")
async def test_list_problems_on_portal_without_business_module():
    server = SeafMCPServer(Config(api_base_url=os.environ["SEAF_NOBIZ_IT_URL"], request_timeout=300, _env_file=None),
                           load_catalog(ROOT / "endpoints.json"))
    try:
        result = json.loads(await server._execute_tool("list_problems", {"include_empty": True}))
        assert set(result) == {"summary", "items", "total"}
        assert any(row["validator"].startswith("archtool.") for row in result["summary"])
        assert all(not row["validator"].startswith(GROUP) for row in result["summary"])
        assert result["total"] == sum(row["count"] for row in result["summary"])
    finally:
        await server.cleanup()

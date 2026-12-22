"""Compare the current MCP to the e6e1498 control portal baseline."""

import json
import os
from pathlib import Path
import sys

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from seaf_mcp.config import Config
from seaf_mcp.endpoint_catalog import load_catalog
from seaf_mcp.seaf_tools import SeafTools
from seaf_mcp.server import SeafMCPServer

URL = os.environ.get("SEAF_NOBIZ_IT_URL")
BASELINE = Path(__file__).parent / "fixtures" / "nobiz" / "baseline.json"

# Paths from the response root: strings are object keys, None matches array indexes only.
# A permitted path may be added, removed or changed; siblings are still compared.
ALLOWED_DIFFERENCES: set[tuple[str, tuple[str | int | None, ...]]] = {
    # M02: additive name and module annotations; legacy descriptions remain exact.
    ("list_sections", (None, "title")),
    ("list_sections", (None, "module")),
    ("describe_section", ("title",)),
    ("describe_section", ("module",)),
    ("inspect_sections", ("sections", None, "title")),
    ("inspect_sections", ("sections", None, "module")),
    # M03: additive annotations; keep comparing counts, titles and field names.
    ("describe_section", ("outgoing_relation_fields", None, "versioned")),
    ("describe_section", ("incoming_relation_fields", None, "versioned")),
    ("inspect_sections", ("sections", None, "outgoing_relation_fields", None, "versioned")),
    ("inspect_sections", ("sections", None, "incoming_relation_fields", None, "versioned")),
    ("get_relations", ("outgoing", None, "items", None, "refs")),
    ("get_relations", ("outgoing", None, "items", None, "ambiguous")),
    ("get_relations", ("incoming", None, "items", None, "refs")),
    ("get_relations", ("incoming", None, "target_section")),
    # M04: schema-level version marker, not a change to the route itself.
    ("find_relation_paths", ("paths", None, None, "versioned")),
}
# M03 also permits section-aware grouping/filtering of links, exercised below.
# Do not exempt whole groups or outgoing target_section from the baseline;
# the added incoming target_section for the duplicated ID is checked explicitly.
MISSING = object()


@pytest.fixture
def anyio_backend():
    return "asyncio"


@pytest.fixture(scope="module")
def control_server():
    # Create/close the async client in each test (below), but load the catalog once.
    return Config(api_base_url=URL, request_timeout=300, _env_file=None), load_catalog(ROOT / "endpoints.json")


def assert_response(tool, expected, actual, path=()):
    wildcard_path = tuple(None if isinstance(key, int) else key for key in path)
    if (tool, path) in ALLOWED_DIFFERENCES or (tool, wildcard_path) in ALLOWED_DIFFERENCES:
        return
    if isinstance(expected, dict) and isinstance(actual, dict):
        for key in sorted(expected.keys() | actual.keys()):
            assert_response(tool, expected.get(key, MISSING), actual.get(key, MISSING), (*path, key))
    elif isinstance(expected, list) and isinstance(actual, list):
        for i in range(max(len(expected), len(actual))):
            assert_response(tool, expected[i] if i < len(expected) else MISSING,
                            actual[i] if i < len(actual) else MISSING, (*path, i))
    else:
        assert type(expected) is type(actual) and expected == actual, f"{tool}: response differs at {path!r}"


def cases():
    # Even collection must not require a baseline when an ordinary offline test
    # run does not request the stand. With the URL set a missing file is an error.
    if not URL:
        return [pytest.param(None, id="offline", marks=pytest.mark.skip(reason="SEAF_NOBIZ_IT_URL not set"))]
    rows = json.loads(BASELINE.read_text(encoding="utf-8"))
    assert rows, "No-business baseline is empty"
    return [pytest.param(row, id=f"{row['tool']}-{i}") for i, row in enumerate(rows)]


@pytest.mark.anyio
@pytest.mark.parametrize("row", cases())
async def test_tool_response_without_business(row, control_server):
    server = SeafMCPServer(*control_server)
    try:
        actual = json.loads(await server._execute_tool(row["tool"], row["arguments"]))
        assert_response(row["tool"], row["response"], actual)
        if row["tool"] == "get_relations" and row["arguments"]["id"] == "example.shared.catalog":
            group, = actual["incoming"]
            assert group["target_section"] == "seaf.company.ba.products"
    finally:
        await server.cleanup()


@pytest.mark.anyio
@pytest.mark.skipif(not URL, reason="SEAF_NOBIZ_IT_URL not set")
async def test_business_question_reports_missing_module(control_server):
    server = SeafMCPServer(*control_server)
    try:
        response = await server._execute_tool("answer_business_question", {"question": 1, "change": "example.change"})
        assert json.loads(response) == {"error": "Бизнес-модуль не подключён: нет разделов seaf.company.business.*"}
    finally:
        await server.cleanup()


@pytest.mark.anyio
@pytest.mark.skipif(not URL, reason="SEAF_NOBIZ_IT_URL not set")
async def test_list_problems_serves_core_validators_without_business(control_server):
    server = SeafMCPServer(*control_server)
    try:
        # Compare a real core group to the raw portal rows. Also call without a
        # group so the tool checks for business coverage and omits it on this stand.
        group = "seaf.metamodel.ai"
        raw_rows = await server.read_problems()
        assert all(not row["id"].startswith("seaf.metamodel.business") for row in raw_rows)
        all_expected = [{"validator": row["id"], "title": row["title"], "count": len(row["items"])}
                        for row in raw_rows]
        expected = [row for row in all_expected if row["validator"].startswith(group)]
        assert any(row["validator"] == "seaf.metamodel.ai.solutions.schema" for row in expected)
        args = {"include_empty": True, "limit": 0}
        scoped = json.loads(await server._execute_tool("list_problems", {**args, "group": group}))
        assert scoped == {"summary": expected, "items": [], "total": sum(row["count"] for row in expected)}
        unfiltered = json.loads(await server._execute_tool("list_problems", args))
        assert unfiltered == {"summary": all_expected, "items": [], "total": sum(row["count"] for row in all_expected)}
    finally:
        await server.cleanup()


@pytest.mark.anyio
async def test_core_only_multitarget_sections_and_incoming_filter():
    """M03's section-resolution exception also applies without the business module."""
    systems, people, services = ("seaf.company." + name for name in ("systems", "people", "services"))
    source = "seaf.company.sys_components"
    service_ref = {"$ref": f"#/$rels/{services}.service"}
    person_ref = {"$ref": f"#/$rels/{people}.person"}
    system_ref = {"$ref": f"#/$rels/{systems}.system"}
    schema = {"properties": {source: {"patternProperties": {".*": {"properties": {
        "mixed": {"items": {"anyOf": [service_ref, person_ref]}},
        "wrong": {"anyOf": [person_ref, system_ref]},
        "single": service_ref,
    }}}}}}
    shared, outside, missing, one = ("example." + name for name in ("shared", "outside", "missing", "one"))
    component_id = "example.component"
    component = {"title": "Component", "mixed": [shared, outside, missing, one],
                 "wrong": one, "single": missing}
    targets = [
        {"id": shared, "section": services, "title": "Shared service"},
        {"id": shared, "section": people, "title": "Shared person"},
        {"id": outside, "section": systems, "title": "Outside the allowed sections"},
        {"id": one, "section": services, "title": "Only in services"},
    ]
    lookups = []

    async def run_query(q):
        if q == "$manifestschema()":
            return schema
        if q.startswith("$ids:="):
            lookups.append(json.JSONDecoder().raw_decode(q.removeprefix("$ids:="))[0])
            return targets
        if "$merge" in q:
            return {source: [{"id": component_id, "v": component}]}
        if q.startswith(f'$id:="{component_id}";'):
            return {"section": source, "entity": component}
        if q.startswith(f'$id:="{one}";'):
            return {"section": services, "entity": {"title": "Only in services"}}
        raise AssertionError(q)

    tools = SeafTools(run_query)
    outgoing = (await tools.get_relations({"id": component_id, "direction": "out"}))["outgoing"]
    mixed = {g["target_section"]: g for g in outgoing if g["field"] == "mixed"}
    assert set(mixed) == {None, people, services}
    assert mixed[None]["count"] == 2
    assert mixed[None]["items"] == [{"id": outside, "title": None}, {"id": missing, "title": None}]
    assert mixed[people]["items"] == [{"id": shared, "title": "Shared person", "ambiguous": True}]
    assert mixed[services]["items"] == [{"id": shared, "title": "Shared service", "ambiguous": True},
                                        {"id": one, "title": "Only in services"}]
    single, = [g for g in outgoing if g["field"] == "single"]
    assert single["target_section"] == services and single["items"] == [{"id": missing, "title": None}]
    assert lookups == [sorted({shared, outside, missing, one})]

    incoming = (await tools.get_relations({"id": one, "direction": "in"}))["incoming"]
    assert incoming == [{"field": "mixed", "section": source, "count": 1,
                          "items": [{"id": component_id, "title": "Component"}]}]
    assert len(lookups) == 1

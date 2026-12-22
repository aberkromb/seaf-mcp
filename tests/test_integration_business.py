"""Integration against the public business demo; see fixtures/business/README.md."""

import json
import os
from pathlib import Path
import sys

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from seaf_mcp.config import Config
from seaf_mcp.endpoint_catalog import load_catalog
from seaf_mcp.seaf_tools import BUSINESS_PREFIX, SeafTools, lit
from seaf_mcp.server import SeafMCPServer

URL = os.environ.get("SEAF_BIZ_IT_URL")
pytestmark = [pytest.mark.anyio, pytest.mark.skipif(not URL, reason="SEAF_BIZ_IT_URL not set")]


@pytest.fixture
def anyio_backend():
    return "asyncio"


@pytest.fixture
async def server():
    s = SeafMCPServer(Config(api_base_url=URL, request_timeout=300, _env_file=None),
                      load_catalog(ROOT / "endpoints.json"))
    try:
        yield s
    finally:
        await s.cleanup()


async def test_demo_changes_count(server):
    query = '$count($keys($lookup($, "seaf.company.business.changes")))'
    assert await server.run_jsonata(query) >= 4


async def test_get_demo_change(server):
    entity_id = "demo.change.smb_monthly"
    response = json.loads(await server._execute_tool("get_entity", {"id": entity_id}))
    assert response["id"] == entity_id
    assert response["section"] == "seaf.company.business.changes"
    assert response["entity"]["title"]


async def test_direct_jsonata_accepts_params(server):
    # The public JSONata tool and run_jsonata do not accept params.
    response = await server.rest_client.call(
        "POST", "/seaf-core/api/core/storage/jsonata",
        body={"query": "($params.x)", "params": {"x": "ok"}},
    )
    assert response.is_success()
    assert response.body == "ok"


async def test_business_section_catalog(server):
    sections = json.loads(await server._execute_tool("list_sections", {}))
    business = [row for row in sections if row["module"] == "business"]
    assert len(business) == 23
    change = next(row for row in business if row["section"] == "seaf.company.business.changes")
    assert change["title"] == "Изменения"
    assert change["part"] == "V. Изменение"
    assert change["description"]
    assert await server.seaf_tools.has_business_module() is True


async def test_get_entity_version_selection_and_refs(server):
    args = {"id": "demo.metric.revenue"}
    latest = json.loads(await server._execute_tool("get_entity", args))
    first = json.loads(await server._execute_tool("get_entity", {**args, "version": 1}))
    full = json.loads(await server._execute_tool("get_entity", {**args, "version": "all"}))
    full_by_number = {item["version"]: item for item in full["entity"].pop("versions")}
    assert full.keys() == {"id", "section", "entity"}
    assert latest["versions_available"] == first["versions_available"] == [1, 2]
    assert latest["latest"] == first["latest"] == 2
    for result, number in ((latest, 2), (first, 1)):
        assert result["entity"] == full["entity"] and result["version_data"] == full_by_number[number]

    response = json.loads(await server._execute_tool("get_entity", {"id": "demo.target.smb_regions"}))
    assert response["version_refs"] == [{"field": "measured_by.metric_ref", "ref": args["id"], "version": 2,
                                         "title": full["entity"]["title"], "exists": True}]

    option = json.loads(await server._execute_tool("get_entity", {"id": "demo.option.smb_monthly.v1"}))
    assert option["latest"] == 1 and len(option["version_data"]["delta"]) == 11
    assert "versions" not in option["entity"]
    assert option["version_refs"] and all(ref["exists"] for ref in option["version_refs"])


async def test_version_lookup_is_section_aware_in_jsonata(server):
    metrics, plans, source = (BUSINESS_PREFIX + name for name in ("metrics", "measurement_plans", "targets"))
    shared, malformed, source_id = "example.shared", "example.malformed", "example.target"
    model = {
        metrics: {
            shared: {"title": "Metric", "versions": [{"version": 1}]},
            malformed: {"title": "Malformed", "versions": [[{"version": 2}], {"version": [2]}, {"version": "2"}]},
        },
        plans: {shared: {"title": "Plan", "versions": [{"version": 2}]}},
        source: {source_id: {
            "metric": {"metric_ref": shared, "version": 2},
            "plan": {"plan_ref": shared, "version": 2},
            "malformed": {"metric_ref": malformed, "version": 2},
            "absent": {"metric_ref": "example.absent", "version": 2},
        }},
    }
    def pair(key, target):
        return {"properties": {key: {"$ref": f"#/$rels/{target}"}, "version": {"type": "integer"}}}

    metric_pair = pair("metric_ref", f"{metrics}.metric")
    fields = {field: metric_pair for field in ("metric", "malformed", "absent")}
    fields["plan"] = pair("plan_ref", f"{plans}.plan")
    schema = {"properties": {source: {"patternProperties": {".*": {"properties": fields}}}}}
    queries = []

    async def query_on_literal_model(query):
        if query == "$manifestschema()":
            return schema
        queries.append(query)
        # Use the real portal JSONata engine, without altering the demo model.
        return await server.run_jsonata(f"{lit(model)}.({query})")

    tools = SeafTools(query_on_literal_model)
    row = await tools.get_entity({"id": source_id})
    assert row["version_refs"] == [
        {"field": field, "ref": ref, "version": 2, "title": title, "exists": exists}
        for field, ref, title, exists in (
            ("absent.metric_ref", "example.absent", None, False),
            ("malformed.metric_ref", malformed, "Malformed", False),
            ("metric.metric_ref", shared, "Metric", False),
            ("plan.plan_ref", shared, "Plan", True),
        )
    ]
    assert len(queries) == 2  # Entity read plus one combined target lookup.
    missing, selected = await tools.get_entity({"id": shared, "version": 2})
    assert set(missing) == {"error", "versions_available"} and missing["versions_available"] == [1]
    assert selected["section"] == plans and selected["version_data"] == {"version": 2}
    assert (await tools.get_entity({"id": malformed}))["versions_available"] == []


async def test_revenue_relations_include_version(server):
    response = json.loads(await server._execute_tool("get_relations", {"id": "demo.metric.revenue"}))
    assert response["section"] == "seaf.company.business.metrics"
    group = next(g for g in response["incoming"] if g["field"] == "measured_by.metric_ref")
    assert group["section"] == "seaf.company.business.targets"
    item = next(i for i in group["items"] if i["id"] == "demo.target.smb_regions")
    assert item["refs"] == [{"version": 2}]


async def test_option_relations_fit_default_limit(server):
    entity_id = "demo.option.smb_monthly.v1"
    text = await server._execute_tool("get_relations", {"id": entity_id})
    response = json.loads(text)  # Truncated output would not be a complete result.
    assert response["id"] == entity_id and response["incoming"]
    assert len(text) <= Config.model_fields["max_response_chars"].default
    items = [(g["target_section"], i) for g in response["outgoing"]
             if g["field"] == "versions.delta.object_ref" for i in g["items"]]
    assert len(items) == len({i["id"] for _, i in items}) == 11
    section, offer = next((s, i) for s, i in items if i["id"] == "demo.offer.promo_monthly")
    assert section == "seaf.company.business.offers"
    assert offer["refs"] == [{"row": "d01", "source_version": 1}]
    evidence = next(g for g in response["incoming"] if g["field"] == "subject.delta.option_ref")
    assert {i["id"]: i["refs"] for i in evidence["items"]} == {
        "demo.evidence.smb_monthly.e3": [{"version": 1, "target_row": "d01"}],
        "demo.evidence.smb_monthly.e4": [{"version": 1, "target_row": "d11"}],
    }


async def test_list_problems_on_business_demo(server):
    group = "seaf.metamodel.business"
    response = json.loads(await server._execute_tool("list_problems", {"group": group}))
    assert response == {"summary": [], "items": [], "total": 0,
                        "coverage": {"expected": 21, "present": 21, "missing": []}}
    with_empty = json.loads(await server._execute_tool("list_problems", {"group": group, "include_empty": True}))
    assert len(with_empty["summary"]) == 21
    assert all(row["count"] == 0 and row["validator"].startswith(group + ".") for row in with_empty["summary"])

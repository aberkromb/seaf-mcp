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

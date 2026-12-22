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

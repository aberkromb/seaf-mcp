"""Tests for reading document text by entity ID."""

import hashlib
import sys
from pathlib import Path

import httpx
import pytest
import respx

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from seaf_mcp.config import Config
from seaf_mcp.endpoint_catalog import load_catalog
from seaf_mcp.server import SeafMCPServer

BASE = "http://seaf.test"
STORAGE = f"{BASE}/seaf-core/api/core/storage"
SECTION = "seaf.company.artefacts"
DOC = "example.adr.adr_0001"
TEXT = "## Решение\n\nВыбран вариант 1.\n"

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


def url(location, file_path):
    return f"{STORAGE}/{hashlib.md5(location.encode()).hexdigest()}/{file_path}"


def mock_entity(router, entity, section=SECTION):
    rows = [] if entity is None else [{"section": section, "entity": entity}]
    router.post(f"{STORAGE}/jsonata").mock(return_value=httpx.Response(200, json=rows))


def markdown(text=TEXT):
    return httpx.Response(200, text=text, headers={"content-type": "text/markdown; charset=UTF-8"})


async def test_returns_text_with_title_status_and_version(server):
    with respx.mock as router:
        mock_entity(router, {"title": "ADR 0001", "status": "Действующий", "version": "0.2", "template": "adr.md"})
        router.get(url(f"/{SECTION}/{DOC}/template", "adr.md")).mock(return_value=markdown())
        out = await server._execute_tool("get_document", {"id": DOC})
    assert out.startswith(f"id: {DOC}\nsection: {SECTION}\ntitle: ADR 0001\nstatus: Действующий\nversion: 0.2\n\n")
    assert out.endswith(TEXT)


async def test_falls_back_to_object_location(server):
    with respx.mock as router:
        mock_entity(router, {"template": "adr.md"})
        first = router.get(url(f"/{SECTION}/{DOC}/template", "adr.md")).mock(
            return_value=httpx.Response(403, json={"error": "Access denied"}))
        router.get(url(f"/{SECTION}/{DOC}", "adr.md")).mock(return_value=markdown())
        out = await server._execute_tool("get_document", {"id": DOC})
    assert first.called and TEXT in out


async def test_parent_directories_and_special_characters_are_encoded(server):
    with respx.mock as router:
        mock_entity(router, {"template": "../общие/a b?.md"})
        route = router.get(url__startswith=STORAGE).mock(return_value=markdown())
        await server._execute_tool("get_document", {"id": DOC})
    raw = route.calls.last.request.url.raw_path.decode()
    assert raw.endswith("/%E2%86%90/%D0%BE%D0%B1%D1%89%D0%B8%D0%B5/a%20b%3F.md")


@pytest.mark.parametrize("entity,message", [
    (None, "not found"), ({"title": "Без файла"}, "no document"), ({"template": " "}, "no document"),
])
async def test_missing_entity_or_template_is_explained(server, entity, message):
    with respx.mock as router:
        mock_entity(router, entity)
        out = await server._execute_tool("get_document", {"id": DOC})
    assert "error" in out and message in out


@pytest.mark.parametrize("status,message", [(404, "Document file 'adr.md'"), (403, "Access denied")])
async def test_portal_errors_are_reported(server, status, message):
    body = (httpx.Response(404, text="<html>ENOENT /var/www/secret</html>", headers={"content-type": "text/html"})
            if status == 404 else httpx.Response(403, json={"error": "Access denied"}))
    with respx.mock as router:
        mock_entity(router, {"template": "adr.md"})
        router.get(url__startswith=STORAGE).mock(return_value=body)
        out = await server._execute_tool("get_document", {"id": DOC})
    assert message in out and "/var/www" not in out


async def test_long_document_is_truncated_with_a_note(server):
    server.config.max_response_chars = 500
    with respx.mock as router:
        mock_entity(router, {"template": "adr.md"})
        router.get(url__startswith=STORAGE).mock(return_value=markdown("а" * 2000))
        out = await server._execute_tool("get_document", {"id": DOC})
    assert len(out) <= 500 and "[truncated:" in out

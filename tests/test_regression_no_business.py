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
from seaf_mcp.server import SeafMCPServer

URL = os.environ.get("SEAF_NOBIZ_IT_URL")
BASELINE = Path(__file__).parent / "fixtures" / "nobiz" / "baseline.json"

# Paths from the response root: strings are object keys, None matches array indexes only.
# A permitted path may be added, removed or changed; siblings are still compared.
ALLOWED_DIFFERENCES: set[tuple[str, tuple[str | int | None, ...]]] = {
    ("list_sections", (None, "title")),
    ("list_sections", (None, "module")),
    ("describe_section", ("title",)),
    ("describe_section", ("module",)),
    ("inspect_sections", ("sections", None, "title")),
    ("inspect_sections", ("sections", None, "module")),
}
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
    finally:
        await server.cleanup()

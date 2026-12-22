"""Offline checks of the M01 publication guards, without a portal or Git worktree."""

import json
from pathlib import Path
import runpy
import sys
from types import SimpleNamespace

import pytest

FIXTURES = Path(__file__).resolve().parent / "fixtures"
SNAPSHOT = runpy.run_path(str(FIXTURES / "business" / "snapshot.py"))
CAPTURE = runpy.run_path(str(FIXTURES / "nobiz" / "capture.py"))


def test_rejects_unpinned_registry(tmp_path):
    registry = tmp_path / "registry.yaml"
    registry.write_text("links: []\n", encoding="utf-8")
    with pytest.raises(ValueError, match="pinned M01 metamodel commit"):
        SNAPSHOT["load_registry"](registry)


def test_rejects_dangling_foreign_id_in_business_prose():
    obj = {"id": "demo.change.smb_monthly", "description": "Linked to private.system.retired."}
    with pytest.raises(ValueError, match="Foreign object ID"):
        SNAPSHOT["check_public"]({"objects.json": [obj]}, [obj["id"]])


def test_rejects_foreign_control_object_ids():
    with pytest.raises(ValueError, match="Non-example object ID"):
        CAPTURE["check_object_ids"]({"items": [{"id": "private.system.actual"}]})
    with pytest.raises(ValueError, match="Foreign object ID"):
        CAPTURE["check_object_ids"]({"field": "private.system.actual"})
    CAPTURE["check_object_ids"]({"field": "integrations.service"})


@pytest.fixture
def anyio_backend():
    return "asyncio"


@pytest.mark.anyio
async def test_control_capture_rechecks_architecture_before_returning_rows(monkeypatch):
    from seaf_mcp import server

    rows = iter(json.loads((FIXTURES / "nobiz" / "baseline.json").read_text(encoding="utf-8")))
    versions = iter([
        {"coreVersion": CAPTURE["CORE_VERSION"], "archHash": CAPTURE["CONTROL_HASH"]},
        {"coreVersion": CAPTURE["CORE_VERSION"], "archHash": "changed"},
    ])

    class Control:
        def __init__(self, *_):
            self.rest_client = self

        async def call(self, method, path):
            assert (method, path) == ("GET", CAPTURE["VERSIONS_PATH"])
            return SimpleNamespace(is_success=lambda: True, body=next(versions))

        async def _execute_tool(self, tool, arguments):
            row = next(rows)
            assert (tool, arguments) == (row["tool"], row["arguments"])
            return json.dumps(row["response"])

        async def cleanup(self):
            pass

    monkeypatch.setattr(sys, "path", sys.path[:])
    monkeypatch.setattr(server, "SeafMCPServer", Control)
    with pytest.raises(ValueError, match="pinned M01 control stand"):
        await CAPTURE["capture"]("http://127.0.0.1:18091", FIXTURES.parents[1])
    assert next(rows, None) is None
    assert next(versions, None) is None

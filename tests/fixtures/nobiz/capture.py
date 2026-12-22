#!/usr/bin/env python3
"""Capture the control portal's MCP responses using the original source tree."""

import argparse
import asyncio
import json
from pathlib import Path
import re
import subprocess
import sys

BASE_COMMIT = "e6e1498"
HERE = Path(__file__).resolve().parent
SYSTEMS = "seaf.company.systems"
PRODUCTS = "seaf.company.ba.products"
PEOPLE = "seaf.company.people"
SHARED = "example.shared.catalog"
VERSIONS_PATH = "/seaf-core/api/core/storage/versions"
CORE_VERSION = "2026.36.0"
CONTROL_HASH = "3d2f16fdfa349a375962d977d3cd0df8de1c44f9"
ID_TOKEN = re.compile(r"(?<![\w-])[A-Za-z0-9_-]+(?:\.[A-Za-z0-9_-]+)+")
# Exact dotted relation paths returned by the pinned control cases. Unlike
# object IDs, these have no example.* prefix. Fail closed on other tokens.
RELATION_PATHS = frozenset({
    "business_usages.business_object", "changed_app_objects.object", "changed_ba_objects.object",
    "control_flows.realized_in", "domain_knowledge.realized_in", "feedbacks.realized_in",
    "guardrails.realized_in", "input_interfaces.realized_in", "integrations.data_flow.data_object",
    "integrations.provider", "integrations.service", "integrations.supporting_services.service",
    "memory.realized_in", "realization.system", "realizes_functions.function",
    "realizes_functions.service", "stakeholders.name", "tools.realized_in", "uses_technologies.technology",
})
CASES = [
    ("list_sections", {}),
    ("describe_section", {"section": SYSTEMS}),
    ("inspect_sections", {"sections": [SYSTEMS, PRODUCTS], "sample_limit": 2}),
    ("get_entity", {"id": "example.system.store"}),
    ("get_entity", {"id": SHARED}),
    ("find_entities", {"text": "каталог", "limit": 5}),
    ("get_relations", {"id": "example.system.store"}),
    ("get_relations", {"id": SHARED}),
    ("list_entities", {"section": SYSTEMS, "fields": ["title", "criticality_level"],
                       "where": [{"field": "stakeholders", "op": "missing"}], "limit": 1}),
    ("find_relation_paths", {"start_section": PEOPLE, "end_section": SYSTEMS}),
]


def verify_source(source):
    def git(*args):
        return subprocess.check_output(["git", "-C", str(source), *args], text=True).strip()

    if (git("rev-parse", "--show-toplevel") != str(source)
            or git("rev-parse", "HEAD") != git("rev-parse", BASE_COMMIT)
            or git("status", "--porcelain", "--untracked-files=all", "--", "src", "endpoints.json")):
        raise ValueError(f"--source must be a clean worktree of {BASE_COMMIT}")


def check_object_ids(value, *, field=None):
    if isinstance(value, dict):
        for key, item in value.items():
            check_object_ids(key)
            check_object_ids(item, field=key)
    elif isinstance(value, list):
        for item in value:
            check_object_ids(item, field=field)
    elif isinstance(value, str):
        if field in {"id", "sample_ids"} and not value.startswith("example."):
            raise ValueError("Non-example object ID in control response")
        if field == "field" and value in RELATION_PATHS:
            return
        if any(
            not token.startswith(("example.", "seaf.", "dochub."))
            and not token.replace(".", "").isdecimal()
            and not (field == "description" and token == "stakeholders.name")
            for token in ID_TOKEN.findall(value)
        ):
            raise ValueError("Foreign object ID in control response")


async def read_versions(server):
    response = await server.rest_client.call("GET", VERSIONS_PATH)
    if (not response.is_success() or not isinstance(response.body, dict)
            or response.body.get("coreVersion") != CORE_VERSION
            or response.body.get("archHash") != CONTROL_HASH):
        raise ValueError("Not the pinned M01 control stand (see README.md)")
    return response.body


async def capture(url, source):
    sys.path.insert(0, str(source / "src"))
    from seaf_mcp.config import Config
    from seaf_mcp.endpoint_catalog import load_catalog
    from seaf_mcp.server import SeafMCPServer

    server = SeafMCPServer(
        Config(api_base_url=url, request_timeout=300, max_response_chars=50000,
               jsonata_log_file="", _env_file=None),
        load_catalog(source / "endpoints.json"),
    )
    try:
        # Do not capture from another no-business installation with real data.
        versions = await read_versions(server)
        rows = []
        for tool, arguments in CASES:
            response = json.loads(await server._execute_tool(tool, arguments))
            if isinstance(response, dict) and "error" in response:
                raise ValueError(f"Control request {tool} failed")
            if tool == "list_sections" and any(
                    r["section"].startswith("seaf.company.business.") for r in response):
                raise ValueError("The business module is present in the control stand")
            if tool == "get_entity" and arguments["id"] == SHARED:
                if not isinstance(response, list) or {r["section"] for r in response} != {SYSTEMS, PRODUCTS}:
                    raise ValueError("The shared example ID must be present in two sections")
            check_object_ids(response)
            rows.append({"tool": tool, "arguments": arguments, "response": response})
        if await read_versions(server) != versions:
            raise ValueError("Control portal changed during capture; refusing to write")
        return rows
    finally:
        await server.cleanup()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("url")
    parser.add_argument("--source", type=Path, required=True, help=f"worktree at {BASE_COMMIT}")
    args = parser.parse_args()
    source = args.source.resolve()
    try:
        verify_source(source)
        rows = asyncio.run(capture(args.url, source))
        text = json.dumps(rows, ensure_ascii=False, indent=2, sort_keys=True, allow_nan=False)
    except (ValueError, subprocess.CalledProcessError) as exc:
        parser.exit(1, f"Capture refused: {exc}\n")
    (HERE / "baseline.json").write_text(text + "\n", encoding="utf-8")
    print(f"Captured {len(rows)} tool calls with {BASE_COMMIT}")


if __name__ == "__main__":
    main()

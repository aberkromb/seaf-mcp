"""Integration against the public business demo; see fixtures/business/README.md."""

import json
import os
from importlib import resources
from pathlib import Path
import sys

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from seaf_mcp.config import Config
from seaf_mcp.endpoint_catalog import load_catalog
from seaf_mcp.response_formatter import EMPTY_ARRAY
from seaf_mcp.seaf_tools import BUSINESS_PREFIX, SeafTools, lit, load_cookbook
from seaf_mcp.server import SeafMCPServer

URL = os.environ.get("SEAF_BIZ_IT_URL")
pytestmark = [pytest.mark.anyio, pytest.mark.skipif(not URL, reason="SEAF_BIZ_IT_URL not set")]


BUSINESS_EXAMPLES = [entry for entry in load_cookbook() if entry["group"] == "business"]
WINDOWS_EXAMPLE = "business.windows_without_review"
# One public demo sample per nonempty result, including the template entries.
COOKBOOK_SAMPLES = {
    "business.changes_with_chosen_option": {"id": "demo.change.smb_monthly", "lifecycle": "Наблюдение",
                                            "chosen": {"option_ref": "demo.option.smb_monthly.v1", "version": 1}},
    "business.options_for_change": {"id": "demo.option.smb_monthly.v1", "kind": "С ИТ", "status": "Выбран"},
    "business.latest_metric_versions": {"id": "demo.metric.revenue", "version": 2},
    "business.target_metric_version": {"id": "demo.target.smb_regions",
                                        "measured_by": {"metric_ref": "demo.metric.revenue", "version": 2},
                                        "definition": "Платежи организаций сегмента smb за продвижение, без НДС"},
    "business.unknown_facts": {"id": "demo.mlink.entry_barrier_conversion", "investigator": "demo.role.smb_researcher"},
    "business.delta_by_change_type": {"id": "d04", "change_type": "Дорабатывается"},
    "business.links_by_object": {"__id__": "demo.app_system.billing", "linked_id": "demo.pc.subscribe_in_cabinet",
                                 "link_dir": "reverse"},
    "business.owners_of_patched_sections": {"id": "demo.goal.smb_regions", "owner": "demo.role.smb_director",
                                            "owner_title": "Директор по малому бизнесу"},
}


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
    # The public JSONata tool still does not expose params; internal calls can use them.
    response = await server.rest_client.call(
        "POST", "/seaf-core/api/core/storage/jsonata",
        body={"query": "($params.x)", "params": {"x": "ok"}},
    )
    assert response.is_success()
    assert response.body == "ok"


async def _cookbook_response(server, query):
    text = await server._execute_tool("seaf_jsonata_query", {"query": query})
    headers, separator, body = text.partition("\nResponse:\n")
    assert separator and headers.endswith("\nStatus:\n200\n"), text
    return body


@pytest.mark.parametrize("entry", BUSINESS_EXAMPLES, ids=lambda entry: entry["id"])
async def test_business_cookbook_on_demo(server, entry):
    # Demo literals in template entries are valid on this pinned stand too.
    body = await _cookbook_response(server, entry["expression"])
    if entry["id"] == WINDOWS_EXAMPLE:
        assert body == EMPTY_ARRAY
    else:
        rows = json.loads(body)
        assert isinstance(rows, list) and rows and all(isinstance(row, dict) for row in rows), body
        if entry["id"] in COOKBOOK_SAMPLES:
            assert any(_matches_sample(row, COOKBOOK_SAMPLES[entry["id"]]) for row in rows), rows


def _business_expression(example_id):
    return next(entry["expression"] for entry in BUSINESS_EXAMPLES if entry["id"] == example_id)


@pytest.fixture
def windows_query():
    return _business_expression(WINDOWS_EXAMPLE)


async def test_windows_query_uses_demo_date_and_finds_due_windows(server, windows_query):
    # Probe the actual date binding and due filter, not independently rewritten queries.
    date_binding = windows_query.split(";", 1)[0]
    assert await _cookbook_response(server, date_binding + "; $today)") == "2027.07.01"

    no_review_filter = "[$not(id in $closed)]"
    assert windows_query.count(no_review_filter) == 1
    rows = json.loads(await _cookbook_response(server, windows_query.replace(no_review_filter, "")))
    assert sorted(row["window"] for row in rows) == ["W3", "W6"]


async def test_windows_query_matches_reviews_by_plan_version_and_window(server, windows_query):
    # W3 in a different version or plan is still open, as is W6 in the same version.
    w3 = {"id": "W3", "review_due": "2027Q1"}
    w6 = {"id": "W6", "review_due": "2027Q2"}
    due_today = {"id": "W7", "review_due": "2027.07.01"}
    model = {
        BUSINESS_PREFIX + "measurement_plans": {
            "example.plan.first": {"versions": [{"version": 1, "windows": [w3, w6, due_today]},
                                               {"version": 2, "windows": [w3]}]},
            "example.plan.second": {"versions": [{"version": 1, "windows": [w3]}]},
        },
        BUSINESS_PREFIX + "reviews": {
            "example.review.first": {"by_plan": {"plan_ref": "example.plan.first", "version": 1}, "window": "W3"},
        },
    }
    rows = json.loads(await _cookbook_response(server, f"({lit(model)}.{windows_query})"))
    assert sorted((row["plan_ref"], row["version"], row["window"]) for row in rows) == [
        ("example.plan.first", 1, "W6"), ("example.plan.first", 1, "W7"),
        ("example.plan.first", 2, "W3"), ("example.plan.second", 1, "W3"),
    ]


async def test_unknown_facts_query_keeps_a_single_fact_with_missing_investigator(server):
    query = _business_expression("business.unknown_facts")
    section = BUSINESS_PREFIX + "metrics"
    object_id = "example.metric.first"
    model = {section: {object_id: {"title": "Показатель", "fact_status": "Неизвестно"}}}
    body = await _cookbook_response(server, f"({lit(model)}.{query})")
    assert json.loads(body) == [{"section": section, "id": object_id, "title": "Показатель", "investigator": None}]


async def test_unknown_costs_query_keeps_rows_and_version(server):
    query = _business_expression("business.unknown_facts")
    section, object_id = BUSINESS_PREFIX + "options", "example.option.first"
    missing = {"kind": "Владение", "fact_status": "Неизвестно"}
    known = {"kind": "Владение", "fact_status": "Подтверждено"}
    pending = {"kind": "Реализация", "fact_status": "Неизвестно", "investigator": "example.role.first"}
    model = {section: {object_id: {"title": "Вариант", "versions": [
        {"version": 1, "costs": [known, missing]}, {"version": 2, "costs": [missing, pending]},
    ]}}}
    rows = json.loads(await _cookbook_response(server, f"({lit(model)}.{query})"))
    assert [(row["version"], row["cost_index"], row["investigator"]) for row in rows] == [
        (1, 1, None), (2, 0, None), (2, 1, "example.role.first"),
    ]


async def test_metric_examples_use_version_numbers_not_positions(server):
    metric_id = "example.metric.first"
    model = {
        BUSINESS_PREFIX + "metrics": {metric_id: {"versions": [
            {"version": 3, "definition": "Последняя"}, {"version": 1, "definition": "Исходная"},
        ]}},
        BUSINESS_PREFIX + "targets": {"example.target.first": {"measured_by": {"metric_ref": metric_id, "version": 1}}},
    }
    for example_id, definition in (("business.latest_metric_versions", "Последняя"),
                                   ("business.target_metric_version", "Исходная")):
        query = _business_expression(example_id)
        row, = json.loads(await _cookbook_response(server, f"({lit(model)}.{query})"))
        assert row["definition"] == definition


async def test_chosen_option_uses_latest_decision_by_date_then_order(server):
    query = _business_expression("business.changes_with_chosen_option")
    option_id = "example.option.first"
    decisions = [{"date": date, "chosen": {"option_ref": option_id, "version": number}}
                 for number, date in enumerate(("2027Q1", "2027.01.01", "2026.12.31"), start=1)]
    model = {BUSINESS_PREFIX + "changes": {"example.change.first": {"decisions": decisions}}}
    row, = json.loads(await _cookbook_response(server, f"({lit(model)}.{query})"))
    assert row["chosen"] == {"option_ref": option_id, "version": 2}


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


def _matches_sample(value, sample):
    if isinstance(sample, dict):
        return isinstance(value, dict) and all(
            key in value and _matches_sample(value[key], part) for key, part in sample.items())
    if isinstance(sample, bool) or isinstance(value, bool):
        return value is sample  # JSON booleans are not numbers.
    return value == sample


def _contains_sample(node, sample):
    if isinstance(node, list):
        return any(_contains_sample(child, sample) for child in node)
    if isinstance(node, dict):
        return _matches_sample(node, sample) or any(_contains_sample(child, sample) for child in node.values())
    return False


async def test_all_business_questions_on_demo():
    server = SeafMCPServer(Config(api_base_url=URL, request_timeout=300, max_response_chars=0, _env_file=None),
                           load_catalog(ROOT / "endpoints.json"))
    try:
        args = {"question": "all", "change": "demo.change.smb_monthly",
                "system": "demo.app_system.billing", "date": "2027.06.30"}
        rows = json.loads(await server._execute_tool("answer_business_question", args))
    finally:
        await server.cleanup()

    assets = resources.files("seaf_mcp").joinpath("data", "business_questions")
    expected = json.loads(assets.joinpath("expected.json").read_text(encoding="utf-8"))
    assert [row["question"] for row in rows] == list(range(1, 15))
    assert set(expected) == {f"q{row['question']:02}" for row in rows}
    for row in rows:
        q = f"q{row['question']:02}"
        assert set(row) == {"question", "title", "answer", "unknown"}, (q, row)
        assert row["title"] and (row["answer"] or row["unknown"]), q
        for part in ("answer", "unknown"):
            serialized = json.dumps(row[part], ensure_ascii=False, separators=(",", ":"))
            for fragment in expected[q].get(f"{part}_contains", []):
                assert fragment in serialized, (q, part, fragment)
            for sample in expected[q].get(f"{part}_objects", []):
                assert _contains_sample(row[part], sample), (q, part, sample)


async def test_known_system_without_trace_is_a_valid_answer(server):
    args = {"question": 14, "system": "demo.app_system.billing", "date": "1900"}
    result = json.loads(await server._execute_tool("answer_business_question", args))
    answer, = result["answer"]
    assert answer["system"]["id"] == args["system"] and answer["paths"] == [] and answer["note"]

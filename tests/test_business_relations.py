"""M03 against the public M01 fixtures and synthetic edge cases (no network)."""

import json
from pathlib import Path
import sys

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from seaf_mcp.config import Config
from seaf_mcp.seaf_tools import BUSINESS_PREFIX, SeafTools, extract_relations

pytestmark = pytest.mark.anyio
FIXTURES = Path(__file__).parent / "fixtures" / "business"
OPTION = "demo.option.smb_monthly.v1"
METRIC = "demo.metric.revenue"
TARGET = "demo.target.smb_regions"
EVIDENCE = "demo.evidence.smb_monthly.e1"
OPTION_SECTION = BUSINESS_PREFIX + "options"
METRIC_SECTION = BUSINESS_PREFIX + "metrics"
TARGET_SECTION = BUSINESS_PREFIX + "targets"
DELTA = "versions.delta.object_ref"
MEASURED_BY = "measured_by.metric_ref"
EVIDENCE_DELTA = "subject.delta.option_ref"


@pytest.fixture
def anyio_backend():
    return "asyncio"


def load(name):
    return json.loads((FIXTURES / f"{name}.json").read_text(encoding="utf-8"))


@pytest.fixture
def demo():
    objects = load("objects")
    targets = load("targets_index")
    incoming = load("incoming")
    # M01 captured candidates for the metric and target, not the option. Reuse
    # candidate rows that also contain the option; live tests cover the full set.
    incoming[OPTION] = {
        section: list({row["id"]: row for row in rows if OPTION in json.dumps(row["v"])}.values())
        for snapshot in (incoming[METRIC], incoming[TARGET])
        for section, rows in snapshot.items() if any(OPTION in json.dumps(row["v"]) for row in rows)
    }
    return Portal(load("manifest_schema"), objects, targets, incoming)


class Portal:
    def __init__(self, schema, objects, targets, incoming):
        self.schema = schema
        self.objects = {entity_id: [row for row in objects if row["id"] == entity_id]
                        for entity_id in {row["id"] for row in objects}}
        self.targets = targets
        self.incoming = incoming
        self.lookup_ids = []

    async def __call__(self, query):
        if query == "$manifestschema()":
            return self.schema
        if query.startswith("$ids:="):
            ids = json.loads(query.split("; ", 1)[0].removeprefix("$ids:="))
            self.lookup_ids.append(ids)
            return [row for row in self.targets if row["id"] in ids]
        if query.startswith("$id:="):
            entity_id = json.JSONDecoder().raw_decode(query.removeprefix("$id:="))[0]
            if "$merge" in query:
                return self.incoming[entity_id]
            return self.objects.get(entity_id)
        if '"count":$count($ks)' in query:
            return {"count": 1, "samples": [], "attrs": []}
        if '"root_keys"' in query:
            return {"root_keys": list(self.schema["properties"]), "sections": []}
        raise AssertionError(query)


def test_map_matches_registry(demo):
    relmap = extract_relations(demo.schema)
    registry = load("links")
    triples = {(section, rel["field"], rel["target"]) for section, rels in relmap.items() for rel in rels}
    business = {row for row in triples if row[0].startswith(BUSINESS_PREFIX)}
    assert len({section for section, _, _ in business}) == 23
    assert business == {(row["entity"], row["path"], target) for row in registry
                        if row["source"] == "links" for target in row["to"]}
    patches = {(row["entity"], row["path"], target) for row in registry
               if row["source"] == "patches" for target in row["to"]}
    assert len({section for section, _, _ in patches}) == 5
    assert patches <= triples
    for rels in relmap.values():
        for rel in rels:
            parts = rel["field"].split(".")
            assert parts[0] != "applicability" and "scope" not in parts
            assert rel.get("versioned", False) == (parts[-1] in {"metric_ref", "option_ref", "plan_ref", "calc_ref"})
            assert isinstance(rel["map_segments"], list)


def test_scope_exclusion_is_by_ref_and_version_is_schema_driven():
    link = {"$ref": "#/$rels/seaf.company.business.metrics.metric"}
    scope_ref = "#/$defs/seaf.company.def.business.scope"
    schema = {"$defs": {scope_ref.removeprefix("#/$defs/"): {"properties": {"ref": link}}},
              "properties": {"test": {"properties": {
                  "some_other_name": {"$ref": scope_ref}, "scope": {"properties": {"ref": link}},
                  "metric_ref": {**link, "properties": {"version": {}}},
                  "pair": {"allOf": [{"properties": {"metric_ref": link}}, {"properties": {"version": {}}}]},
              }}}}
    assert extract_relations(schema)["test"] == [
        {"field": "metric_ref", "target": METRIC_SECTION, "map_segments": []},
        {"field": "pair.metric_ref", "target": METRIC_SECTION, "map_segments": [], "versioned": True},
        {"field": "scope.ref", "target": METRIC_SECTION, "map_segments": []},
    ]


async def test_describe_section_exposes_versions_but_not_map_metadata(demo):
    tools = SeafTools(demo)
    source = await tools.describe_section({"section": TARGET_SECTION})
    target = await tools.describe_section({"section": METRIC_SECTION})
    assert {"field": MEASURED_BY, "target": METRIC_SECTION, "versioned": True} in source["outgoing_relation_fields"]
    assert {"field": MEASURED_BY, "from_section": TARGET_SECTION, "versioned": True} in target["incoming_relation_fields"]
    for row in (source, target):
        for field in row["outgoing_relation_fields"] + row["incoming_relation_fields"]:
            assert "map_segments" not in field
            if "versioned" in field:
                assert field["versioned"] is True


async def test_target_version_for_outgoing_and_incoming(demo):
    tools = SeafTools(demo)
    out = await tools.get_relations({"id": TARGET, "field": MEASURED_BY, "direction": "out"})
    title = demo.objects[METRIC][0]["entity"]["title"]
    assert out["outgoing"] == [{"field": MEASURED_BY, "target_section": METRIC_SECTION, "count": 1,
                                "items": [{"id": METRIC, "title": title, "refs": [{"version": 2}]}]}]
    inc = await tools.get_relations({"id": METRIC, "direction": "in"})
    related = next(group for group in inc["incoming"] if group["field"] == MEASURED_BY)
    assert related["section"] == TARGET_SECTION and related["count"] == 1
    assert related["items"][0]["id"] == TARGET
    assert related["items"][0]["refs"] == [{"version": 2}]
    windows = next(group for group in inc["incoming"] if group["field"] == "versions.windows.forecasts.on_metric.metric_ref")
    assert windows["items"][0]["refs"] == [
        {"row": "W6", "source_version": 1, "version": 2}, {"row": "W12", "source_version": 1, "version": 2},
    ]


async def test_option_resolves_actual_target_sections_and_fits_budget(demo):
    data = await SeafTools(demo).get_relations({"id": OPTION})
    assert data["incoming"]  # Substring prefilter fixtures were exercised too.
    expected_lookup = {row["id"]: (row["section"], row["title"]) for row in demo.targets}
    delta = demo.objects[OPTION][0]["entity"]["versions"][0]["delta"]
    expected = {row["object_ref"]: (row["id"], *expected_lookup[row["object_ref"]]) for row in delta}
    items = [(item, g["target_section"]) for g in data["outgoing"] if g["field"] == DELTA for item in g["items"]]
    assert len(items) == len(expected) == 11
    assert {item["id"] for item, _ in items} == expected.keys()
    for item, section in items:
        row, expected_section, title = expected[item["id"]]
        assert section == expected_section and item["title"] == title
        assert item["refs"] == [{"row": row, "source_version": 1}]
        assert "ambiguous" not in item
    paths = next(g for g in data["outgoing"] if g["field"] == "versions.mechanism.paths.metric_link_refs")
    item = next(i for i in paths["items"] if i["id"] == "demo.mlink.entry_barrier_conversion")
    assert item["refs"] == [{"row": "p1", "source_version": 1}]
    assert len(demo.lookup_ids) == 1 and expected.keys() <= set(demo.lookup_ids[0])
    assert len(json.dumps(data, ensure_ascii=False, indent=2)) <= Config.model_fields["max_response_chars"].default


async def test_different_rows_and_source_versions_share_one_item(demo):
    entity = demo.objects[OPTION][0]["entity"]
    row = {"id": "d01", "object_ref": "demo.offer.promo_monthly"}
    entity["versions"] = [
        {"id": "not-a-row", "version": 1, "delta": [row, {**row, "id": "d02"}]},
        {"version": 2, "delta": [row, row, {"object_ref": row["object_ref"]}]},
    ]
    result = await SeafTools(demo).get_relations({"id": OPTION, "direction": "out", "field": DELTA, "limit": 1})
    group, = result["outgoing"]
    item, = group["items"]
    assert group["count"] == 1 and "note" not in result
    assert item["id"] == row["object_ref"]
    assert item["refs"] == [
        {"row": "d01", "source_version": 1}, {"row": "d02", "source_version": 1},
        {"row": "d01", "source_version": 2}, {"source_version": 2},
    ]


async def test_evidence_delta_uses_target_row_both_ways(demo):
    # The evidence picked for objects.json is about an assumption, not a delta.
    evidence = demo.objects[EVIDENCE][0]
    evidence["entity"]["subject"] = {"delta": {"option_ref": OPTION, "version": 1, "delta_id": "d01"}}
    demo.incoming[OPTION][evidence["section"]] = [{"id": EVIDENCE, "v": evidence["entity"]}]
    demo.targets.append({"id": OPTION, "section": OPTION_SECTION, "title": "Option"})
    tools = SeafTools(demo)
    for entity_id, direction, result_key, linked_id in (
        (EVIDENCE, "out", "outgoing", OPTION), (OPTION, "in", "incoming", EVIDENCE),
    ):
        result = await tools.get_relations({"id": entity_id, "direction": direction, "field": EVIDENCE_DELTA})
        group, = result[result_key]
        item, = group["items"]
        assert item["id"] == linked_id and item["refs"] == [{"version": 1, "target_row": "d01"}]


@pytest.mark.parametrize("field", ["owner", "confirmed_by"])
async def test_missing_top_level_link_does_not_match_nested_key(demo, field):
    option = demo.objects[OPTION][0]["entity"]
    option.pop(field, None)
    option["next_check"] = {"owner": "demo.role.x"}
    delta = option["versions"][0]["delta"][0]
    delta["confirmation"] = {"confirmed_by": "demo.role.x"}
    result = await SeafTools(demo).get_relations({"id": OPTION, "direction": "out", "field": field})
    assert result["outgoing"] == [] and demo.lookup_ids == []


async def test_nearest_identified_array_row_wins(demo):
    plan_id = "demo.plan.smb_monthly.p1"
    plan = demo.objects[plan_id][0]["entity"]
    plan["versions"] = [{"version": 4, "windows": [{"id": "W3", "forecasts": [
        {"id": "estimate", "on_metric": {"metric_ref": METRIC, "version": 2}},
        {"on_metric": {"metric_ref": METRIC, "version": 3}},
    ]}]}]
    field = "versions.windows.forecasts.on_metric.metric_ref"
    data = await SeafTools(demo).get_relations({"id": plan_id, "direction": "out", "field": field})
    assert data["outgoing"][0]["items"][0]["refs"] == [
        {"row": "estimate", "source_version": 4, "version": 2},
        {"row": "W3", "source_version": 4, "version": 3},
    ]


async def test_targets_are_bound_to_the_matched_route():
    source, services, people, systems = ("seaf.company." + name for name in
                                        ("sys_components", "services", "people", "systems"))
    service = {"$ref": f"#/$rels/{services}.service"}
    person = {"$ref": f"#/$rels/{people}.person"}
    system = {"$ref": f"#/$rels/{systems}.system"}
    mapping = {"properties": {"ref": service}, "patternProperties": {
        "^i": {"properties": {"ref": person}}, "1$": {"properties": {"ref": system}},
    }}
    schema = {"properties": {source: {"properties": {"m": mapping}}}}
    first = {"m": {"ref": "shared"}}
    second = {"m": {"i1": {"ref": "shared"}}}  # one occurrence matches both patterns
    objects = [
        {"id": "a", "section": source, "entity": first},
        {"id": "b", "section": source, "entity": second},
        *({"id": "shared", "section": section, "entity": {}} for section in (people, systems, services)),
    ]
    targets = [{"id": "shared", "section": section, "title": section} for section in (people, systems, services)]
    candidates = {"shared": {source: [{"id": "a", "v": first}, {"id": "b", "v": second}]}}
    tools = SeafTools(Portal(schema, objects, targets, candidates))
    out = await tools.get_relations({"id": "a", "direction": "out"})
    group, = out["outgoing"]
    assert group["target_section"] == services
    assert group["items"] == [{"id": "shared", "title": services}]
    out = await tools.get_relations({"id": "b", "direction": "out"})
    assert {g["target_section"] for g in out["outgoing"]} == {people, systems}
    assert all(g["items"][0]["ambiguous"] is True for g in out["outgoing"])
    inc = await tools.get_relations({"id": "shared", "direction": "in"})
    assert {g["target_section"]: [i["id"] for i in g["items"]] for g in inc["incoming"]} == {
        services: ["a"], people: ["b"], systems: ["b"],
    }

"""Unit tests for high-level SEAF tools (no network)."""

import asyncio
import json
import os
import sys
from pathlib import Path

import pytest
import yaml

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from seaf_mcp.errors import PortalError
from seaf_mcp.seaf_tools import (
    BUSINESS_PREFIX, BUSINESS_SECTION_PARTS, SECTION_DESCRIPTIONS, VERSIONED_SECTIONS,
    VERSION_REF_TARGETS, SeafTools,
    extract_relations, lit, load_guide, outgoing_links, values_at,
)

pytestmark = pytest.mark.anyio


@pytest.fixture
def anyio_backend():
    return "asyncio"


SCHEMA = {
    "$defs": {
        "stake": {"type": "object", "properties": {"stakeholders": {"type": "array", "items": {
            "type": "object", "properties": {"name": {"$ref": "#/$rels/seaf.company.people.person"}}}}}},
    },
    "properties": {
        "seaf.company.sys_components": {"patternProperties": {"^.*$": {"allOf": [
            {"$ref": "#/$defs/stake"},
            {"properties": {"realizes_system": {"$ref": "#/$rels/seaf.company.systems.system"}},
             "$defs": {"junk": {"$ref": "#/$rels/x.y"}}},
        ]}}},
        "seaf.company.systems": {"patternProperties": {"^.*$": {"properties": {
            "integrations": {"patternProperties": {"^.*$": {"properties": {
                "service": {"$ref": "#/$rels/seaf.company.services.service"}}}}},
        }}}},
        "seaf.company.empty": {"type": "object"},
    },
}


def test_extract_relations():
    rel = extract_relations(SCHEMA)
    assert rel["seaf.company.sys_components"] == [
        {"field": "realizes_system", "target": "seaf.company.systems", "map_segments": []},
        {"field": "stakeholders.name", "target": "seaf.company.people", "map_segments": []},
    ]
    integration, = rel["seaf.company.systems"]
    assert (integration["field"], integration["target"]) == ("integrations.service", "seaf.company.services")
    assert [segment.index for segment in integration["map_segments"]] == [1]
    assert "seaf.company.empty" not in rel


def test_values_at_lists_and_maps():
    sys_obj = {"integrations": {"i001": {"service": "s1"}, "i002": {"service": "s2"}}}
    assert values_at(sys_obj, ["integrations", "service"]) == ["s1", "s2"]
    assert values_at({"stakeholders": [{"name": "p1"}, {"name": "p2"}]}, ["stakeholders", "name"]) == ["p1", "p2"]
    assert values_at({"c": ["a", "b"]}, ["c"]) == ["a", "b"]
    assert values_at({}, ["x"]) == []


@pytest.mark.parametrize("map_keyword", ["patternProperties", "additionalProperties"])
def test_maps_through_refs_and_items(map_keyword):
    entry = {"properties": {"service": {"$ref": "#/$rels/seaf.company.services.service"}}}
    mapping = {map_keyword: {".*": entry} if map_keyword == "patternProperties" else entry}
    schema = {"$defs": {"map": mapping}, "properties": {"test": {"additionalProperties": {
        "properties": {"entries": {"items": {"$ref": "#/$defs/map"}}},
    }}}}
    rels = extract_relations(schema)["test"]
    rel, = rels
    assert (rel["field"], rel["target"]) == ("entries.service", "seaf.company.services")
    assert [segment.index for segment in rel["map_segments"]] == [1]
    # A map entry can have the same name as the next field in the dotted path.
    entity = {"entries": [{"service": {"service": "srv"}}, {"other": {"extra": {"service": "wrong"}}}]}
    assert [link["id"] for link in outgoing_links(entity, rels)] == ["srv"]


def test_unknown_map_metadata_keeps_legacy_fallback():
    entity = {"nested": {"owner": "person"}}
    rel = {"field": "owner", "target": "seaf.company.people"}
    assert values_at(entity, ["owner"], []) == []
    assert [link["id"] for link in outgoing_links(entity, [rel])] == ["person"]
    assert outgoing_links(entity, [{**rel, "map_segments": []}]) == []


def test_outgoing_links():
    rels = extract_relations(SCHEMA)["seaf.company.sys_components"]
    links = outgoing_links({"realizes_system": "sys1", "stakeholders": [{"name": "p"}]}, rels)
    assert {(l["field"], l["id"]) for l in links} == {("realizes_system", "sys1"), ("stakeholders.name", "p")}


def test_lit_escapes_injection():
    evil = 'x"); $boom('
    assert lit(evil) == '"x\\"); $boom("'
    assert json.loads(lit(evil)) == evil


def test_guide_packaged():
    assert "seaf.company.systems" in load_guide()


def test_guide_within_size_limit():
    # справочник отдаётся через truncate: не больше половины MAX_RESPONSE_CHARS (25 000)
    assert len(load_guide()) <= 25000


class FakePortal:
    """Answers queries by pattern; records them."""

    def __init__(self):
        self.queries = []

    async def __call__(self, q):
        self.queries.append(q)
        if q == "$manifestschema()":
            return SCHEMA
        if q.startswith("$id:=") and "$merge" in q:
            return {"seaf.company.sys_components": {"id": "c1", "v": {"title": "C1", "realizes_system": "sys1"}},
                    "seaf.company.systems": [{"id": "sys2", "v": {"title": "other", "x": "sys10"}}]}
        if q.startswith("$ids:="):
            return [{"id": "srv", "section": "seaf.company.services", "title": "Service"}]
        if q.startswith("$id:="):
            return {"section": "seaf.company.systems", "entity": {"title": "S1", "integrations": {"i1": {"service": "srv"}}}}
        raise AssertionError(q)


async def test_get_relations():
    portal = FakePortal()
    out = await SeafTools(portal).get_relations({"id": "sys1"})
    assert out["outgoing"] == [{"field": "integrations.service", "target_section": "seaf.company.services",
                                 "items": [{"id": "srv", "title": "Service"}], "count": 1}]
    # sys2 only contains the id as a substring of another value -> excluded
    assert out["incoming"] == [{"field": "realizes_system", "section": "seaf.company.sys_components",
                                "items": [{"id": "c1", "title": "C1"}], "count": 1}]


async def test_relations_cached():
    portal = FakePortal()
    tools = SeafTools(portal)
    await tools.relations()
    await tools.relations()
    assert portal.queries.count("$manifestschema()") == 1


async def test_get_relations_filters_and_limit():
    out = await SeafTools(FakePortal()).get_relations({"id": "sys1", "direction": "in", "limit": 1})
    assert out["outgoing"] == [] and out["incoming"][0]["count"] == 1
    out = await SeafTools(FakePortal()).get_relations({"id": "sys1", "field": "nope"})
    assert out["outgoing"] == [] and out["incoming"] == []


@pytest.mark.parametrize("requested", [None, "1", "latest", 1.5, True, [], {}])
async def test_get_entity_rejects_invalid_version_before_reading(requested):
    portal = FakePortal()
    result = await SeafTools(portal).get_entity({"id": "example.metric", "version": requested})
    assert "error" in result and portal.queries == []


async def test_get_entity_survives_unavailable_schema(caplog):
    entity = {"title": "Example", "metadata": {"metric_ref": "example.metric"}, "version": 2}
    row = {"section": "seaf.company.systems", "entity": entity}
    schema_queries = 0

    async def portal(q):
        nonlocal schema_queries
        if q == "$manifestschema()":
            schema_queries += 1
            if schema_queries == 1:
                raise PortalError(status=503, message="schema unavailable")
            return SCHEMA
        assert q.startswith('$id:="example.system";')
        return row

    args = {"id": "example.system"}
    tools = SeafTools(portal)
    assert await tools.get_entity(args) == {**args, **row}
    all_versions = await tools.get_entity({**args, "version": "all"})
    assert all_versions.pop("note") and all_versions == {**args, **row}
    assert schema_queries == 0

    # Pair-shaped custom data is not necessarily a link. Do not lose the
    # original entity on a failed optional schema lookup or cache the failure.
    entity["metadata"]["version"] = 2
    assert await tools.get_entity(args) == {**args, **row}
    assert schema_queries == 1 and "schema unavailable" in caplog.text
    assert await tools.get_entity(args) == {**args, **row}
    assert schema_queries == 2


def test_get_entity_version_argument_schema():
    definition = next(d for d in SeafTools(FakePortal()).definitions() if d["name"] == "get_entity")
    schema = definition["inputSchema"]
    assert schema["required"] == ["id"]
    assert schema["properties"]["version"]["anyOf"] == [
        {"type": "integer"}, {"type": "string", "enum": ["all"]},
    ]


@pytest.mark.parametrize("versions", [[], None, [{"version": "1"}, {"version": True}, None]])
async def test_get_entity_without_available_versions(versions):
    section = BUSINESS_PREFIX + "effect_calcs"
    entity = {"title": "Example"}
    if versions is not None:
        entity["versions"] = versions

    async def portal(q):
        if q == "$manifestschema()":
            return {}
        assert q.startswith('$id:="example.calc";')
        return {"section": section, "entity": entity}

    tools = SeafTools(portal)
    args = {"id": "example.calc"}
    assert await tools.get_entity(args) == {**args, "section": section, "entity": {"title": "Example"},
                                            "versions_available": [], "latest": None}
    missing = await tools.get_entity({**args, "version": 1})
    assert set(missing) == {"error", "versions_available"} and missing["versions_available"] == []
    assert await tools.get_entity({**args, "version": "all"}) == {**args, "section": section, "entity": entity}


async def test_list_entities():
    seen = []

    async def portal(q):
        seen.append(q)
        return {"section": "x", "total": 2, "offset": 0,
                "items": [{"id": "a", "title": "A"}, {"id": "b", "title": "B"}]}

    t = SeafTools(portal)
    r = await t.list_entities({"section": "x", "where": [{"field": "system", "value": "s1"}]})
    assert r["total"] == 2 and [i["id"] for i in r["items"]] == ["a", "b"]
    # запрос выполняет фильтрацию и страницу на портале, не выгружая раздел
    assert "$page := $matched[[0..49]]" in seen[0]
    assert "$matched := $filter(" in seen[0]


async def test_list_entities_page_window():
    seen = []

    async def portal(q):
        seen.append(q)
        return {"section": "x", "total": 100, "offset": 40, "items": []}

    t = SeafTools(portal)
    r = await t.list_entities({"section": "x", "offset": 40, "limit": 20})
    assert "$page := $matched[[40..59]]" in seen[0]
    assert r == {"section": "x", "total": 100, "offset": 40, "items": []}


SYSTEMS = "seaf.company.systems"
CLIENTS = "seaf.company.ba.clients"
DIAGRAMS = "seaf.company.app.diagrams.asis"
CHANGES = BUSINESS_PREFIX + "changes"


@pytest.fixture
def entities():
    return json.loads((Path(__file__).parent / "fixtures" / "business" / "entities.json").read_text("utf-8"))


class CatalogPortal:
    def __init__(self, root_keys, entities=None):
        self.root_keys = root_keys
        self.entities = entities or {}
        self.sections = [key for key in root_keys if key.startswith("seaf.company.")]
        self.catalog_calls = 0
        self.catalog_error = None
        self.count = 1

    async def __call__(self, q):
        if '"root_keys"' in q:
            self.catalog_calls += 1
            await asyncio.sleep(0)  # Give concurrent callers a chance to enter catalog().
            if self.catalog_error:
                raise self.catalog_error
            return {"root_keys": self.root_keys, "sections": [
                {"section": section, **self.entities.get(section, {})} for section in self.sections
            ]}
        if '"count":$count($keys(' in q:
            return [{"section": section, "count": self.count} for section in self.sections]
        if '"count":$count($ks)' in q:
            return {"count": self.count, "samples": ["example.system.first"], "attrs": ["title"]}
        if q == "$manifestschema()":
            return SCHEMA
        raise AssertionError(q)


async def test_business_catalog(entities):
    portal = CatalogPortal([*entities, DIAGRAMS, "entities", "docs"], entities)
    tools = SeafTools(portal)
    sections, details, has_module = await asyncio.gather(
        tools.list_sections({}), tools.describe_section({"section": CHANGES}), tools.has_business_module(),
    )
    assert has_module is True
    assert portal.catalog_calls == 1
    assert set((await tools.catalog()).root_keys) == set(portal.root_keys)
    business = [row for row in sections if row["module"] == "business"]
    assert len(business) == 23
    assert {row["section"]: row["part"] for row in business} == BUSINESS_SECTION_PARTS
    for row in business:
        expected = entities[row["section"]]
        assert row["title"] == expected["title"] and any("а" <= c.lower() <= "я" for c in row["title"])
        assert row["description"] == expected["description"]
    assert details["title"] == "Изменения"
    assert details["description"] == entities[CHANGES]["description"]
    assert details["module"] == "business" and details["part"] == "V. Изменение"
    by_id = {row["section"]: row for row in sections}
    assert by_id[SYSTEMS]["module"] == "core"
    assert by_id[CLIENTS]["module"] == "ba"
    assert by_id[DIAGRAMS]["module"] == "app"
    assert by_id[SYSTEMS]["description"] == entities[SYSTEMS]["description"]
    assert "part" not in by_id[SYSTEMS]

    portal.count = 2
    assert (await tools.list_sections({}))[0]["count"] == 2
    assert portal.catalog_calls == 1


async def test_catalog_without_business_preserves_descriptions(entities):
    # $.entities can advertise business sections which do not exist in the root.
    portal = CatalogPortal([SYSTEMS, "entities"], entities)
    tools = SeafTools(portal)
    (row,) = await tools.list_sections({})
    details = await tools.describe_section({"section": SYSTEMS})
    assert await tools.has_business_module() is False
    for section in (row, details):
        assert section["title"] == entities[SYSTEMS]["title"]
        assert section["description"] == SECTION_DESCRIPTIONS[SYSTEMS] != entities[SYSTEMS]["description"]
    assert portal.catalog_calls == 1


async def test_catalog_without_entities_detects_business():
    portal = CatalogPortal([SYSTEMS, CHANGES])
    tools = SeafTools(portal)
    assert await tools.has_business_module() is True
    system, change = await tools.list_sections({})
    details = await tools.describe_section({"section": SYSTEMS})
    for section in (system, details):
        assert section["title"] == SYSTEMS and section["description"] == SECTION_DESCRIPTIONS[SYSTEMS]
    assert change["title"] == CHANGES and change["description"] == ""
    assert change["module"] == "business" and change["part"] == "V. Изменение"
    assert portal.catalog_calls == 1


async def test_catalog_falls_back_per_field(entities):
    portal = CatalogPortal([SYSTEMS, CLIENTS, CHANGES, DIAGRAMS, "entities"], {
        SYSTEMS: {"title": entities[SYSTEMS]["title"], "description": ""},
        CLIENTS: {"title": "  ", "description": entities[CLIENTS]["description"]},
        CHANGES: entities[CHANGES],
    })
    tools = SeafTools(portal)
    system, client, change, diagram = await tools.list_sections({})
    assert system["title"] == entities[SYSTEMS]["title"]
    assert system["description"] == SECTION_DESCRIPTIONS[SYSTEMS]
    assert client["title"] == CLIENTS
    assert client["description"] == entities[CLIENTS]["description"]
    assert change["description"] == entities[CHANGES]["description"]
    assert diagram["description"] == SECTION_DESCRIPTIONS[DIAGRAMS]
    assert await tools.has_business_module() is True
    assert portal.catalog_calls == 1


@pytest.mark.parametrize("handler", ["list_sections", "describe_section"])
async def test_catalog_failure_falls_back_and_retries(handler, entities, caplog):
    portal = CatalogPortal([SYSTEMS, CHANGES, "entities"], entities)
    portal.catalog_error = PortalError(503, "test portal unavailable")
    tools = SeafTools(portal)

    async def system_section():
        if handler == "list_sections":
            return next(row for row in await tools.list_sections({}) if row["section"] == SYSTEMS)
        return await tools.describe_section({"section": SYSTEMS})

    fallback = await system_section()
    assert fallback["title"] == SYSTEMS and fallback["description"] == SECTION_DESCRIPTIONS[SYSTEMS]
    assert "test portal unavailable" in caplog.text
    with pytest.raises(PortalError) as exc:
        await tools.has_business_module()
    assert exc.value is portal.catalog_error
    assert portal.catalog_calls == 2

    portal.catalog_error = None
    recovered = await system_section()
    assert recovered["title"] == entities[SYSTEMS]["title"]
    assert recovered["description"] == entities[SYSTEMS]["description"]
    assert await tools.has_business_module() is True
    assert portal.catalog_calls == 3


@pytest.mark.skipif(not os.getenv("SEAF_METAMODEL_PATH"), reason="SEAF_METAMODEL_PATH not set")
def test_business_parts_match_registry():
    path = Path(os.environ["SEAF_METAMODEL_PATH"]) / "docs" / "business-module" / "registry.yaml"
    registry = yaml.safe_load(path.read_text("utf-8"))
    titles = {part["id"]: part["title"] for part in registry["parts"]}
    namespace = registry["package"]["namespace"]
    assert BUSINESS_SECTION_PARTS == {
        f"{namespace}.{entity['name']}": titles[entity["part"]] for entity in registry["entities"]
    }


@pytest.mark.skipif(not os.getenv("SEAF_METAMODEL_PATH"), reason="SEAF_METAMODEL_PATH not set")
def test_versioned_sections_and_keys_match_registry():
    path = Path(os.environ["SEAF_METAMODEL_PATH"]) / "docs" / "business-module" / "registry.yaml"
    registry = yaml.safe_load(path.read_text("utf-8"))
    namespace = registry["package"]["namespace"]
    assert VERSIONED_SECTIONS == {
        f"{namespace}.{entity['name']}" for entity in registry["entities"] if entity["versioned"]
    }
    assert VERSION_REF_TARGETS == {key: f"{namespace}.{name}" for key, name in registry["version_refs"].items()}


def test_map_keys_follow_patterns_and_exclude_declared_properties():
    rel = {"$ref": "#/$rels/seaf.company.services.service"}
    mapping = {"properties": {"metadata": {}},
               "patternProperties": {"^i[0-9]+$": {"properties": {"service": rel}}},
               "additionalProperties": {"properties": {"extra": rel}}}
    schema = {"properties": {"test": {"properties": {"m": mapping}}}}
    entity = {"m": {"i1": {"service": "yes", "extra": "wrong"},
                    "metadata": {"service": "wrong", "extra": "wrong"},
                    "other": {"service": "wrong", "extra": "yes"}}}
    links = outgoing_links(entity, extract_relations(schema)["test"])
    assert [(link["field"], link["id"]) for link in links] == [("m.extra", "yes"), ("m.service", "yes")]


@pytest.mark.parametrize("map_keyword", ["patternProperties", "additionalProperties"])
def test_map_at_entity_root_is_not_the_section_collection(map_keyword):
    fixed = {"$ref": "#/$rels/seaf.company.services.service"}
    person = {"$ref": "#/$rels/seaf.company.people.person"}
    entry = {"properties": {"ref": person}}
    entity_schema = {"properties": {"ref": fixed, "metadata": {}},
                     map_keyword: {"^i[0-9]+$": entry} if map_keyword == "patternProperties" else entry}
    schema = {"$defs": {"entity": entity_schema}, "properties": {
        "test": {"allOf": [{"patternProperties": {".*": {"$ref": "#/$defs/entity"}}}]},
    }}
    rels = extract_relations(schema)["test"]
    maps_by_target = {rel["target"]: [segment.index for segment in rel["map_segments"]] for rel in rels}
    assert maps_by_target == {"seaf.company.services": [], "seaf.company.people": [0]}
    entity = {"ref": "fixed", "i1": {"ref": "nested"}, "metadata": {"ref": "wrong"}}
    links = outgoing_links(entity, rels)
    assert {link["id"]: link["targets"] for link in links} == {
        "fixed": {"seaf.company.services"}, "nested": {"seaf.company.people"},
    }

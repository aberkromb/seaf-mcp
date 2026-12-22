"""Tests for find_relation_paths."""

import os
import sys
import time

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from seaf_mcp.relation_paths import (GENERIC_FIELD_MIN_TARGETS, HUB_FIELD_MIN_SECTIONS,
                                     MAX_PATHS, build_section_graph, find_paths, generic_fields)
from seaf_mcp.seaf_tools import SeafTools

pytestmark = pytest.mark.anyio


@pytest.fixture
def anyio_backend():
    return "asyncio"


def relmap(*edges):
    """(src, field, target) → relations map as extract_relations returns."""
    out: dict[str, list[dict[str, str]]] = {}
    for src, field, target in edges:
        out.setdefault(src, []).append({"field": field, "target": target})
    return out


S, P, C, F = "seaf.company.systems", "seaf.company.people", \
    "seaf.company.sys_components", "seaf.company.ba.functions"


# --- граф и поиск ----------------------------------------------------------

def test_direct_path():
    g = build_section_graph(relmap((S, "stakeholders.name", P)))
    paths, truncated = find_paths(g, S, P)
    assert not truncated and len(paths) == 1
    step = paths[0][0]
    assert step == {"from_section": S, "field": "stakeholders.name",
                    "to_section": P, "direction": "out"}


def test_reverse_direction():
    g = build_section_graph(relmap((S, "stakeholders.name", P)))
    paths, _ = find_paths(g, P, S)
    assert paths[0][0]["direction"] == "in"
    assert paths[0][0]["field"] == "stakeholders.name"


def test_two_equal_shortest_paths():
    g = build_section_graph(relmap((S, "owner", P), (S, "lead", P)))
    paths, truncated = find_paths(g, S, P)
    assert len(paths) == 2 and not truncated
    assert {p[0]["field"] for p in paths} == {"owner", "lead"}


def test_loop_not_repeated():
    g = build_section_graph(relmap((S, "is_part_of", S), (S, "owner", P), (P, "works_on", S)))
    paths, _ = find_paths(g, S, P)
    sections_used = [[st["to_section"] for st in p] for p in paths]
    for used in sections_used:
        assert len(used) == len(set(used))  # без повторов
    assert all(len(p) == 1 for p in paths)  # петли/циклы не удлиняют кратчайший


def test_cycle_excluded():
    g = build_section_graph(relmap((S, "a", P), (P, "b", C), (C, "c", S), (C, "d", F)))
    paths, _ = find_paths(g, S, F)
    # кратчайший: S -(in по c)-> C -(out по d)-> F; цикл S→P→C→S не вовлекается
    assert [[st["to_section"] for st in p] for p in paths] == [[C, F]]
    assert paths[0][0]["direction"] == "in"


def test_via_filter():
    g = build_section_graph(relmap((S, "owner", P), (P, "does", F), (S, "has", C), (C, "does", F)))
    paths, _ = find_paths(g, S, F, via=[C])
    assert [[st["to_section"] for st in p] for p in paths] == [[C, F]]


def test_via_does_not_filter_endpoints():
    g = build_section_graph(relmap((S, "owner", P)))
    paths, _ = find_paths(g, S, P, via=[C])
    assert len(paths) == 1  # start/end не фильтруются


def test_no_path():
    g = build_section_graph(relmap((S, "owner", P), (C, "x", F)))
    paths, truncated = find_paths(g, S, F)
    assert paths == [] and not truncated


def test_max_steps():
    edges = [(f"s{i}", "f", f"s{i+1}") for i in range(7)]
    g = build_section_graph(relmap(*edges))
    paths, _ = find_paths(g, "s0", "s6")   # 6 шагов > лимита 5
    assert paths == []
    paths, _ = find_paths(g, "s0", "s5")   # ровно 5
    assert len(paths) == 1


def test_max_ten_routes():
    edges = [(S, f"f{i}", P) for i in range(15)]
    g = build_section_graph(relmap(*edges))
    paths, truncated = find_paths(g, S, P)
    assert len(paths) == 10 and truncated


def test_exponential_graph_stops():
    # решётка 2×5: 2^5 = 32 кратчайших пути — перебор останавливается на 10
    edges = []
    for i in range(5):
        edges += [(f"a{i}", "x", f"a{i+1}"), (f"a{i}", "y", f"b{i+1}"),
                  (f"b{i}", "x", f"a{i+1}"), (f"b{i}", "y", f"b{i+1}")]
    g = build_section_graph(relmap(*edges))
    started = time.monotonic()
    paths, truncated = find_paths(g, "a0", "a5")
    assert time.monotonic() - started < 2
    assert 0 < len(paths) <= 10 and truncated


# --- через handler -----------------------------------------------------------

@pytest.fixture
def tools():
    async def run_query(q):
        assert '"root_keys"' in q
        return {"root_keys": [S, P, C, F], "sections": []}
    t = SeafTools(run_query)
    t._relations = relmap((S, "stakeholders.name", P), (P, "responsible_for", F),
                          (C, "unrelated", "seaf.company.ba.products"))
    return t


async def test_handler_path(tools):
    out = await tools.find_relation_paths({"start_section": S, "end_section": F})
    assert out["count"] == 1
    assert out["paths"][0][0]["field"] == "stakeholders.name"
    assert "JOIN не выполняется" in out["note"]


async def test_handler_no_path_lists_neighbors(tools):
    out = await tools.find_relation_paths({"start_section": S, "end_section": C})
    assert out["paths"] == [] and out["start_neighbors"] == [P]


async def test_handler_unknown_and_same_sections(tools):
    out = await tools.find_relation_paths({"start_section": "nope", "end_section": P})
    assert "не найден" in out["error"] and P in out["known_sections"]
    out = await tools.find_relation_paths({"start_section": S, "end_section": S})
    assert "совпадают" in out["error"]


def test_all_lengths_are_ordered_simple_and_via_is_an_allowlist():
    g = build_section_graph(relmap((S, "a", P), (P, "b", C), (C, "c", F),
                                   (P, "d", F), (S, "e", F)))
    paths, truncated = find_paths(g, S, F, via=[C, P], max_steps=8, all_lengths=True)
    assert not truncated
    assert [[st["to_section"] for st in p] for p in paths] == [[F], [P, F], [P, C, F]]
    paths, _ = find_paths(g, S, F, via=[P], max_steps=2, all_lengths=True)
    assert [[st["to_section"] for st in p] for p in paths] == [[F], [P, F]]
    paths, _ = find_paths(g, S, F, via=[C, P], max_steps=1, all_lengths=True)
    assert [[st["to_section"] for st in p] for p in paths] == [[F]]


def test_all_lengths_stops_at_path_limit():
    g = build_section_graph(relmap((S, "direct", F), (P, "finish", F),
                                   *((S, f"path{i}", P) for i in range(MAX_PATHS + 1))))
    paths, truncated = find_paths(g, S, F, max_steps=8, all_lengths=True)
    assert truncated and [len(p) for p in paths] == [1] + [2] * (MAX_PATHS - 1)


def test_hub_thresholds_count_distinct_sections_and_ignore_self_only_fields():
    sections = [f"s{i}" for i in range(HUB_FIELD_MIN_SECTIONS)]
    targets = [f"t{i}" for i in range(GENERIC_FIELD_MIN_TARGETS)]
    rels = relmap(*((section, "is_part_of", section) for section in sections),
                  *((section, "common", "other") for section in sections),
                  *((section, "almost_common", "other") for section in sections[:-1]),
                  *((S, "broad", target) for target in targets),
                  *((S, "almost_broad", target) for target in targets[:-1]),
                  (S, "almost_broad", targets[0]), (sections[0], "almost_common", "different"),
                  (P, "broad", C))
    assert generic_fields(rels) == [
        *({"section": section, "field": "common", "targets": 1, "reason": "sections"} for section in sections),
        {"section": S, "field": "broad", "targets": GENERIC_FIELD_MIN_TARGETS, "reason": "targets"},
    ]


def test_parallel_schema_occurrences_keep_one_versioned_step_in_both_directions():
    rels = relmap((S, "pair.metric_ref", P))
    rels[S].append({**rels[S][0], "versioned": True})
    graph = build_section_graph(rels)
    for start, end, direction in ((S, P, "out"), (P, S, "in")):
        paths, truncated = find_paths(graph, start, end)
        assert not truncated
        assert paths == [[{"from_section": start, "field": "pair.metric_ref", "to_section": end,
                           "direction": direction, "versioned": True}]]


@pytest.mark.parametrize("max_steps", [0, 9, True, "6", 1.5, None])
async def test_handler_invalid_step_limit(tools, max_steps):
    out = await tools.find_relation_paths({"start_section": S, "end_section": F, "max_steps": max_steps})
    assert "от 1 до 8" in out["error"] and "max_steps" in out["hint"]


@pytest.mark.parametrize("all_lengths", [False, True])
async def test_handler_preserves_truncation_before_first_route(tools, all_lengths):
    # The destination is outside a dense component: no path cap can fire,
    # but the real expansion cap cuts the search short.
    sections = [S, *(f"dense{i}" for i in range(12))]
    tools._relations = relmap(*((src, "join", target) for i, src in enumerate(sections)
                                for target in sections[i + 1:]), (C, "ref", F))
    out = await tools.find_relation_paths({"start_section": S, "end_section": F,
                                           "max_steps": 8, "all_lengths": all_lengths})
    assert out["paths"] == [] and out["truncated"] is True
    assert "лимит" in out["hint"]


async def test_core_only_hub_path_matches_legacy_response(tools):
    targets = [F, *(f"t{i}" for i in range(GENERIC_FIELD_MIN_TARGETS))]
    tools._relations = relmap(*((S, "broad", target) for target in targets))
    assert await tools.find_relation_paths({"start_section": S, "end_section": F}) == {
        "paths": [[{"from_section": S, "field": "broad", "to_section": F, "direction": "out"}]],
        "count": 1,
        "note": "JOIN не выполняется: используйте поля шагов, чтобы составить "
                "запрос (см. find_jsonata_examples → relations.*)",
    }


async def test_handler_integral_json_float_is_accepted(tools):
    out = await tools.find_relation_paths({"start_section": S, "end_section": F, "max_steps": 2.0})
    assert [len(p) for p in out["paths"]] == [2]


async def test_handler_unknown_section_does_not_require_a_catalog(tools):
    async def unavailable_catalog(q):
        pytest.fail(f"Unknown sections should not need a catalog query: {q}")

    tools.run_query = unavailable_catalog
    out = await tools.find_relation_paths({"start_section": S, "end_section": "unknown"})
    assert "не найден" in out["error"] and F in out["known_sections"]

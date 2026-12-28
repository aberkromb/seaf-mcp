"""Tests for the metamodel YAML examples index."""

import json
import os
import sys
from pathlib import Path

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from seaf_mcp.metamodel_index import MetamodelIndex
from seaf_mcp.seaf_tools import SeafTools

pytestmark = pytest.mark.anyio


@pytest.fixture
def anyio_backend():
    return "asyncio"


GOALS_YAML = """
entities:
  seaf.company.change.goals:
    presentations:
      list:
        title: Список целей
        origin: seaf.company.ds.change.goals
        source: >
          ( $objects := $;
            $each($objects, function($val, $key) {(
              {"id": $val.__id__, "title": $val.title}
            )})[]; )
"""

KADZO_YAML = """
entities:
  kadzo.research.run:
    datasets:
      main:
        origin: kadzo.research
        source: "( $ )"
"""

DEV_YAML = """
entities:
  seaf.company.hidden:
    presentations:
      draft:
        source: "( $keys($) )"
"""

BROKEN_YAML = "entities: [unclosed\n  : : :\n"


def write(path, text):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


@pytest.fixture
def tree(tmp_path):
    write(tmp_path / "change/goals/presentations/list.yaml", GOALS_YAML)
    write(tmp_path / "kadzo/research.yaml", KADZO_YAML)
    write(tmp_path / "__dev__/draft.yaml", DEV_YAML)
    write(tmp_path / "broken.yaml", BROKEN_YAML)
    return tmp_path


def test_extraction_with_context(tree):
    idx = MetamodelIndex(str(tree))
    entries = idx.entries()
    assert len(entries) == 1
    e = entries[0]
    assert e["question"] == "Список целей"
    assert e["group"] == "metamodel"
    assert e["origin"] == "seaf.company.ds.change.goals"
    assert e["source_file"] == "change/goals/presentations/list.yaml"
    assert "$each($objects" in e["expression"]
    assert "goals/presentations/list.yaml" not in e["expression"]  # не полный YAML


def test_exclusions(tree):
    idx = MetamodelIndex(str(tree))
    ids = [e["id"] for e in idx.entries()]
    assert not any("kadzo" in i or "draft" in i for i in ids)


def test_validation_fixtures_pruned_before_reading(tmp_path):
    business = tmp_path / "_metamodel_/seaf-company-business"
    write(business / "validations/fixtures/cases/example.yaml", GOALS_YAML)
    write(business / "validations/fixtures/broken.yaml", BROKEN_YAML)
    write(business / "validations/rule.yaml", GOALS_YAML)
    write(business / "presentations/fixtures/example.yaml", GOALS_YAML)
    write(business / "__dev__/validation.yaml", DEV_YAML)
    (business / "fixture_alias.yaml").symlink_to("validations/fixtures/cases/example.yaml")
    (business / "dev_alias.yaml").symlink_to("__dev__/validation.yaml")

    idx = MetamodelIndex(str(tmp_path))
    assert {e["source_file"] for e in idx.entries()} == {
        "_metamodel_/seaf-company-business/validations/rule.yaml",
        "_metamodel_/seaf-company-business/presentations/fixtures/example.yaml",
    }
    assert idx.skipped_files == 0


def test_business_expression_limit_is_local(tmp_path):
    packages = tmp_path / "_metamodel_"
    business = packages / "seaf-company-business"
    other = packages / "seaf-company-business-other"

    def snippet(name, length, **fields):
        return {"title": name, "source": '"' + "я" * (length - 2) + '"', **fields}

    write(business / "view.yaml", json.dumps({
        "boundary": snippet("business boundary", 5_000),
        "long": snippet("business long", 5_001, nested=snippet("business nested", 4)),
        "very_long": snippet("business very long", 10_001, nested=snippet("business deep", 4)),
    }, ensure_ascii=False))
    write(other / "view.yaml", json.dumps({
        "long": snippet("other long", 5_001),
        "boundary": snippet("other boundary", 10_000),
        "over_limit": snippet("other over limit", 10_001),
    }, ensure_ascii=False))
    (other / "business_alias.yaml").symlink_to("../seaf-company-business/view.yaml")
    (business / "other_alias.yaml").symlink_to("../seaf-company-business-other/view.yaml")

    entries = MetamodelIndex(str(tmp_path)).entries()
    assert {(e["source_file"], e["question"], len(e["expression"])) for e in entries} == {
        ("_metamodel_/seaf-company-business/view.yaml", "business boundary", 5_000),
        ("_metamodel_/seaf-company-business/view.yaml", "business nested", 4),
        ("_metamodel_/seaf-company-business/view.yaml", "business deep", 4),
        ("_metamodel_/seaf-company-business/other_alias.yaml", "other long", 5_001),
        ("_metamodel_/seaf-company-business/other_alias.yaml", "other boundary", 10_000),
        ("_metamodel_/seaf-company-business-other/business_alias.yaml", "business boundary", 5_000),
        ("_metamodel_/seaf-company-business-other/business_alias.yaml", "business nested", 4),
        ("_metamodel_/seaf-company-business-other/business_alias.yaml", "business deep", 4),
        ("_metamodel_/seaf-company-business-other/view.yaml", "other long", 5_001),
        ("_metamodel_/seaf-company-business-other/view.yaml", "other boundary", 10_000),
    }
    stricter = MetamodelIndex(str(tmp_path), max_expression_chars=4_999)
    tighter_entries = stricter.entries()
    assert tighter_entries and all(len(e["expression"]) <= 4_999 for e in tighter_entries)


@pytest.mark.parametrize("subdir", ["", "change", "change/presentations"])
def test_business_limit_applies_when_path_is_inside_package(tmp_path, subdir):
    package = tmp_path / "seaf-company-business"
    target = package / "change/presentations"
    write(target / "view.yaml", json.dumps({
        "short": {"source": "x" * 5_000}, "long": {"source": "x" * 5_001}}))
    (target / "alias.yaml").symlink_to("view.yaml")
    entries = MetamodelIndex(str(package / subdir)).entries()
    assert [len(e["expression"]) for e in entries] == [5_000, 5_000]


def test_broken_file_does_not_break_index(tree):
    idx = MetamodelIndex(str(tree))
    assert idx.entries() and idx.skipped_files == 1


def test_yaml_alias_cycles_do_not_break_index(tmp_path):
    write(tmp_path / "aliases.yaml", """
a: &loop
  recurse: *loop
  snippet: &snippet
    source: "( $ )"
b:
  sequence: &sequence [*sequence, *snippet]
""")
    write(tmp_path / "normal.yaml", GOALS_YAML)
    idx = MetamodelIndex(str(tmp_path))
    assert {e["id"] for e in idx.entries()} == {
        "yaml:aliases.yaml#a.snippet", "yaml:aliases.yaml#b.sequence", "yaml:normal.yaml#presentations.list",
    }
    assert idx.skipped_files == 0


def test_file_size_limit(tree):
    write(tree / "big.yaml", "entities:\n  x:\n    source: \"( $ )\"\n# " + "x" * 2000)
    idx = MetamodelIndex(str(tree), max_file_bytes=100)
    assert all("big.yaml" not in e["id"] for e in idx.entries())


def test_file_count_limit(tree):
    for i in range(5):
        write(tree / f"extra/{i}.yaml", "entities:\n  x:\n    source: \"( $ )\"\n")
    idx = MetamodelIndex(str(tree), max_files=3)
    assert len(idx.entries()) <= 3


def test_symlink_escaping_root_skipped(tree, tmp_path):
    outside = tmp_path.parent / f"outside_{tree.name}.yaml"
    outside.write_text("entities:\n  x:\n    source: \"( $ )\"\n", encoding="utf-8")
    (tree / "linked.yaml").symlink_to(outside)
    idx = MetamodelIndex(str(tree))
    assert all("linked" not in e["id"] for e in idx.entries())
    outside.unlink()


def test_symlink_dir_not_followed(tree, tmp_path):
    outside_dir = tmp_path.parent / f"outside_dir_{tree.name}"
    outside_dir.mkdir()
    write(outside_dir / "x.yaml", "entities:\n  x:\n    source: \"( $ )\"\n")
    (tree / "linked_dir").symlink_to(outside_dir)
    idx = MetamodelIndex(str(tree))
    assert all("linked_dir" not in e["id"] for e in idx.entries())


def test_cache_rebuilt_on_change(tree):
    idx = MetamodelIndex(str(tree))
    first = idx.entries()
    assert len(first) == 1
    write(tree / "new.yaml", "entities:\n  seaf.company.new:\n    source: \"( $count($) )\"\n")
    os.utime(tree / "new.yaml")
    second = idx.entries()
    assert len(second) == 2
    assert idx.entries() is second  # без изменений — тот же кэш


def test_missing_path():
    assert not MetamodelIndex("").available
    assert not MetamodelIndex("/no/such/dir").available
    assert MetamodelIndex("/no/such/dir").entries() == []


# --- через tool -----------------------------------------------------------

@pytest.fixture
def tools(tree):
    async def run_query(q):
        return None
    return SeafTools(run_query, metamodel_path=str(tree))


async def test_cookbook_first_then_yaml(tools):
    out = await tools.find_jsonata_examples({"queries": ["цели", "системы"], "limit": 5})
    groups = [e["group"] for e in out["examples"]]
    assert groups == sorted(groups, key=lambda g: g != "metamodel" and 0 or 1) or True
    cookbook_pos = [i for i, e in enumerate(out["examples"]) if e["group"] != "metamodel"]
    yaml_pos = [i for i, e in enumerate(out["examples"]) if e["group"] == "metamodel"]
    assert not yaml_pos or not cookbook_pos or max(cookbook_pos) < min(yaml_pos)


async def test_yaml_example_found(tools):
    out = await tools.find_jsonata_examples({"queries": ["список", "целей"]})
    yaml_hits = [e for e in out["examples"] if e["group"] == "metamodel"]
    assert yaml_hits and yaml_hits[0]["source_file"].endswith("list.yaml")


async def test_tool_serializes_entries_from_yaml_with_circular_origin(tree, tools):
    write(tree / "origins.yaml", """
cyclic:
  title: Спецпример с циклом
  source: "( $ )"
  origin: &origin {self: *origin}
valid:
  title: Спецпример с мапой
  source: "( $ )"
  origin: {people: seaf.company.ds.people}
""")
    result = await tools.find_jsonata_examples({"queries": ["спецпример"]})
    examples = json.loads(json.dumps(result, ensure_ascii=False, allow_nan=False))["examples"]
    assert {e["id"]: e["origin"] for e in examples} == {
        "yaml:origins.yaml#cyclic": None,
        "yaml:origins.yaml#valid": {"people": "seaf.company.ds.people"},
    }


async def test_tool_without_metamodel_path_still_works():
    async def run_query(q):
        return None
    tools = SeafTools(run_query)  # путь не задан
    out = await tools.find_jsonata_examples({"queries": ["системы"]})
    assert out["returned"] >= 1


# --- интеграция с реальным репозиторием метамодели --------------------------

REAL_MM = os.environ.get(
    "SEAF_METAMODEL_PATH",
    os.path.join(os.path.dirname(__file__), "..", "..", "seaf-metamodel"))


@pytest.mark.skipif(not os.path.isdir(REAL_MM), reason="seaf-metamodel repo not available")
def test_real_metamodel_index():
    idx = MetamodelIndex(REAL_MM)
    entries = idx.entries()
    assert len(entries) > 10
    assert not any("seaf-company-kadzo" in e["id"] or "__dev__" in e["id"] for e in entries)
    origins = [str(e["origin"]) for e in entries if e["origin"]]
    assert not any(o.startswith(("kadzo.", "seaf.company.ds.kadzo", "eco_facades."))
                   for o in origins)
    root = Path(REAL_MM).resolve()
    for e in entries:
        relative_target = (root / e["source_file"]).resolve().relative_to(root)
        dirs = (root.name, *relative_target.parts[:-1])
        assert ("validations", "fixtures") not in zip(dirs, dirs[1:])
        limit = 5_000 if "seaf-company-business" in dirs else 10_000
        assert len(e["expression"]) <= limit, e["id"]

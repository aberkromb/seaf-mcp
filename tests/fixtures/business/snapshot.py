#!/usr/bin/env python3
"""Capture the public M01 ArchTool fixtures; never write to the portal."""

import argparse
from hashlib import sha256
import json
from pathlib import Path
import re
import sys

import httpx
import yaml

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "src"))
from seaf_mcp.seaf_tools import extract_relations

HERE = Path(__file__).resolve().parent
STORAGE = "/seaf-core/api/core/storage"
DEMO_VERSION = "2026.36.0"
REGISTRY_SHA256 = "3ddd5dc5c2df75a64aa69c74a3b7bac829ae7125f5f114cfd3789704538f7927"
DEMO_HASH = "9a99e00859695d7a27a853c809b419faddae2f56"
BUSINESS = "seaf.company.business"
CHANGES = f"{BUSINESS}.changes"
SYSTEMS = "seaf.company.systems"
INCOMING_IDS = ("demo.metric.revenue", "demo.target.smb_regions")
OBJECTS = {
    "demo.option.smb_monthly.v1": f"{BUSINESS}.options",
    "demo.plan.smb_monthly.p1": f"{BUSINESS}.measurement_plans",
    "demo.evidence.smb_monthly.e1": f"{BUSINESS}.evidences",
    "demo.metric.revenue": f"{BUSINESS}.metrics",
    "demo.target.smb_regions": f"{BUSINESS}.targets",
    "demo.change.smb_monthly": CHANGES,
}
# Match dotted IDs in prose, paths and keys as well as in bare string values.
ID_TOKEN = re.compile(r"(?<![\w-])[A-Za-z0-9_-]+(?:\.[A-Za-z0-9_-]+)+")
# The pinned schema and descriptions mention these field paths and a template.
SCHEMA_TOKENS = frozenset({
    "artefacts.yaml", "changes.decisions", "evidences.source.review_ref",
    "evidences.subject.metric_link_ref", "metrics.observed_on_refs",
    "obligations.regulates_refs", "options.change_ref", "options.versions",
    "roles.decides_refs", "value_range.kind",
})


def render(value):
    return json.dumps(value, ensure_ascii=False, indent=2, sort_keys=True, allow_nan=False) + "\n"


def load_registry(path):
    text = path.read_text(encoding="utf-8")
    if sha256(text.encode("utf-8")).hexdigest() != REGISTRY_SHA256:
        raise ValueError("Not the registry from the pinned M01 metamodel commit (see README.md)")
    return yaml.safe_load(text)


def registry_sections(registry):
    namespace = registry["package"]["namespace"]
    return {entry["name"]: f"{namespace}.{entry['name']}" for entry in registry["entities"]}


def registry_links(registry):
    sections = registry_sections(registry)
    objects = registry["objects"]
    sets = registry["target_sets"]

    def row(section, link, source):
        targets = link["to"]
        if isinstance(targets, str):
            targets = sets[targets[1:]] if targets.startswith("@") else [targets]
        return {
            "entity": section,
            "path": link["path"],
            "to": sorted({objects[target].rsplit(".", 1)[0] for target in targets}),
            "source": source,
        }

    rows = [row(section, link, "links") for link in registry["links"]
            for section in (sections.values() if link["entity"] == "*"
                            else [sections[link["entity"]]])]
    rows += [row(patch["entity"], link, "patches") for patch in registry["patches"]
             for link in patch["links"]]
    if len({(r["entity"], r["path"]) for r in rows}) != len(rows):
        raise ValueError("Duplicate (entity, path) pairs in the registry")
    return sorted(rows, key=lambda r: (r["entity"], r["path"]))


def strings(node, *, keys=False):
    if isinstance(node, str):
        yield node
    elif isinstance(node, dict):
        if keys:
            yield from node
        for value in node.values():
            yield from strings(value, keys=keys)
    elif isinstance(node, list):
        for value in node:
            yield from strings(value, keys=keys)


def refs(node):
    if isinstance(node, dict):
        ref = node.get("$ref")
        if isinstance(ref, str) and ref.startswith("#/$defs/"):
            yield ref.split("/")[2].replace("~1", "/").replace("~0", "~")
        for value in node.values():
            yield from refs(value)
    elif isinstance(node, list):
        for value in node:
            yield from refs(value)


def slice_schema(schema, sections):
    properties = {section: schema["properties"][section] for section in sections}
    defs = {}
    pending = set(refs(properties))
    while pending:
        name = pending.pop()
        defs[name] = schema["$defs"][name]
        pending.update(set(refs(defs[name])) - defs.keys())
    return {**{k: v for k, v in schema.items() if k not in {"properties", "$defs", "$rels"}},
            "properties": properties, "$defs": defs}


def values_at(node, path):
    """Exact registry path, crossing lists but not searching unrelated fields."""
    if isinstance(node, list):
        for item in node:
            yield from values_at(item, path)
    elif not path:
        yield node
    elif isinstance(node, dict) and path[0] in node:
        yield from values_at(node[path[0]], path[1:])


def public_id(value):
    return isinstance(value, str) and value.startswith(("demo.", "example."))


def graph_targets(section, entity, links):
    result = set()
    for link in links:
        if link["entity"] == section:
            for value in values_at(entity, link["path"].split(".")):
                if not public_id(value):
                    raise ValueError("Non-demo object ID at a registry link path; refusing to write")
                result.add(value)
    return result


def check_public(payloads, inventory):
    # Reject known foreign IDs even if they have a metamodel prefix. Also check
    # dotted ID-shaped tokens without relying on the target being present.
    foreign = {item for item in inventory if not public_id(item)}
    for name, value in payloads.items():
        # Link paths come only from the checksum-verified registry.
        if name == "links.json":
            continue
        schema_tokens = SCHEMA_TOKENS if name in {"manifest_schema.json", "entities.json"} else ()
        for text in strings(value, keys=True):
            tokens = ID_TOKEN.findall(text)
            if text in foreign or foreign.intersection(tokens) or any(
                not token.startswith(("demo.", "example.", "seaf.", "dochub."))
                and not token.replace(".", "").isdecimal()  # dates and version numbers
                and token not in schema_tokens
                for token in tokens
            ):
                raise ValueError(f"Foreign object ID in {name}; refusing to write")


def jsonata(client, query, **params):
    return client.post(f"{STORAGE}/jsonata", json={"query": f"({query})", "params": params}).raise_for_status().json()


def read_snapshot(client, registry, links):
    versions = client.get(f"{STORAGE}/versions").raise_for_status().json()
    if versions.get("coreVersion") != DEMO_VERSION or versions.get("archHash") != DEMO_HASH:
        raise ValueError("Not the pinned M01 demo stand (see README.md)")
    changes = jsonata(client, '[$keys($lookup($, $params.section))]', section=CHANGES)
    if len(changes) < 4 or not all(isinstance(i, str) and i.startswith("demo.") for i in changes):
        raise ValueError("Changes must contain at least four IDs, all demo.*")

    group = registry["package"]["validators_group"]
    expected = {f"{group}.{v['name']}" for v in registry["validators"]} | {group}
    problems = sorted((r for r in client.get(f"{STORAGE}/problems/").raise_for_status().json()
                       if r["id"] == group or r["id"].startswith(group + ".")),
                      key=lambda r: r["id"])
    if [r["id"] for r in problems] != sorted(expected):
        raise ValueError("Business validators are not ready or differ from the registry")

    sections = sorted({*registry_sections(registry).values(), SYSTEMS,
                       *(p["entity"] for p in registry["patches"])})
    schema = jsonata(client, "$manifestschema()")
    entities = jsonata(client, '''$e := $.entities;
        $merge([$params.sections.($section := $; $v := $lookup($e, $section);
            {$section: {"title": $v.title, "description": $v.description}})])''', sections=sections)
    if set(entities) != set(sections):
        raise ValueError("Inconsistent section metadata")
    objects = jsonata(client, '''[$params.rows.($row := $;
        {"id": $row.id, "section": $row.section,
         "entity": $lookup($lookup($$, $row.section), $row.id)})]''',
                      rows=[{"id": i, "section": s} for i, s in sorted(OBJECTS.items())])
    if ({r["id"]: r["section"] for r in objects} != OBJECTS or len(objects) != len(OBJECTS)
            or not all(isinstance(r.get("entity"), dict) for r in objects)):
        raise ValueError("Missing expected demo objects")

    targets = set().union(*(graph_targets(r["section"], r["entity"], links) for r in objects))
    index = jsonata(client, '''[$params.sections.($s := $; $o := $lookup($$, $s);
        $params.ids[$exists($lookup($o, $))].{"id": $, "section": $s, "title": $lookup($o, $).title})]''',
                    sections=sorted(schema["properties"]), ids=sorted(targets))
    if {r["id"] for r in index} != targets:
        raise ValueError("A demo graph target could not be resolved")

    # Keep the substring prefilter of get_relations (not just exact matches).
    sources = sorted(extract_relations(schema))
    incoming = {}
    for target in INCOMING_IDS:
        candidates = jsonata(client, '''$id := $params.id;
            $merge([$params.sources.($s := $; $o := $lookup($$, $s);
              {$s: [$keys($o)[$contains($string($lookup($o, $)), $id)].{"id": $, "v": $lookup($o, $)}]})])''',
                             id=target, sources=sources)
        for section, rows in candidates.items():
            for row in rows:
                if not public_id(row["id"]):
                    raise ValueError("Foreign incoming object ID; refusing to write")
                graph_targets(section, row["v"], links)
        incoming[target] = {s: sorted(rows, key=lambda r: r["id"]) for s, rows in candidates.items()}

    # Other top-level maps (entities, docs, schema definitions, etc.) contain
    # metamodel keys, not IDs of architecture objects.
    object_sections = sorted(s for s in schema["properties"]
                             if s.startswith("seaf.company.") and not s.startswith("seaf.company.def."))
    inventory = jsonata(client, '''[$params.sections.($s := $; $keys($lookup($$, $s)))]''',
                        sections=object_sections)
    data = {
        "manifest_schema.json": slice_schema(schema, sections),
        "objects.json": sorted(objects, key=lambda r: r["id"]),
        "targets_index.json": sorted(index, key=lambda r: (r["id"], r["section"])),
        "incoming.json": incoming,
        "entities.json": entities,
        "problems.json": problems,
        "versions.json": versions,
        "links.json": links,
    }
    check_public(data, inventory)
    if client.get(f"{STORAGE}/versions").raise_for_status().json() != versions:
        raise ValueError("ArchTool version or manifest changed during capture; refusing to write")
    return data


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("url", nargs="?", help="Pinned demo stand URL; omit to generate only links.json")
    parser.add_argument("--registry", required=True, type=Path)
    parser.add_argument("--output-dir", type=Path, default=HERE)
    args = parser.parse_args()
    try:
        registry = load_registry(args.registry)
        links = registry_links(registry)
        if args.url:
            with httpx.Client(base_url=args.url, timeout=300, trust_env=False) as client:
                data = read_snapshot(client, registry, links)
        else:
            data = {"links.json": links}
        # Check and serialize the entire snapshot before touching any fixture.
        rendered = {name: render(value) for name, value in data.items()}
    except (ValueError, httpx.HTTPError) as exc:
        parser.exit(1, f"Snapshot refused: {exc}\n")
    args.output_dir.mkdir(parents=True, exist_ok=True)
    for name, text in rendered.items():
        (args.output_dir / name).write_text(text, encoding="utf-8")
    raw_links = len(registry["links"])
    raw_patches = sum(len(p["links"]) for p in registry["patches"])
    print(f"Registry: {raw_links} links + {raw_patches} patches; {len(links)} expanded pairs")
    print(f"Wrote {len(data)} file(s) to {args.output_dir}")


if __name__ == "__main__":
    main()

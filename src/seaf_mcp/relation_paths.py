"""Schema routes between sections, for building JOINs without executing them."""

from collections import defaultdict, deque
from collections.abc import Collection, Iterable, Mapping
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from .seaf_tools import Relation

MAX_PATHS = 10
MAX_STEPS = 5  # default
MAX_ALLOWED_STEPS = 8
MAX_EXPANSIONS = 20_000  # cap the number of edges examined by BFS
GENERIC_FIELD_MIN_TARGETS = 10
HUB_FIELD_MIN_SECTIONS = 10

RelationMap = Mapping[str, Iterable["Relation"]]
Edge = tuple[str, str, str, bool]  # field, neighbor, direction, versioned
SectionGraph = dict[str, list[Edge]]


def generic_fields(relmap: RelationMap) -> list[dict]:
    """Report hub fields per source, based on distinct targets and source sections."""
    by_field = defaultdict(lambda: defaultdict(set))
    for section, rels in relmap.items():
        for rel in rels:
            by_field[rel["field"]][section].add(rel["target"])

    excluded = []
    for field, sources in by_field.items():
        section_hub = (len(sources) >= HUB_FIELD_MIN_SECTIONS
                       and any(targets != {section} for section, targets in sources.items()))
        for section, targets in sources.items():
            if len(targets) >= GENERIC_FIELD_MIN_TARGETS:
                reason = "targets"
            elif section_hub:
                reason = "sections"
            else:
                continue
            excluded.append({"section": section, "field": field, "targets": len(targets), "reason": reason})
    return sorted(excluded, key=lambda row: (row["section"], row["field"]))


def build_section_graph(relmap: RelationMap,
                        excluded: Collection[tuple[str, str]] = ()) -> SectionGraph:
    """Index both directions. Keep endpoints known even when all their edges are filtered."""
    graph = defaultdict(dict)
    for src, rels in relmap.items():
        for rel in rels:
            field, target = rel["field"], rel["target"]
            outgoing, incoming = graph[src], graph[target]
            if (src, field) in excluded:
                continue
            # Multiple schema locations may describe the same section-level edge.
            versioned = bool(rel.get("versioned"))
            for edges, key in ((outgoing, (field, target, "out")),
                               (incoming, (field, src, "in"))):
                edges[key] = edges.get(key, False) or versioned
    return {section: [(*key, versioned) for key, versioned in sorted(edges.items())]
            for section, edges in graph.items()}


def find_paths(graph: SectionGraph, start: str, end: str,
               via: list[str] | None = None,
               max_paths: int = MAX_PATHS, max_steps: int = MAX_STEPS,
               max_expansions: int = MAX_EXPANSIONS,
               *, all_lengths: bool = False) -> tuple[list[list[dict]], bool]:
    """BFS of simple routes in length order; return (paths, truncated).

    With all_lengths=False, stop after finishing the first successful BFS layer.
    A nonempty `via` restricts intermediate sections, never the endpoints.
    """
    allowed = set(via or [])
    paths: list[list[dict]] = []
    expansions = 0
    queue = deque([(start, [], frozenset({start}))])
    while queue:
        section, steps, visited = queue.popleft()
        if paths and not all_lengths and len(steps) >= len(paths[0]):
            break
        if len(steps) >= max_steps:
            continue
        for field, neighbor, direction, versioned in graph.get(section, []):
            expansions += 1
            if expansions > max_expansions:
                return paths, True
            if neighbor in visited or (neighbor != end and allowed and neighbor not in allowed):
                continue
            step = {"from_section": section, "field": field,
                    "to_section": neighbor, "direction": direction}
            if versioned:
                step["versioned"] = True
            if neighbor == end:
                paths.append(steps + [step])
                if len(paths) >= max_paths:
                    return paths, True
            elif len(steps) + 1 < max_steps:
                queue.append((neighbor, steps + [step], visited | {neighbor}))
    return paths, False

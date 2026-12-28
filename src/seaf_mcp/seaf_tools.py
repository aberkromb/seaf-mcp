"""High-level SEAF tools backed by the portal API.

User input is passed via $params or encoded as JSONata literals (json.dumps),
so it cannot alter the query structure.
"""

import asyncio
import json
import logging
import re
from collections.abc import Iterable, Iterator
from dataclasses import dataclass
from datetime import datetime
from functools import lru_cache
from importlib import resources
from typing import Any, Awaitable, Callable, Protocol, TypedDict

from .describe_query import build_analyze_query
from .errors import RestClientError, RestTimeoutError
from .jsonata_preflight import preflight
from .metamodel_index import MetamodelIndex
from .problems import (BUSINESS_VALIDATOR_GROUP, DEFAULT_PROBLEM_LIMIT, PROBLEM_MODES,
                       WARMUP_HINT, build_problem_report, group_includes_business)
from .relation_paths import (MAX_ALLOWED_STEPS, MAX_STEPS, build_section_graph,
                             find_paths, generic_fields)

logger = logging.getLogger(__name__)

SECTION_PREFIX = "seaf.company."
BUSINESS_PREFIX = f"{SECTION_PREFIX}business."
GUIDE_URI = "seaf://metamodel-guide"

BUSINESS_DATE_RE = re.compile(
    r"([0-9]{4})(?:Q[1-4]|\.([0-9]{2})\.([0-9]{2})(?: ([0-9]{2}):([0-9]{2}):([0-9]{2}))?)?")
BUSINESS_TARGETS_QUERY = (
    '{"change_exists": $not($exists($params.change)) or '
    '$exists($lookup($."seaf.company.business.changes", $params.change)), '
    '"system_exists": $not($exists($params.system)) or '
    '$exists($lookup($."seaf.company.systems", $params.system))}'
)
BUSINESS_QUESTION_BINDINGS = (
    '$change := $params.change; $system := $params.system; $date := $params.date; '
    '$objects := $parsesource({"source": "seaf.ds.objects"}); '
    '$assert($type($objects) = "object", "seaf.ds.objects: ожидался объект");\n'
)

DATASET_ID_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]*")
DATASET_ID_MAX_LEN = 200
# Служебные датасеты (seaf.ds.*, seaf.toolkit.ds.*) — фактически вся модель (~20 MB),
# поэтому get_dataset по умолчанию разрешает только прикладные seaf.company.ds.*.
DATASET_ALLOWED_PREFIX = "seaf.company.ds."
DATASET_ALIAS_RE = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")

# Короткие описания разделов (по каталогу метамодели SEAF).
SECTION_DESCRIPTIONS: dict[str, str] = {
    "seaf.company.ba.clients": "Клиенты: группы внутренних/внешних получателей продуктов и услуг.",
    "seaf.company.ba.channels": "Каналы: точки взаимодействия с клиентом (цифровые, физические).",
    "seaf.company.ba.products": "Продукты: что компания предлагает клиенту.",
    "seaf.company.ba.processes": "Процессы: повторяемая деятельность бизнеса, производит продукты, использует сервисы.",
    "seaf.company.systems": "Автоматизированные системы: реестр ИТ-систем. Интеграции хранятся внутри системы в поле integrations.",
    "seaf.company.services": "Сервисы: опубликованная функциональность/контракт (API), предоставляется системой.",
    "seaf.company.sys_components": "Компоненты систем (уровень C4 Container); связь с системой хранится в компоненте: realizes_system.",
    "seaf.company.functions": "Функции: справочник прикладной функциональности, реализуется системами.",
    "seaf.company.app.diagrams.asis": "Служебное: сохранённые представления AS-IS прикладного ландшафта.",
    "seaf.company.da.aggregats": "Агрегаты: иерархия доменов/пакетов данных.",
    "seaf.company.da.business_terms": "Бизнес-термины: глоссарий.",
    "seaf.company.da.logical_entities": "Логические сущности данных; master_system — мастер-система.",
    "seaf.company.da.logical_links": "Логические связи между логическими сущностями (entity_a / entity_b).",
    "seaf.company.da.physical_tables": "Физические таблицы, реализуют логические сущности, находятся в системе.",
    "seaf.company.ai.models": "ИИ-модели: реестр ML/GenAI-моделей.",
    "seaf.company.ai.solutions": "ИИ-решения: прикладное использование ИИ.",
    "seaf.company.ai.agents": "ИИ-агенты — УСТАРЕВШАЯ сущность, используйте ai.solutions.",
    "seaf.company.change.goals": "Цели изменений.",
    "seaf.company.change.activities": "Change-активности: инициативы/проекты, реализуют цели.",
    "seaf.company.categories": "Категории: универсальная древовидная классификация.",
    "seaf.company.technologies": "Технологии: технологический радар, используются системами и компонентами.",
    "seaf.company.artefacts": "Артефакты: ADR, концепции, паттерны, отчёты.",
    "seaf.company.people": "Люди: владельцы и стейкхолдеры (ссылки через stakeholders.name и др.).",
}

# seaf-metamodel/docs/business-module/registry.yaml: parts и entities.
BUSINESS_SECTION_PARTS = {
    BUSINESS_PREFIX + name: part
    for part, names in (
        ("I. Намерение", ("metrics", "metric_links", "targets")),
        ("II. Ценностная модель", ("partners", "value_streams", "value_stages", "offers", "value_exchanges")),
        ("III. Операционная модель", ("capabilities", "roles", "org_units", "product_capabilities")),
        ("IV. Нормативная модель", ("obligations", "decision_points", "business_rules")),
        ("V. Изменение", ("changes", "options", "effect_calcs", "assumptions", "measurement_plans",
                         "experiments", "reviews")),
        ("VI. Происхождение факта", ("evidences",)),
    )
    for name in names
}

NON_LINK_DEFS = {"seaf.company.def.business.scope"}
# seaf-metamodel/docs/business-module/registry.yaml → version_refs.
VERSION_REF_TARGETS = {
    "metric_ref": BUSINESS_PREFIX + "metrics",
    "option_ref": BUSINESS_PREFIX + "options",
    "plan_ref": BUSINESS_PREFIX + "measurement_plans",
    "calc_ref": BUSINESS_PREFIX + "effect_calcs",
}
# The targets above are exactly the sections with entities[].versioned: true.
VERSIONED_SECTIONS = frozenset(VERSION_REF_TARGETS.values())


@lru_cache(maxsize=256)
def _map_pattern(pattern: str) -> re.Pattern[str] | None:
    try:
        return re.compile(pattern)
    except re.error:
        logger.warning("Unsupported relation-map pattern: %s", pattern)
        return None


@dataclass(frozen=True, order=True)
class _MapSegment:
    index: int
    pattern: str = ""
    excluded_names: tuple[str, ...] = ()
    excluded_patterns: tuple[str, ...] = ()

    def accepts(self, key: str) -> bool:
        pattern = _map_pattern(self.pattern)
        if pattern is None or not pattern.search(key) or key in self.excluded_names:
            return False
        # additionalProperties applies only to keys not covered by its siblings.
        return not any(p is None or p.search(key) for p in map(_map_pattern, self.excluded_patterns))


class _RelationField(TypedDict):
    field: str
    target: str


class Relation(_RelationField, total=False):
    versioned: bool
    # Offsets into field.split(".") and selectors for schema-declared map keys.
    # Absent means unknown (legacy fallback); [] means no maps.
    map_segments: list[_MapSegment]


def lit(value: Any) -> str:
    """Encode a Python value as a JSONata literal."""
    return json.dumps(value, ensure_ascii=False)


def load_guide() -> str:
    return resources.files("seaf_mcp").joinpath("data/metamodel_guide.md").read_text("utf-8")


def load_cookbook() -> list[dict]:
    return json.loads(
        resources.files("seaf_mcp").joinpath("data/jsonata_cookbook.json").read_text("utf-8"))


def _business_question_file(name: str):
    return resources.files("seaf_mcp").joinpath("data", "business_questions", name)


class _BusinessQuestion(TypedDict):
    question: int
    title: str
    required: list[str]


@lru_cache(maxsize=1)
def _business_question_specs() -> dict[int, _BusinessQuestion]:
    return {row["question"]: row for row in
            json.loads(_business_question_file("questions.json").read_text(encoding="utf-8"))}


def _valid_business_date(value: Any) -> bool:
    if not isinstance(value, str):
        year = _integer_version(value)
        return year is not None and 1000 <= year <= 9999
    match = BUSINESS_DATE_RE.fullmatch(value)
    if match is None:
        return False
    year, month, day, hour, minute, second = match.groups()
    try:
        datetime(int(year), int(month or "1"), int(day or "1"),
                 int(hour or "0"), int(minute or "0"), int(second or "0"))
    except ValueError:
        return False
    return True


def _compact_json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"), allow_nan=False)


def _omit_business_fields(row: dict, *fields: str) -> tuple[dict, str]:
    short = {key: value for key, value in row.items() if key not in fields}
    short["omitted"] = f"вызовите answer_business_question(question={row['question']})"
    for field in fields:
        short[f"{field}_count"] = len(row[field])
    return short, _compact_json(short)


def _fit_business_batch(result: list[dict], max_chars: int) -> str | None:
    rows = list(result)
    chunks = [_compact_json(row) for row in rows]
    size = 2 + max(0, len(chunks) - 1) + sum(map(len, chunks))
    # Prefer answer omissions, then unknown omissions. Only revisit answers
    # once an unknown omission has paid for the hint, and consider a joint
    # omission last when neither field saves space on its own.
    for fields in (("answer",), ("unknown",), ("answer",), ("answer", "unknown")):
        if size <= max_chars:
            break
        candidates = []
        for index, row in enumerate(rows):
            if not all(field in row for field in fields):
                continue
            short, chunk = _omit_business_fields(row, *fields)
            saved = len(chunks[index]) - len(chunk)
            if saved > 0:
                candidates.append((saved, index, short, chunk))
        for saved, index, short, chunk in sorted(candidates, key=lambda candidate: -candidate[0]):
            rows[index], chunks[index] = short, chunk
            size -= saved
            if size <= max_chars:
                break
    return "[" + ",".join(chunks) + "]" if size <= max_chars else None


def _format_business_result(result: list[dict] | dict, max_chars: int, *, batch: bool) -> str:
    if max_chars and isinstance(result, list):
        text = _fit_business_batch(result, max_chars)
        if text is not None:
            return text
    else:
        text = _compact_json(result)
        if not max_chars or len(text) <= max_chars:
            return text
    summary = {}
    if isinstance(result, dict) and "question" in result:
        summary = {"question": result["question"], "title": result["title"]}
    return _compact_json({**summary, "error": "Ответ не помещается в MAX_RESPONSE_CHARS",
                          "hint": "вызывайте вопросы по одному" if batch else "увеличьте MAX_RESPONSE_CHARS"})


def _business_answer_parts(value: Any, question: int) -> dict:
    def nonblank(item: Any) -> bool:
        return isinstance(item, str) and bool(item.strip())

    if value is None:
        raise ValueError("пустой ответ без unknown")
    if (not isinstance(value, dict) or not nonblank(value.get("question"))
            or not isinstance(value.get("answer"), list)
            or not all(nonblank(item) or isinstance(item, dict) for item in value["answer"])
            or not isinstance(value.get("unknown"), list)
            or not all(isinstance(item, dict) and nonblank(item.get("what")) and nonblank(item.get("investigator"))
                       for item in value["unknown"])):
        raise ValueError("неверный формат ответа портала: ожидались question, answer[] и unknown[] с what и investigator")
    if not value["answer"] and not value["unknown"]:
        raise ValueError("пустой ответ без unknown")
    if question == 14:
        answer = value["answer"]
        trace = answer[0] if len(answer) == 1 else None
        if (not isinstance(trace, dict) or not isinstance(trace.get("system"), dict)
                or not nonblank(trace["system"].get("id")) or not nonblank(trace.get("date"))
                or not isinstance(trace.get("paths"), list) or not nonblank(trace.get("note"))):
            raise ValueError("неверный формат трассы: ожидались system, date, paths[] и note")
    # For example, Python's JSON decoder represents 1e400 as float('inf').
    # Report an error for this question rather than emitting non-JSON Infinity.
    try:
        _compact_json(value)
    except ValueError as exc:
        raise ValueError("неверное представление числа в ответе портала") from exc
    return {"answer": value["answer"], "unknown": value["unknown"]}


def _normalize_words(text: str) -> list[str]:
    return [w for w in re.split(r"[^0-9a-zа-я]+", text.lower().replace("ё", "е")) if w]


def _word_matches(query_word: str, text_word: str) -> bool:
    """Prefix match of at least 5 chars (or the whole word if shorter):
    «системы» finds «систем»."""
    if min(len(query_word), len(text_word)) >= 5:
        return query_word[:5] == text_word[:5]
    return query_word == text_word


def search_cookbook(entries: list[dict], queries: list[str],
                    limit: int = 5) -> list[dict]:
    """Deterministic keyword search over cookbook entries.

    Ranking: exact section-ID hit in the raw query first, then the number of
    distinct matched query words, then the entry ID.
    """
    query_words = []
    for q in queries:
        query_words.extend(_normalize_words(str(q)))
    if not query_words:
        return []
    raw = " ".join(str(q).lower().replace("ё", "е") for q in queries)
    scored = []
    for entry in entries:
        haystack = " ".join([entry.get("question", ""), entry.get("group", ""),
                             " ".join(entry.get("sections", [])),
                             entry.get("expression", ""),
                             entry.get("explanation", "")])
        words = _normalize_words(haystack)
        matched = {qw for qw in query_words
                   if any(_word_matches(qw, w) for w in words)}
        if not matched:
            continue
        section_hit = any(sec.lower() in raw for sec in entry.get("sections", []))
        scored.append((not section_hit, -len(matched), entry["id"], entry))
    scored.sort(key=lambda t: t[:3])
    return [t[3] for t in scored[:limit]]


# --------------------------------------------------------------------------
# Relation map from $manifestschema()
# --------------------------------------------------------------------------

def extract_relations(schema: dict) -> dict[str, list[Relation]]:
    """Build the relation map from $rels refs, with schema traversal metadata."""
    defs = schema.get("$defs") or {}
    result: dict[str, list[Relation]] = {}

    def resolve(node: dict, seen: frozenset[str]) -> tuple[Any, frozenset[str]]:
        ref = node.get("$ref")
        if isinstance(ref, str) and ref.startswith("#/$defs/") and ref not in seen:
            name = ref.removeprefix("#/$defs/")
            if name not in NON_LINK_DEFS:
                return defs.get(name), seen | {ref}
        return None, seen

    def has_version(node: Any, seen: frozenset[str]) -> bool:
        if not isinstance(node, dict):
            return False
        if "version" in (node.get("properties") or {}):
            return True
        fragment, fragment_seen = resolve(node, seen)
        return has_version(fragment, fragment_seen) or any(
            has_version(part, seen) for part in node.get("allOf", [])
        )

    def walk(node: Any, path: tuple[str, ...], maps: tuple[_MapSegment, ...], seen: frozenset[str],
             versioned: bool = False, object_has_version: bool = False, collection_root: bool = False):
        if isinstance(node, list):
            for child in node:
                walk(child, path, maps, seen, versioned, object_has_version, collection_root)
            return
        if not isinstance(node, dict):
            return
        ref = node.get("$ref")
        if path and isinstance(ref, str) and ref.startswith("#/$rels/"):
            target = ref.removeprefix("#/$rels/").rsplit(".", 1)[0]
            out.add((".".join(path), target, maps, versioned))

        object_has_version = object_has_version or has_version(node, seen)
        fragment, fragment_seen = resolve(node, seen)
        if fragment is not None:
            walk(fragment, path, maps, fragment_seen, versioned, object_has_version, collection_root)
        for key, child in (node.get("properties") or {}).items():
            walk(child, (*path, key), maps, seen, key in VERSION_REF_TARGETS and object_has_version)
        for key in ("allOf", "anyOf", "oneOf", "if", "then", "else", "not"):
            walk(node.get(key), path, maps, seen, versioned, object_has_version, collection_root)
        walk(node.get("items"), path, maps, seen, versioned)
        # Ignore only the collection that contains entities. A map inside an
        # entity can itself be at offset 0 before any named property.
        patterns = node.get("patternProperties") or {}
        for pattern, child in patterns.items():
            route = maps if collection_root else (*maps, _MapSegment(len(path), pattern))
            walk(child, path, route, seen, versioned)
        extra = node.get("additionalProperties")
        if isinstance(extra, dict):
            segment = _MapSegment(len(path), excluded_names=tuple(sorted(node.get("properties") or {})),
                                  excluded_patterns=tuple(sorted(patterns)))
            walk(extra, path, maps if collection_root else (*maps, segment), seen, versioned)

    for section, node in (schema.get("properties") or {}).items():
        out: set[tuple[str, str, tuple[_MapSegment, ...], bool]] = set()
        walk(node, (), (), frozenset(), collection_root=True)
        if out:
            result[section] = []
            for field, target, maps, versioned in sorted(out):
                rel: Relation = {"field": field, "target": target, "map_segments": list(maps)}
                if versioned:
                    rel["versioned"] = True
                result[section].append(rel)
    return result


_Location = tuple[int | str, ...]


def _values_at(node: Any, path: list[str], maps: tuple[_MapSegment, ...] | None,
               depth: int = 0, parent: dict | None = None, row: str | None = None,
               source_version: int | None = None, location: _Location = (),
               ) -> Iterator[tuple[Any, dict | None, str | None, int | None, _Location]]:
    if isinstance(node, list):
        for index, item in enumerate(node):
            item_row, item_version = row, source_version
            if isinstance(item, dict):
                if depth == 1 and path[0] == "versions":
                    item_version = item.get("version")
                elif isinstance(item.get("id"), str) and item["id"]:
                    item_row = item["id"]
            yield from _values_at(item, path, maps, depth, parent, item_row, item_version, (*location, index))
    elif isinstance(node, dict) and maps and maps[0].index == depth:
        for key, item in node.items():
            if maps[0].accepts(key):
                yield from _values_at(item, path, maps[1:], depth, node, row, source_version, (*location, key))
    elif depth == len(path) and not maps:
        yield node, parent, row, source_version, location
    elif isinstance(node, dict) and depth < len(path):
        key = path[depth]
        if key in node:
            yield from _values_at(node[key], path, maps, depth + 1, node, row, source_version, (*location, key))
        elif maps is None:  # Map built without schema metadata: retain the old fallback.
            for key, item in node.items():
                if isinstance(item, dict):
                    yield from _values_at(item, path, None, depth, parent, row, source_version, (*location, key))


def values_at(obj: Any, path: list[str], map_segments: list[_MapSegment] | None = None) -> list[Any]:
    """Collect leaf values; use the legacy map fallback only with unknown metadata."""
    maps = tuple(map_segments) if map_segments is not None else None
    return [value for value, *_ in _values_at(obj, path, maps)]


def outgoing_links(entity: dict, rels: list[Relation], section: str = "") -> list[dict]:
    """Extract reference occurrences, retaining the targets of each traversed route."""
    routes: dict[str, dict[tuple[_MapSegment, ...] | None, list[Relation]]] = {}
    for rel in rels:
        maps = tuple(rel["map_segments"]) if "map_segments" in rel else None
        routes.setdefault(rel["field"], {}).setdefault(maps, []).append(rel)

    links = []
    for field, by_route in routes.items():
        path = field.split(".")
        occurrences: dict[_Location, dict] = {}
        for maps, route_rels in by_route.items():
            declared = {rel["target"] for rel in route_rels}
            versioned = any(rel.get("versioned") for rel in route_rels)
            for value, parent, row, source_version, location in _values_at(entity, path, maps):
                if not isinstance(value, str) or not value:
                    continue
                # Multiple patterns can describe the very same occurrence. Merge
                # their targets, not the targets of other locations with this field.
                link = occurrences.setdefault(location, {"field": field, "targets": set(), "id": value, "ref": {}})
                link["targets"].update(declared)
                ref = link["ref"]
                if row:
                    ref["row"] = row
                if type(source_version) is int:
                    ref["source_version"] = source_version
                if versioned and parent:
                    if type(parent.get("version")) is int:
                        ref["version"] = parent["version"]
                    if section == BUSINESS_PREFIX + "evidences" and field == "subject.delta.option_ref":
                        if isinstance(parent.get("delta_id"), str) and parent["delta_id"]:
                            ref["target_row"] = parent["delta_id"]
        links.extend(occurrences.values())
    return links


def _integer_version(value: Any) -> int | None:
    # JSON Schema's integer type includes integral floats but not booleans.
    if type(value) is int or (isinstance(value, float) and value.is_integer()):
        return int(value)
    return None


def _has_version_pair(value: Any) -> bool:
    """Cheap shape check before loading the schema, not a declaration of a link."""
    if isinstance(value, dict):
        if _integer_version(value.get("version")) is not None and any(
            isinstance(value.get(key), str) and value[key] for key in VERSION_REF_TARGETS
        ):
            return True
        return any(map(_has_version_pair, value.values()))
    return isinstance(value, list) and any(map(_has_version_pair, value))


def _version_pairs(entity: Any, rels: Iterable[Relation]) -> Iterator[tuple[str, str, str, int]]:
    seen: set[tuple[str, _Location]] = set()
    for rel in rels:
        if not rel.get("versioned"):
            continue
        field = rel["field"]
        path = field.split(".")
        section = VERSION_REF_TARGETS.get(path[-1])
        if section is None:
            continue
        maps = tuple(rel["map_segments"]) if "map_segments" in rel else None
        for value, parent, _, _, location in _values_at(entity, path, maps):
            if not isinstance(value, str) or not value or not parent or parent.get(path[-1]) != value:
                continue
            version = _integer_version(parent.get("version"))
            occurrence = (field, location)
            if version is not None and occurrence not in seen:
                seen.add(occurrence)
                yield field, section, value, version


# --------------------------------------------------------------------------
# Tools
# --------------------------------------------------------------------------

class RunQuery(Protocol):
    async def __call__(self, query: str, params: dict[str, Any] | None = None) -> Any: ...


RunDataset = Callable[[str, dict[str, Any] | None], Awaitable[Any]]
RunDatasetInline = Callable[[str | dict, str, dict[str, Any] | None], Awaitable[Any]]
ReadProblems = Callable[[], Awaitable[list[dict[str, Any]]]]
ReadDocument = Callable[[str, str, str], Awaitable[str]]


@dataclass(frozen=True)
class SectionCatalog:
    root_keys: tuple[str, ...]
    sections: dict[str, dict[str, str]]

    @property
    def has_business_module(self) -> bool:
        return any(key.startswith(BUSINESS_PREFIX) for key in self.root_keys)


def _catalog_text(value: Any, fallback: str) -> str:
    return value if isinstance(value, str) and value.strip() else fallback


def _section_fields(section: str, catalog: SectionCatalog | None) -> dict[str, str]:
    meta = catalog.sections.get(section, {}) if catalog else {}
    segments = section.split(".")
    fields = {
        "title": meta.get("title", section),
        "description": (meta["description"] if meta and catalog.has_business_module
                        else SECTION_DESCRIPTIONS.get(section, "")),
        "module": segments[2] if section.startswith(SECTION_PREFIX) and len(segments) >= 4 else "core",
    }
    if section in BUSINESS_SECTION_PARTS:
        fields["part"] = BUSINESS_SECTION_PARTS[section]
    return fields


class SeafTools:
    def __init__(self, run_query: RunQuery, run_dataset: RunDataset | None = None,
                 run_dataset_inline: RunDatasetInline | None = None,
                 max_chars: int = 50000, metamodel_path: str = "", *,
                 read_problems: ReadProblems | None = None,
                 read_document: ReadDocument | None = None):
        self.run_query = run_query
        self.run_dataset = run_dataset
        self.run_dataset_inline = run_dataset_inline
        self.read_problems = read_problems
        self.read_document = read_document
        self.max_chars = max_chars
        self._catalog: SectionCatalog | None = None
        self._relations: dict[str, list[Relation]] | None = None
        self._cookbook: list[dict] | None = None
        self._metamodel = MetamodelIndex(metamodel_path) if metamodel_path else None
        self._lock = asyncio.Lock()

    async def relations(self) -> dict[str, list[Relation]]:
        async with self._lock:
            if self._relations is None:
                schema = await self.run_query("$manifestschema()")
                self._relations = extract_relations(schema or {})
                logger.info(f"Relation map built for {len(self._relations)} sections")
            return self._relations

    async def catalog(self) -> SectionCatalog:
        """Read section metadata and root keys together; cache only a successful read."""
        async with self._lock:
            if self._catalog is None:
                q = ('$root := $keys($); $entities := $.entities; '
                     '{"root_keys": [$root], "sections": '
                     f'[$root[$substring($,0,{len(SECTION_PREFIX)})={lit(SECTION_PREFIX)}].('
                     '$section := $; $meta := $lookup($entities, $section); '
                     '{"section": $section, "title": $meta.title, "description": $meta.description})]}')
                data = await self.run_query(q)
                if (not isinstance(data, dict) or not isinstance(data.get("root_keys"), list)
                        or not all(isinstance(key, str) for key in data["root_keys"])
                        or not isinstance(data.get("sections"), list)
                        or not all(isinstance(row, dict) and isinstance(row.get("section"), str)
                                   for row in data["sections"])):
                    raise ValueError("Invalid section catalog response from portal")
                sections = {}
                for row in data["sections"]:
                    section = row["section"]
                    sections[section] = {
                        "title": _catalog_text(row.get("title"), section),
                        "description": _catalog_text(row.get("description"), SECTION_DESCRIPTIONS.get(section, "")),
                    }
                self._catalog = SectionCatalog(tuple(data["root_keys"]), sections)
            return self._catalog

    async def has_business_module(self) -> bool:
        return (await self.catalog()).has_business_module

    async def _catalog_or_none(self) -> SectionCatalog | None:
        try:
            return await self.catalog()
        except Exception as exc:
            # Only section presentation can fall back; module detection must surface portal errors.
            logger.warning("Could not load section catalog: %s", exc)
            return None

    # --- handlers ---------------------------------------------------------

    async def list_sections(self, args: dict) -> Any:
        q = (f'$keys($)[$substring($,0,{len(SECTION_PREFIX)})={lit(SECTION_PREFIX)}]'
             '.{"section":$, "count":$count($keys($lookup($$,$)))}')
        rows = _as_list(await self.run_query(q))
        catalog = await self._catalog_or_none() if rows else None
        return [{**row, **_section_fields(row["section"], catalog)} for row in rows]

    async def describe_section(self, args: dict) -> Any:
        section = args["section"]
        info = await self._describe_section(section)
        if "error" not in info:
            info.update(_section_fields(section, await self._catalog_or_none()))
        return info

    async def _describe_section(self, section: str) -> dict:
        q = (f'$o:=$lookup($,{lit(section)}); $ks:=$keys($o); '
             '{"count":$count($ks),"samples":[$ks[[0..2]]],"attrs":[$ks.$keys($lookup($o,$))]}')
        data = await self.run_query(q)
        if not data or not data.get("count"):
            return {"error": f"Section '{section}' not found or empty. Use list_sections."}
        freq: dict[str, int] = {}
        for attr in data.get("attrs") or []:
            freq[attr] = freq.get(attr, 0) + 1
        relmap = await self.relations()
        outgoing = _describe_fields(relmap.get(section, []), "target")
        incoming = [
            {"from_section": src, **field}
            for src, rels in relmap.items() if src != section
            for field in _describe_fields(r for r in rels if r["target"] == section)
        ]
        return {
            "section": section,
            "count": data["count"],
            "attributes": dict(sorted(freq.items(), key=lambda kv: -kv[1])),
            "outgoing_relation_fields": outgoing,
            "incoming_relation_fields": incoming,
            "sample_ids": data.get("samples") or [],
        }

    async def _read_full_entity(self, entity_id: str) -> dict | list[dict]:
        q = (f'$id:={lit(entity_id)}; $root:=$; '
             f'$keys($root)[$substring($,0,{len(SECTION_PREFIX)})={lit(SECTION_PREFIX)}]'
             '[$exists($lookup($lookup($root,$),$id))]'
             '.{"section":$,"entity":$lookup($lookup($root,$),$id)}')
        rows = _as_list(await self.run_query(q))
        if not rows:
            return {"error": f"Entity '{entity_id}' not found. Use find_entities."}
        return [{"id": entity_id, **row} for row in rows] if len(rows) > 1 else {"id": entity_id, **rows[0]}

    async def get_entity(self, args: dict) -> Any:
        requested = args.get("version")
        version = "all" if requested == "all" else _integer_version(requested)
        if "version" in args and version is None:
            return {"error": "version must be an integer or 'all'."}

        entity_id = args["id"]
        found = await self._read_full_entity(entity_id)
        if isinstance(found, dict) and "error" in found:
            return found
        rows = found if isinstance(found, list) else [found]
        results = []
        visible = []
        for row in rows:
            section = row["section"]
            entity = row["entity"]
            if section in VERSIONED_SECTIONS and version != "all":
                entity = entity or {}
                raw_versions = entity.get("versions")
                by_number: dict[int, dict] = {}
                if isinstance(raw_versions, list):
                    for item in raw_versions:
                        number = _integer_version(item.get("version")) if isinstance(item, dict) else None
                        if number is not None:
                            by_number.setdefault(number, item)
                available = sorted(by_number)
                if version is not None and version not in by_number:
                    results.append({"error": f"Version {version} of '{entity_id}' not found in '{section}'.",
                                    "versions_available": available})
                    continue
                latest = available[-1] if available else None
                entity = {key: value for key, value in entity.items() if key != "versions"}
                row = {**row, "entity": entity, "versions_available": available, "latest": latest}
                if latest is not None:
                    row["version_data"] = by_number[latest if version is None else version]
                    # Walk the selected data at its original schema path, versions.*.
                    entity = {**entity, "versions": [row["version_data"]]}
            elif section not in VERSIONED_SECTIONS and version is not None:
                row = {**row, "note": "version is ignored for this non-versioned section."}
            results.append(row)
            visible.append((row, entity))

        if visible:
            try:
                await self._add_version_refs(visible)
            except (RestClientError, json.JSONDecodeError) as exc:
                # Enrichment is optional; do not discard a successful entity read.
                logger.warning("Could not load get_entity version_refs: %s", exc)
        return results if isinstance(found, list) else results[0]

    async def get_document(self, args: dict) -> Any:
        entity_id = args["id"]
        found = await self._read_full_entity(entity_id)
        if isinstance(found, dict) and "error" in found:
            return found
        rows = found if isinstance(found, list) else [found]
        parts = []
        for row in rows:
            entity = row["entity"] if isinstance(row["entity"], dict) else {}
            template = entity.get("template")
            if not isinstance(template, str) or not template.strip():
                continue
            text = await self.read_document(row["section"], entity_id, template)
            facts = [f"{key}: {entity[key]}" for key in ("title", "status", "version") if entity.get(key)]
            parts.append("\n".join([f"id: {entity_id}", f"section: {row['section']}", *facts, "", text]))
        if not parts:
            return {"error": f"Entity '{entity_id}' has no document (no template field). Use get_entity."}
        return "\n\n".join(parts)

    async def _add_version_refs(self, visible: list[tuple[dict, Any]]) -> None:
        # Ordinary reads must not depend on a separate schema request.
        if self._relations is None and not any(_has_version_pair(entity) for _, entity in visible):
            return
        relmap = await self.relations()
        pairs: list[tuple[dict, str, dict]] = []
        ids_by_section: dict[str, set[str]] = {}
        for row, entity in visible:
            for field, section, ref, version in _version_pairs(entity, relmap.get(row["section"], [])):
                pairs.append((row, section, {"field": field, "ref": ref, "version": version}))
                ids_by_section.setdefault(section, set()).add(ref)
        if not pairs:
            return

        # Lookup by (section, ID), projecting only titles and version numbers.
        ids = {section: sorted(values) for section, values in sorted(ids_by_section.items())}
        q = (f'$version_ids:={lit(ids)}; $root:=$; [$keys($version_ids).($s:=$; $o:=$lookup($root,$s); '
             '$lookup($version_ids,$s)[$exists($lookup($o,$))].($v:=$lookup($o,$); '
             '{"id":$, "section":$s, "title":$v.title, "versions": '
             '$type($v.versions) = "array" ? [$filter($v.versions, function($item){'
             '$type($item) = "object" and $type($lookup($item,"version")) = "number"}).version] : []}))]')
        targets = {(target["section"], target["id"]): (target.get("title"), {
            number for value in target["versions"] if (number := _integer_version(value)) is not None})
            for target in _as_list(await self.run_query(q))}
        for row, section, ref in pairs:
            title, numbers = targets.get((section, ref["ref"]), (None, ()))
            row.setdefault("version_refs", []).append({**ref, "title": title, "exists": ref["version"] in numbers})

    async def find_entities(self, args: dict) -> Any:
        text = args["text"]
        limit = max(1, min(int(args.get("limit") or 20), 200))
        section = args.get("section")
        secs = (f"[{lit(section)}]" if section else
                f'$keys($)[$substring($,0,{len(SECTION_PREFIX)})={lit(SECTION_PREFIX)}]')
        q = (f'$t:=$lowercase({lit(text)}); $secs:={secs}; '
             '$r:=[$secs.($s:=$; $o:=$lookup($$,$s); $keys($o)['
             '$contains($lowercase($),$t) '
             'or $contains($lowercase($string($lookup($o,$).title)),$t) '
             'or $contains($lowercase($string($lookup($o,$).description)),$t)'
             '].{"section":$s,"id":$,"title":$lookup($o,$).title})]; '
             f'{{"total":$count($r),"items":[$r[[0..{limit - 1}]]]}}')
        return await self.run_query(q)

    async def relation_targets(self, ids: set[str]) -> list[dict]:
        """Resolve IDs in one query, keeping matches from every section."""
        if not ids:
            return []
        q = (f'$ids:={lit(sorted(ids))}; [$keys($)[$substring($,0,{len(SECTION_PREFIX)})={lit(SECTION_PREFIX)}]'
             '.($s:=$; $o:=$lookup($$,$s); $ids[$exists($lookup($o,$))]'
             '.{"id": $, "section": $s, "title": $lookup($o,$).title})]')
        return _as_list(await self.run_query(q))

    async def get_relations(self, args: dict) -> Any:
        entity_id = args["id"]
        direction = args.get("direction") or "both"
        field_filter = args.get("field")
        limit = max(1, min(int(args.get("limit") or 20), 500))
        relmap = await self.relations()
        found = await self._read_full_entity(entity_id)
        if isinstance(found, dict) and "error" in found:
            return found
        rows = found if isinstance(found, list) else [found]

        def links(section: str, entity: dict) -> list[dict]:
            rels = relmap.get(section, [])
            if field_filter:
                rels = [rel for rel in rels if rel["field"] == field_filter]
            return outgoing_links(entity, rels, section)

        outgoing: list[dict] = []
        if direction in ("out", "both"):
            refs = [link for row in rows for link in links(row["section"], row["entity"] or {})]
            matches: dict[str, dict[str, Any]] = {}
            for target in await self.relation_targets({link["id"] for link in refs}):
                matches.setdefault(target["id"], {})[target["section"]] = target.get("title")
            for link in refs:
                titles = matches.get(link["id"], {})
                declared = link["targets"]
                # Single-target fields still point to their declared section even if dangling.
                sections = sorted(declared if len(declared) == 1 else declared & titles.keys())
                for section in sections or [None]:
                    outgoing.append({**link, "target_section": section, "title": titles.get(section),
                                     "ambiguous": len(sections) > 1})

        incoming: list[dict] = []
        # A duplicated ID can be the target of distinct edges. Name the target
        # section in each incoming group only when the top-level section is ambiguous.
        target_sections = {row["section"] for row in rows}
        incoming_keys = ("field", "section", "target_section") if len(target_sections) > 1 else ("field", "section")
        if direction in ("in", "both"):
            sources = sorted(src for src, rels in relmap.items() if any(
                r["target"] in target_sections and (not field_filter or r["field"] == field_filter)
                for r in rels
            ))
            if sources:
                # Server-side prefilter by substring, exact match locally.
                q = (f'$id:={lit(entity_id)}; $merge([{lit(sources)}.($s:=$; $o:=$lookup($$,$s); '
                     '{$s: [$keys($o)[$contains($string($lookup($o,$)),$id)]'
                     '.{"id":$,"v":$lookup($o,$)}]})])')
                candidates = await self.run_query(q) or {}
                for src, objs in candidates.items():
                    for obj in _as_list(objs):
                        entity = obj.get("v") or {}
                        for link in links(src, entity):
                            if link["id"] == entity_id:
                                for section in sorted(link["targets"] & target_sections):
                                    incoming.append({"section": src, "id": obj["id"], "title": entity.get("title"),
                                                     "field": link["field"], "ref": link["ref"],
                                                     "target_section": section})

        out_groups = _group(outgoing, ("field", "target_section"))
        in_groups = _group(incoming, incoming_keys)

        truncated = False
        for g in [*out_groups, *in_groups]:
            g["count"] = len(g["items"])
            if g["count"] > limit:
                g["items"] = g["items"][:limit]
                truncated = True
        result = {
            "id": entity_id,
            "section": rows[0]["section"],
            "title": (rows[0]["entity"] or {}).get("title"),
            "outgoing": out_groups,
            "incoming": in_groups,
        }
        if truncated:
            result["note"] = (f"Some groups truncated to {limit} items (see count). "
                              "Use field=<name> and a larger limit to get all.")
        return result

    async def list_entities(self, args: dict) -> Any:
        section = args["section"]
        limit = max(1, min(int(args.get("limit") or 50), 500))
        offset = max(0, int(args.get("offset") or 0))
        fields = args.get("fields") or ["title"]
        where = args.get("where") or []
        return await self.run_query(
            build_list_entities_query(section, where, fields, offset, limit))

    async def metamodel_guide(self, args: dict) -> Any:
        return load_guide()

    async def find_relation_paths(self, args: dict) -> Any:
        start, end = args.get("start_section"), args.get("end_section")
        via = args.get("via_sections") or []
        max_steps = args.get("max_steps", MAX_STEPS)
        # JSON Schema's integer type accepts integral floats (e.g. 6.0).
        if isinstance(max_steps, float) and max_steps.is_integer():
            max_steps = int(max_steps)
        if type(max_steps) is not int or not 1 <= max_steps <= MAX_ALLOWED_STEPS:
            return {"error": f"max_steps должен быть целым числом от 1 до {MAX_ALLOWED_STEPS}",
                    "hint": f"Укажите max_steps в этом диапазоне или опустите его (по умолчанию {MAX_STEPS})."}
        if start == end:
            return {"error": "start_section и end_section совпадают: укажите два разных раздела"}
        all_lengths = args.get("all_lengths", False)
        include_generic = args.get("include_generic", False)
        relmap = await self.relations()
        known = {section for section, rels in relmap.items() if rels}
        known.update(rel["target"] for rels in relmap.values() for rel in rels)
        for name, value in (("start_section", start), ("end_section", end)):
            if value not in known:
                return {"error": f"Раздел {value} не найден в карте связей ({name})",
                        "known_sections": sorted(known)}

        filter_generic = not include_generic and await self.has_business_module()
        excluded = generic_fields(relmap) if filter_generic else []
        graph = build_section_graph(relmap, {(row["section"], row["field"]) for row in excluded})
        paths, truncated = find_paths(graph, start, end, via, max_steps=max_steps, all_lengths=all_lengths)
        guidance = filter_generic or any(key in args for key in ("max_steps", "all_lengths", "include_generic"))
        if paths:
            result = {"paths": paths, "count": len(paths),
                      "note": "JOIN не выполняется: используйте поля шагов, чтобы составить "
                              "запрос (см. find_jsonata_examples → relations.*)"}
            longest = len(paths[-1])
            can_increase_steps = longest == max_steps < MAX_ALLOWED_STEPS
            if guidance and (can_increase_steps or (longest < max_steps and (not all_lengths or truncated))):
                hint = ("Для более длинных маршрутов задайте all_lengths=true и сузьте "
                        "via_sections до нужных промежуточных разделов.")
                if can_increase_steps:
                    hint += f" Увеличьте max_steps (до {MAX_ALLOWED_STEPS})."
                result["hint"] = hint
        else:
            neighbors = sorted({target for _, target, _, _ in graph[start]})
            hint = (f"Пути до {end} не найдено (≤{max_steps} шагов"
                    f"{', через ' + ', '.join(via) if via else ''}). "
                    "Уточните запрос или снимите via_sections.")
            if guidance:
                options = []
                if excluded:
                    options.append("include_generic=true")
                if not all_lengths:
                    options.append("all_lengths=true с via_sections")
                if max_steps < MAX_ALLOWED_STEPS:
                    options.append(f"увеличить max_steps (до {MAX_ALLOWED_STEPS})")
                if truncated:
                    hint = "Поиск прерван по лимиту до первого маршрута. Сузьте via_sections."
                elif options:
                    hint += " Можно попробовать " + " или ".join(options) + "."
            result = {"paths": [], "hint": hint, "start_neighbors": neighbors}
        if truncated:
            result["truncated"] = True
        if excluded:
            result["excluded_generic_fields"] = excluded
        return result

    async def find_jsonata_examples(self, args: dict) -> Any:
        queries = args.get("queries") or []
        limit = args.get("limit", 5)
        try:
            limit = max(1, min(10, int(limit)))
        except (TypeError, ValueError):
            limit = 5
        if self._cookbook is None:
            self._cookbook = load_cookbook()
        if not queries:
            return {"hint": "Пустой queries: передайте ключевые слова, например "
                            "[\"системы\", \"стейкхолдеры\"] или [\"seaf.company.people\"]",
                    "examples": []}
        found = search_cookbook(self._cookbook, queries, limit)
        if any(entry["group"] == "business" for entry in found):
            try:
                has_business = await self.has_business_module()
            except (RestClientError, ValueError) as exc:
                # The cookbook is useful offline too; a failed read does not prove absence.
                logger.warning("Could not determine business module availability for cookbook: %s", exc)
            else:
                if not has_business:
                    generic = [entry for entry in self._cookbook if entry["group"] != "business"]
                    found = search_cookbook(generic, queries, limit)
        if self._metamodel is not None and len(found) < limit:
            if self._metamodel.available:
                yaml_hits = search_cookbook(self._metamodel.entries(), queries,
                                            limit - len(found))
                found.extend(yaml_hits)
            else:
                logger.warning(f"SEAF_METAMODEL_PATH недоступен: {self._metamodel.path}")
        if not found:
            return {"hint": "Примеры не найдены: измените термины (попробуйте ID раздела "
                            "или слово из вопроса). Полный справочник приёмов — metamodel_guide.",
                    "examples": []}
        return {"examples": found, "returned": len(found)}

    async def inspect_sections(self, args: dict) -> Any:
        sections = args.get("sections")
        if not isinstance(sections, list) or not sections:
            return {"error": "Invalid sections: expected a non-empty list of 1-5 section IDs."}
        if len(sections) > 5:
            return {"error": f"Too many sections ({len(sections)}): inspect up to 5 per call."}
        if len(set(sections)) != len(sections):
            return {"error": f"Duplicate sections: {sorted({s for s in sections if sections.count(s) > 1})}."}
        if not all(isinstance(s, str) and s for s in sections):
            return {"error": "Invalid sections: every entry must be a non-empty string."}
        raw_limit = args.get("sample_limit")
        if raw_limit is None:
            sample_limit = 2
        else:
            try:
                sample_limit = int(raw_limit)
            except (TypeError, ValueError):
                return {"error": "Invalid sample_limit: expected an integer (1-3, default 2)."}
        if not 1 <= sample_limit <= 3:
            return {"error": "Invalid sample_limit: expected 1-3 (default 2)."}

        effective_max = self.max_chars if self.max_chars > 0 else 50000
        budget = max(500, effective_max // (len(sections) * sample_limit * 2))
        semaphore = asyncio.Semaphore(3)

        async def inspect_one(section: str) -> dict:
            async with semaphore:
                try:
                    info = await self._describe_section(section)
                    if "error" in info:
                        return {"section": section, "error": info["error"]}
                    q = (f'$o:=$lookup($,{lit(section)}); $ks:=$keys($o)[[0..{sample_limit - 1}]]; '
                         '[$ks.$lookup($o, $)]')
                    raw = await self.run_query(q)
                    samples = [_shrink(s, budget) for s in _as_list(raw)]
                    info.pop("sample_ids", None)
                    return {**info, "samples": samples}
                except Exception as e:
                    return {"section": section, "error": f"{type(e).__name__}: {e}"}

        rows = await asyncio.gather(*(inspect_one(s) for s in sections))
        found = [row for row in rows if "error" not in row]
        if found:
            # Share even a failed catalog lookup within this batch, but retry on the next call.
            catalog = await self._catalog_or_none()
            for row in found:
                row.update(_section_fields(row["section"], catalog))
        return {"sections": rows,
                "note": "samples are capped; use describe_section for one section without samples."}

    async def get_dataset(self, args: dict) -> Any:
        dataset_id = args["dataset_id"]
        id_error = _validate_dataset_id(dataset_id)
        if id_error:
            return {"error": id_error.replace("Invalid dataset id", "Invalid dataset_id")}
        if not dataset_id.startswith(DATASET_ALLOWED_PREFIX):
            return {"error": f"Dataset '{dataset_id}' is outside the allowlist '{DATASET_ALLOWED_PREFIX}*'. "
                             "Service datasets (seaf.ds.*, seaf.toolkit.ds.*) can be tens of MB; "
                             "query them with a filter via query_dataset when it becomes available."}
        params = args.get("params")
        if params is not None and not isinstance(params, dict):
            return {"error": f"Invalid params for '{dataset_id}': expected an object."}
        if self.run_dataset is None:
            return {"error": "Dataset access is not configured."}
        result = await self.run_dataset(dataset_id, params)
        if result is None:
            return {"error": f"Dataset '{dataset_id}' not found: portal returned HTTP 200 "
                             "with an empty (null) response. Verify the dataset ID."}
        return result

    async def query_dataset(self, args: dict) -> Any:
        origin = args.get("origin")
        source = args.get("source")
        params = args.get("params")
        if not isinstance(source, str) or not source.strip():
            return {"error": "Invalid source: expected a non-empty JSONata expression."}
        origin_error = _validate_origin(origin)
        if origin_error:
            return {"error": origin_error}
        if params is not None and not isinstance(params, dict):
            return {"error": "Invalid params: expected an object."}
        if self.run_dataset_inline is None:
            return {"error": "Dataset access is not configured."}
        hint = preflight(source, root_label="the whole dataset (can be tens of MB)")
        if hint:
            return {"error": f"Query preflight: {hint}"}
        result = await self.run_dataset_inline(origin, f"({source.strip()})", params)
        if result is None:
            return {"error": "Query succeeded but returned nothing (undefined): the portal sent "
                             "HTTP 200 with an empty body. Check field names and filters."}
        return result

    async def answer_business_question(self, args: dict) -> str:
        question = args.get("question")
        result = await self._answer_business_questions(question, args)
        return _format_business_result(result, self.max_chars, batch=question == "all")

    async def _answer_business_questions(self, question: Any, args: dict) -> dict | list[dict]:
        specs = _business_question_specs()
        batch = question == "all"
        number = _integer_version(question)
        if not batch and number not in specs:
            return {"error": 'question: укажите число от 1 до 14 или "all"'}

        selected = list(specs.values()) if batch else [specs[number]]
        required = specs[1]["required"] if batch else selected[0]["required"]
        for key in required:
            if key not in args:
                return {"error": f"Обязательный параметр: {key}"}
        params = {key: args[key] for key in ("change", "system", "date") if key in args}
        for key in ("change", "system"):
            if key in params and (not isinstance(params[key], str) or not params[key].strip()):
                return {"error": f"{key}: укажите непустой ID"}
        if "date" in params and not _valid_business_date(params["date"]):
            return {"error": "date: укажите существующую дату в формате YYYY, YYYYQN (N от 1 до 4), "
                             "YYYY.MM.DD или YYYY.MM.DD HH:MM:SS"}

        # A single request checks all relevant IDs before any questions run.
        targets = {key: params[key] for key in ("change", "system") if key in params
                   and (key == "system" or key in required)}
        try:
            if not await self.has_business_module():
                return {"error": "Бизнес-модуль не подключён: нет разделов seaf.company.business.*"}
            exists = await self.run_query(BUSINESS_TARGETS_QUERY, params=targets)
            if not isinstance(exists, dict) or any(type(exists.get(f"{key}_exists")) is not bool for key in targets):
                raise ValueError("ожидались признаки наличия change и system")
        except (RestClientError, ValueError) as exc:
            return {"error": f"Не удалось проверить модель портала: {exc}"}
        for key, entity_id in targets.items():
            if not exists[f"{key}_exists"]:
                section = "seaf.company.business.changes" if key == "change" else "seaf.company.systems"
                return {"error": f"{key} {entity_id!r} не найден в {section}"}

        rows = []
        for spec in selected:
            index = spec["question"]
            row = {"question": index, "title": spec["title"]}
            if batch and index == 14 and any(key not in params for key in spec["required"]):
                row["skipped"] = "нужны system и date"
            else:
                try:
                    expr = _business_question_file(f"q{index:02}.jsonata").read_text(encoding="utf-8")
                    answer = await self.run_query(f"{BUSINESS_QUESTION_BINDINGS}({expr}\n)", params=params)
                    row.update(_business_answer_parts(answer, index))
                except Exception as exc:
                    row["error"] = str(exc) or type(exc).__name__
            rows.append(row)
        return rows if batch else rows[0]

    async def list_problems(self, args: dict) -> dict:
        limit = _integer_version(args.get("limit", DEFAULT_PROBLEM_LIMIT))
        if limit is None or limit < 0:
            return {"error": "Invalid limit: expected a non-negative integer."}
        if self.read_problems is None:
            return {"error": "Validation problems access is not configured."}
        try:
            rows = await self.read_problems()
        except RestTimeoutError as exc:
            return {"error": str(exc), "hint": WARMUP_HINT}
        if not rows:
            return {"error": "Портал не вернул ни одного валидатора.", "hint": WARMUP_HINT}
        group = args.get("group", "")
        business_module = group_includes_business(group) and await self.has_business_module()
        return build_problem_report(rows, args, group=group, limit=limit, business_module=business_module)

    async def describe_query_result(self, args: dict) -> Any:
        query = args.get("query")
        if not isinstance(query, str) or not query.strip():
            return {"error": "Invalid query: expected a non-empty JSONata expression."}
        hint = preflight(query)
        if hint:
            return {"error": f"Query preflight: {hint}"}
        result = await self.run_query(build_analyze_query(query))
        if result is None:
            return {"result_type": "missing", "count": 0,
                    "note": "The query succeeded but returned nothing (undefined)."}
        if isinstance(result, dict) and result.get("result_type") == "missing":
            result["note"] = "The query succeeded but returned nothing (undefined)."
        return result

    # --- registry ----------------------------------------------------------

    def definitions(self) -> list[dict[str, Any]]:
        def schema(props: dict, required: list[str]) -> dict:
            return {"type": "object", "properties": props, "required": required,
                    "additionalProperties": False}

        id_prop = {"type": "string", "description": "ID объекта, например example.app_system.hotel_booking"}
        section_prop = {"type": "string", "description": "Раздел, например seaf.company.systems"}
        return [
            {"name": "list_sections", "title": "Разделы модели", "handler": self.list_sections,
             "description": "Когда вызывать: в начале работы или когда неизвестно, в каком разделе искать "
                            "данные. Возвращает разделы seaf.company.* с числом объектов, названием, "
                            "описанием, модулем и частью (I–VI для бизнес-модуля). "
                            "Дальше: inspect_sections (структура и образцы нескольких разделов) или "
                            "describe_section (один раздел без образцов).",
             "inputSchema": schema({}, [])},
            {"name": "describe_section", "title": "Структура раздела", "handler": self.describe_section,
             "description": "Когда вызывать: нужна структура ОДНОГО раздела без образцов — атрибуты с "
                            "частотой, исходящие/входящие поля-связи, примеры ID. Также возвращает название, "
                            "описание, модуль и часть (I–VI для бизнес-модуля). Для образцов данных и "
                            "нескольких разделов сразу используйте inspect_sections. "
                            "Дальше: list_entities (выборка по фильтрам) или describe_query_result "
                            "(разведка перед JSONata).",
             "inputSchema": schema({"section": section_prop}, ["section"])},
            {"name": "get_entity", "title": "Объект по ID", "handler": self.get_entity,
             "description": "Когда вызывать: известен точный ID объекта (например example.app_system.hotel_booking). "
                            "Возвращает раздел и атрибуты объекта (массив, если ID в нескольких разделах). "
                            "Для metrics, options, effect_calcs и measurement_plans: entity без versions, "
                            "versions_available, latest (наибольший номер) и version_data для latest или "
                            "указанного номера. Без версий latest=null и нет version_data; неизвестный номер даёт "
                            "ошибку и versions_available. "
                            "version='all' возвращает полный entity; в остальных разделах version игнорируется. "
                            "При наличии версионных пар добавляет version_refs с названиями целей и exists. "
                            "ID неизвестен — сначала find_entities. Дальше: get_relations для всех связей объекта.",
             "inputSchema": schema({"id": id_prop, "version": {
                 "anyOf": [{"type": "integer"}, {"type": "string", "enum": ["all"]}],
                 "description": "Номер версии или 'all' для полного объекта; по умолчанию последняя версия.",
             }}, ["id"])},
            {"name": "get_document", "title": "Текст документа", "handler": self.get_document,
             "description": "Когда вызывать: нужен текст документа модели — ADR, концептуальной или детальной "
                            "архитектуры, другого артефакта из seaf.company.artefacts. Возвращает название, "
                            "статус, версию и исходный текст файла из поля template. Вставки вида "
                            "![...](@entity/...) портал строит из модели: их данные отдаёт get_entity. "
                            "ID неизвестен — сначала list_entities по разделу seaf.company.artefacts. "
                            "Дальше: get_entity (поля и ссылки документа) или get_relations (его связи).",
             "inputSchema": schema({"id": {"type": "string", "description": "ID документа, например example.adr.adr_0001"}},
                                   ["id"])},
            {"name": "find_entities", "title": "Поиск объектов", "handler": self.find_entities,
             "description": "Когда вызывать: известно только примерное название объекта (система, сервис, "
                            "человек) — поиск по подстроке в ID/title/description всех разделов (или одного). "
                            "Возвращает total и items {section, id, title}. Когда раздел и условия по полям "
                            "известны точно, эффективнее list_entities. Дальше: get_entity или get_relations "
                            "по найденному id.",
             "inputSchema": schema({
                 "text": {"type": "string", "description": "Подстрока для поиска"},
                 "section": {**section_prop, "description": "Ограничить поиск разделом (опционально)"},
                 "limit": {"type": "integer", "description": "Макс. число результатов (1-200, по умолчанию 20)"},
             }, ["text"])},
            {"name": "list_entities", "title": "Объекты раздела", "handler": self.list_entities,
             "description": "Когда вызывать: нужны объекты раздела с точными фильтрами по полям "
                            "(eq/ne/contains/missing/exists) и пагинацией — выполняется на портале. "
                            "Пример: системы без стейкхолдеров — where=[{field:'stakeholders',op:'missing'}]. "
                            "Поля через точку (stakeholders.name); для массивов eq/contains срабатывает на "
                            "любой элемент; булевы — 'true'/'false'. Не знаете раздел — list_sections; ищете "
                            "по примерному названию — find_entities. Возвращает {section,total,offset,items}. "
                            "Дальше: get_entity по id из items.",
             "inputSchema": schema({
                 "section": section_prop,
                 "where": {"type": "array", "description": "Условия (AND)", "items": {
                     "type": "object", "additionalProperties": False, "required": ["field"],
                     "properties": {
                         "field": {"type": "string"},
                         "op": {"type": "string", "enum": ["eq", "ne", "contains", "missing", "exists"],
                                "description": "по умолчанию eq"},
                         "value": {"type": "string"}}}},
                 "fields": {"type": "array", "items": {"type": "string"},
                            "description": "Возвращаемые поля (по умолчанию title)"},
                 "limit": {"type": "integer", "description": "1-500, по умолчанию 50"},
                 "offset": {"type": "integer"},
             }, ["section"])},
            {"name": "get_relations", "title": "Связи объекта", "handler": self.get_relations,
             "description": "Когда вызывать: нужны связи объекта — outgoing (на что он ссылается) и incoming "
                            "(кто ссылается на него: подсистемы — incoming is_part_of, компоненты — incoming "
                            "realizes_system, таблицы — incoming system). Возвращает группы по полю с count, "
                            "до limit элементов с title и, если есть, refs с версиями и ID строк. "
                            "У исходящих связей target_section — раздел цели, ambiguous — несколько "
                            "совпадений; у входящих target_section указан, если ID есть в нескольких разделах. "
                            "У крупных объектов сужайте direction/field. "
                            "Дальше: get_entity на связанном id.",
             "inputSchema": schema({
                 "id": id_prop,
                 "direction": {"type": "string", "enum": ["in", "out", "both"], "description": "по умолчанию both"},
                 "field": {"type": "string", "description": "Только связи по этому полю, например is_part_of"},
                 "limit": {"type": "integer", "description": "Элементов на группу (по умолчанию 20)"},
             }, ["id"])},
            {"name": "metamodel_guide", "title": "Справочник SEAF", "handler": self.metamodel_guide,
             "description": "Когда вызывать: нужны понятия метамодели SEAF, смысл отношений и проверенные "
                            "приёмы JSONata (чек-лист, паттерны, ловушки). Возвращает текст справочника. "
                            "Дальше: list_sections.",
              "inputSchema": schema({}, [])},
            {"name": "find_relation_paths", "title": "Пути связей разделов", "handler": self.find_relation_paths,
             "description": "Когда вызывать: нужен маршрут для JOIN по схеме между двумя разделами. "
                            "Возвращает до 10 маршрутов (по умолчанию кратчайших, до 5 шагов). Шаг: "
                            "from_section, field, to_section, direction (out/in), versioned=true для "
                            "версионной пары; JOIN не выполняется. С бизнес-модулем хаб-поля по умолчанию "
                            "исключены (см. excluded_generic_fields: targets — число разделов-целей). "
                            "Для длинного маршрута задайте оба параметра: all_lengths=true и via_sections "
                            "с нужными промежуточными разделами. Без via_sections на полной схеме лимит "
                            "MAX_PATHS достигается уже на 10 маршрутах по 3 перехода (truncated=true). "
                            "Пример: start_section=seaf.company.systems, end_section=seaf.company.change.goals, "
                            "max_steps=8, all_lengths=true, via_sections=[seaf.company.business.product_capabilities, "
                            "seaf.company.business.capabilities, seaf.company.business.value_stages, "
                            "seaf.company.business.metrics, seaf.company.business.targets]. "
                            "Дальше: find_jsonata_examples (группа relations) для JOIN; для трассы по объектам "
                            "на дату и с охватом — answer_business_question(14).",
             "inputSchema": schema({
                 "start_section": {"type": "string",
                                   "description": "Начальный раздел, например seaf.company.people"},
                 "end_section": {"type": "string",
                                 "description": "Конечный раздел, например seaf.company.ba.products"},
                 "via_sections": {"type": "array", "items": {"type": "string"},
                                  "description": "Разрешённые промежуточные разделы, не порядок обхода; "
                                                 "пустой список не ограничивает поиск"},
                 # Check bounds in the handler so the MCP response includes the actionable hint.
                 "max_steps": {"type": "integer", "default": MAX_STEPS,
                               "description": f"Максимум переходов в маршруте: от 1 до {MAX_ALLOWED_STEPS}"},
                 "all_lengths": {"type": "boolean", "default": False,
                                 "description": "Возвращать простые маршруты по возрастанию длины, "
                                                "а не только кратчайшие"},
                 "include_generic": {"type": "boolean", "default": False,
                                     "description": "Не отсеивать связи через хаб-поля бизнес-модуля"},
             }, ["start_section", "end_section"])},
            {"name": "find_jsonata_examples", "title": "Примеры JSONata", "handler": self.find_jsonata_examples,
             "description": "Когда вызывать: перед написанием JSONata — взять проверенный пример похожего "
                            "запроса (keyword-поиск по вопросу, группе, разделам и тексту выражения; "
                            "русские словоформы совпадают по префиксу). Возвращает до limit (по умолчанию 5) "
                            "примеров {id, question, sections, expression, explanation}; записи с "
                            "template=true требуют подстановки реального ID. При настроенном "
                            "SEAF_METAMODEL_PATH после проверенных примеров идут фрагменты YAML "
                            "метамодели с пометкой файла. Дальше: seaf_jsonata_query "
                            "с адаптированным выражением.",
             "inputSchema": schema({
                 "queries": {"type": "array", "items": {"type": "string"},
                             "description": "Ключевые слова, например [\"системы\", \"стейкхолдеры\"] "
                                            "или [\"seaf.company.people\"]"},
                 "limit": {"type": "integer", "description": "Примеров в выдаче, 1-10 (по умолчанию 5)"},
             }, ["queries"])},
            {"name": "get_dataset", "title": "Датасет целиком", "handler": self.get_dataset,
             "description": "Когда вызывать: нужен именованный датасет представлений ЦЕЛИКОМ (только "
                            "seaf.company.ds.*, например seaf.company.ds.people: записи людей с полями "
                            "title/ФИО, role, department и техническими __id__/__link_to_card__). "
                            "Возвращает объект объектов (ключ — ID записи). Для выборок по датасету и "
                            "служебных seaf.ds.* — query_dataset. Дальше: query_dataset с фильтром.",
             "inputSchema": schema({
                 "dataset_id": {"type": "string",
                                "description": "ID датасета, например seaf.company.ds.people"},
                 "params": {"type": "object",
                            "description": "Параметры датасета (опционально, передаются как есть)"},
             }, ["dataset_id"])},
            {"name": "query_dataset", "title": "Запрос к датасету", "handler": self.query_dataset,
             "description": "Когда вызывать: нужна выборка JSONata поверх именованного датасета (корневой "
                            "$ — данные датасета; для манифеста модели — seaf_jsonata_query). origin — ID "
                            "датасета или {алиас: dataset_id} (тогда $ — мапа, датасет как $.\"алиас\"); "
                            "source оборачивается в (...) автоматически. Возвращает результат выражения; "
                            "доступны любые датасеты, включая seaf.ds.* — сужайте выборку: ответ считается "
                            "на портале целиком. Дальше: seaf_jsonata_query, если данных нет в датасете.",
             "inputSchema": schema({
                 "origin": {"type": ["string", "object"],
                            "description": "ID датасета или {алиас: dataset_id}"},
                 "source": {"type": "string", "description": "Выражение JSONata над датасетом"},
                 "params": {"type": "object",
                            "description": "Параметры датасета (опционально, передаются как есть)"},
             }, ["origin", "source"])},
            {"name": "describe_query_result", "title": "Описание результата запроса", "handler": self.describe_query_result,
             "description": "Когда вызывать: ПЕРЕД seaf_jsonata_query, когда не уверены в форме результата "
                            "запроса. Возвращает тип (array/object/scalar/missing), count по всему "
                            "результату, поля с покрытием present_in k/n по первым 100 элементам и до 3 "
                            "примеров (≤1500 символов каждый); схема строится по выборке — это разведка, "
                            "а не полная схема. Терминальные агрегаты ($count, $sum) — скаляр в value. "
                            "Дальше: seaf_jsonata_query с уточнённым запросом.",
             "inputSchema": schema({
                 "query": {"type": "string", "description": "Выражение JSONata (корневой $ — манифест)"},
                 "query_goal": {"type": "string",
                                "description": "Зачем нужен запрос (опционально, для контекста)"},
             }, ["query"])},
            {"name": "answer_business_question", "title": "Ответ на бизнес-вопрос",
             "handler": self.answer_business_question,
             "description": "Когда вызывать: нужен проверенный ответ об изменении, его вариантах, эффекте, "
                            "рисках или трассе системы к цели на дату. Возвращает {question, title, answer, unknown}; "
                            "для 'all' — массив ответов, ошибок или пропусков отдельных вопросов. "
                            "Если ответ сокращён (omitted), вызовите соответствующий вопрос отдельно. "
                            "Если и он не помещается, ответ подскажет увеличить MAX_RESPONSE_CHARS. "
                            "Дальше: get_entity или get_relations по ID из ответа.",
             "inputSchema": schema({
                 "question": {"anyOf": [{"type": "integer", "minimum": 1, "maximum": 14},
                                        {"type": "string", "enum": ["all"]}],
                              "description": "Номер вопроса или 'all': " + "; ".join(
                                  f"{row['question']} — {row['title']}" for row in _business_question_specs().values())},
                 "change": {**id_prop, "description": "ID изменения, обязателен для вопросов 1–13 и 'all'."},
                 "system": {**id_prop, "description": "ID системы в seaf.company.systems, обязателен для 14."},
                 "date": {"anyOf": [{"type": "string"}, {"type": "integer", "minimum": 1000, "maximum": 9999}],
                          "description": "Дата среза: YYYY, YYYYQN, YYYY.MM.DD, YYYY.MM.DD HH:MM:SS. "
                                         "Обязательна для 14; для 13 по умолчанию берётся дата правил портала. "
                                         "В режиме 'all' вопрос 14 выполняется только с system и date."},
             }, ["question"])},
            {"name": "list_problems", "title": "Проблемы валидации", "handler": self.list_problems,
             "description": "Когда вызывать: нужны проблемы, найденные валидаторами портала, в том числе "
                            "без бизнес-модуля. Возвращает summary по валидаторам и total после фильтров, "
                            "но до limit, а также items с деталями и расшифровкой известных бизнес-правил. "
                            "При нехватке места для деталей items_truncated=true, счётчики не меняются. "
                            "coverage показывает наличие бизнес-валидаторов, а не выполнение правил. "
                            "total: 0 означает только отсутствие проблем по фильтру, а не что модель проверена: "
                            "правила могут быть отключены, а пробелы — приняты. "
                            "Дальше: get_entity по object_id или get_seaf_core_api_core_storage_problems "
                            "для сырого ответа портала.",
             "inputSchema": schema({
                 "group": {"type": "string", "description": f"Префикс ID валидатора, например {BUSINESS_VALIDATOR_GROUP}"},
                 "rule_id": {"type": "string", "description": "Точный ID правила, например R-06 или schema"},
                 "object_id": id_prop,
                 "mode": {"type": "string", "enum": list(PROBLEM_MODES), "description": "Режим проблемы"},
                 "include_empty": {"type": "boolean", "default": False,
                                   "description": "Включать валидаторы без совпадений после фильтров"},
                 "limit": {"type": "integer", "minimum": 0, "default": DEFAULT_PROBLEM_LIMIT,
                           "description": "Макс. число items; 0 — только счётчики"},
             }, [])},
            {"name": "inspect_sections", "title": "Обзор разделов", "handler": self.inspect_sections,
             "description": "Когда вызывать: нужны структура И образцы сразу 1-5 разделов, например перед "
                            "запросом со связями между типами. Возвращает по каждому разделу count, "
                            "атрибуты, поля-связи и до sample_limit (1-3, по умолчанию 2) ограниченных "
                            "образцов; раздел целиком не выгружается. Для одного раздела без образцов "
                             "достаточно describe_section. Дальше: seaf_jsonata_query со связывающим запросом. "
                             "При включённом API_MIN_INTERVAL_SECONDS время ответа растёт пропорционально числу разделов.",
             "inputSchema": schema({
                 "sections": {"type": "array", "items": {"type": "string"},
                              "description": "Разделы (1-5), например [\"seaf.company.systems\"]"},
                 "sample_limit": {"type": "integer",
                                  "description": "Образцов на раздел, 1-3 (по умолчанию 2)"},
             }, ["sections"])},
        ]


def _validate_dataset_id(dataset_id: Any) -> str | None:
    if (not isinstance(dataset_id, str) or len(dataset_id) > DATASET_ID_MAX_LEN
            or not DATASET_ID_RE.fullmatch(dataset_id)):
        return (f"Invalid dataset id '{str(dataset_id)[:50]}': expected [A-Za-z0-9][A-Za-z0-9._-]*, "
                f"up to {DATASET_ID_MAX_LEN} chars.")
    return None


def _validate_origin(origin: Any) -> str | None:
    """origin: dataset id string or a non-empty {alias: dataset_id} map."""
    if isinstance(origin, str):
        return _validate_dataset_id(origin)
    if isinstance(origin, dict):
        if not origin:
            return "Invalid origin: the alias map must not be empty."
        for alias, dataset_id in origin.items():
            if not DATASET_ALIAS_RE.fullmatch(str(alias)):
                return (f"Invalid alias '{alias}': expected a JSONata identifier "
                        "[A-Za-z_][A-Za-z0-9_]*.")
            error = _validate_dataset_id(dataset_id)
            if error:
                return f"Alias '{alias}': {error}"
        return None
    return "Invalid origin: expected a dataset id string or an object {alias: dataset_id}."


_WALK_FN = """$walk := function($obj, $path) {(
  $count($path) = 0 ? (
    $type($obj) = "array" ? $reduce($map($obj, function($i){$walk($i, [])}), function($a,$b){$append($a,$b)}, []) : [$obj]
  ) : (
    $type($obj) = "array" ? $reduce($map($obj, function($i){$walk($i, $path)}), function($a,$b){$append($a,$b)}, []) : (
      $type($obj) = "object" ? (
        $seg := $path[0];
        $rest := $count($path) > 1 ? $path[[1..($count($path)-1)]] : [];
        $exists($lookup($obj, $seg)) ? $walk($lookup($obj, $seg), $rest)
        : $reduce($map($keys($obj), function($k){(
            $vv := $lookup($obj, $k);
            $type($vv) = "object" ? $walk($vv, $path) : []
        )}), function($a,$b){$append($a,$b)}, [])
      ) : []
    )
  )
)}"""

_CLEAN_FN = """$clean := function($vs) { $filter($vs, function($x){(
  $t := $type($x);
  $t = "array" ? $count($x) > 0 : ($t = "object" ? $count($keys($x)) > 0 : ($x != null and $x != ""))
)}) }"""


def build_list_entities_query(section: str, where: list[dict], fields: list[str],
                              offset: int, limit: int, obj_expr: str | None = None) -> str:
    """Server-side filter/projection/pagination query.

    obj_expr: JSONata expression for the section object; default $lookup($, section).
    Values and names are embedded as JSON literals only (lit()).
    Documented divergences from the previous client-side filtering:
    booleans compare as "true"/"false" (not "True"/"False"), floats as "5" (not "5.0"),
    contains on non-strings uses compact JSON ($string, no spaces).
    """
    conds, decls = [], []
    for i, c in enumerate(where):
        if not isinstance(c, dict) or "field" not in c:
            raise ValueError(f"Invalid condition: {c!r}")
        op = c.get("op", "eq")
        decls.append(f'$vs{i} := $clean($walk($v, {lit(str(c["field"]).split("."))}))')
        if op == "missing":
            conds.append(f'$count($vs{i}) = 0')
        elif op == "exists":
            conds.append(f'$count($vs{i}) > 0')
        elif op in ("eq", "ne"):
            cmp_ = f'$count($filter($vs{i}, function($x){{$string($x) = {lit(c.get("value"))}}}))'
            conds.append(f'{cmp_} {"= 0" if op == "ne" else "> 0"}')
        elif op == "contains":
            cmp_ = (f'$count($filter($vs{i}, function($x)'
                    f'{{$contains($lowercase($string($x)), {lit(str(c.get("value")).lower())})}}))')
            conds.append(f'{cmp_} > 0')
        else:
            raise ValueError(f"Unknown op: {op}")
    where_expr = " and ".join(f'({c})' for c in conds) if conds else "true"
    proj = ", ".join(
        f'{lit(f)}: ($f{i} := $walk($v, {lit(f.split("."))}); '
        f'$count($f{i}) = 0 ? null : ($count($f{i}) = 1 ? $f{i}[0] : $f{i}))'
        for i, f in enumerate(fields))
    return (
        f'($o := {obj_expr or f"$lookup($,{lit(section)})"}; '
        f'{_WALK_FN}; {_CLEAN_FN}; '
        f'$exists($o) ? ('
        f'$ks := $keys($o); '
        f'$matched := $filter($ks, function($k){{('
        f'$v := $lookup($o, $k); '
        f'{"; ".join(decls)}{"; " if decls else ""}{where_expr}'
        f')}}); '
        f'$page := $matched[[{offset}..{offset + limit - 1}]]; '
        f'{{"section": {lit(section)}, "total": $count($matched), "offset": {offset}, '
        f'"items": [$map($page, function($k){{('
        f'$v := $lookup($o, $k); '
        f'{{"id": $k{", " + proj if proj else ""}}}'
        f')}})]}}'
        f') : {{"error": "Section " & {lit(chr(39) + section + chr(39))} & " not found. Use list_sections."}})'
    )


def _shrink(obj: Any, budget: int) -> Any:
    """Cap a sample object: long strings, arrays and nested maps are cut with a
    mark; if the JSON form still exceeds budget, hard-cut the serialized text."""
    shrunk = _shrink_value(obj, depth=0)
    text = json.dumps(shrunk, ensure_ascii=False)
    if len(text) > budget:
        return text[:budget] + f"…[cut: sample exceeded {budget} chars]"
    return shrunk


def _shrink_value(value: Any, depth: int) -> Any:
    if isinstance(value, str):
        return value if len(value) <= 300 else value[:300] + f"…[cut {len(value) - 300} chars]"
    if isinstance(value, list):
        items = [_shrink_value(v, depth + 1) for v in value[:5]]
        if len(value) > 5:
            items.append(f"…(+{len(value) - 5} more)")
        return items
    if isinstance(value, dict):
        keys = list(value)[:12]
        out = {k: _shrink_value(value[k], depth + 1) for k in keys}
        if len(value) > 12:
            out["…"] = f"+{len(value) - 12} more keys"
        return out
    return value


def _match(entity: Any, cond: dict) -> bool:
    vals = [v for v in values_at(entity, str(cond.get("field", "")).split(".")) if v not in (None, "", [], {})]
    op = cond.get("op", "eq")
    target = cond.get("value")
    if op == "missing":
        return not vals
    if op == "exists":
        return bool(vals)
    if op == "eq":
        return any(str(v) == str(target) for v in vals)
    if op == "ne":
        return all(str(v) != str(target) for v in vals)
    if op == "contains":
        t = str(target).lower()
        return any(t in (v if isinstance(v, str) else json.dumps(v, ensure_ascii=False)).lower() for v in vals)
    raise ValueError(f"Unknown op: {op}")


def _as_list(value: Any) -> list:
    """JSONata returns a single item instead of a one-element array."""
    if value is None:
        return []
    return value if isinstance(value, list) else [value]


def _describe_fields(rels: Iterable[Relation], target_key: str | None = None) -> list[dict]:
    """Project relation fields without exposing schema traversal metadata."""
    fields: dict[tuple, dict] = {}
    for rel in rels:
        name = rel["field"]
        if target_key:
            target = rel["target"]
            field = fields.setdefault((name, target), {"field": name, target_key: target})
        else:
            field = fields.setdefault((name,), {"field": name})
        if rel.get("versioned"):
            field["versioned"] = True
    return list(fields.values())


def _group(links: list[dict], keys: tuple[str, ...]) -> list[dict]:
    """Group by field and section, merging distinct occurrences for the same ID."""
    groups: dict[tuple, dict[str, dict]] = {}
    for link in links:
        group = groups.setdefault(tuple(link[key] for key in keys), {})
        item = group.setdefault(link["id"], {"id": link["id"], "title": link["title"], "refs": []})
        if link.get("ambiguous"):
            item["ambiguous"] = True
        if link["ref"] not in item["refs"]:
            item["refs"].append(link["ref"])
    result = []
    for key, group in groups.items():
        items = list(group.values())
        for item in items:
            if not any(item["refs"]):
                del item["refs"]
        result.append({**dict(zip(keys, key)), "items": items})
    return result

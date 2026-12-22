"""Filter portal validation problems and enrich them with business rule metadata."""

import json
from functools import lru_cache
from importlib import resources
from typing import Any

BUSINESS_VALIDATOR_GROUP = "seaf.metamodel.business"
BUSINESS_VALIDATOR_PREFIX = BUSINESS_VALIDATOR_GROUP + "."
PROBLEM_MODES = ("Пробел", "Условие допуска", "Нарушение")
DEFAULT_PROBLEM_LIMIT = 50
WARMUP_HINT = "портал, возможно, ещё прогревается: повторите через несколько минут"


@lru_cache(maxsize=1)
def load_business_rules() -> dict[str, dict[str, str]]:
    data = resources.files("seaf_mcp").joinpath("data/business_rules.json").read_text("utf-8")
    return {rule["validator_id"]: rule for rule in json.loads(data)}


def group_includes_business(group: str) -> bool:
    return BUSINESS_VALIDATOR_PREFIX.startswith(group) or group.startswith(BUSINESS_VALIDATOR_PREFIX)


def build_problem_report(rows: list[dict[str, Any]], args: dict, *, group: str, limit: int,
                         business_module: bool) -> dict:
    rules = load_business_rules()
    filters = {key: args[key] for key in ("rule_id", "object_id", "mode") if key in args}
    summary, items = [], []
    total = 0
    for row in rows:
        validator = row["id"]
        if validator == BUSINESS_VALIDATOR_GROUP or not validator.startswith(group):
            continue
        rule = rules.get(validator)
        count = 0
        for item in row["items"]:
            if not all(item.get(key) == value for key, value in filters.items()):
                continue
            count += 1
            if len(items) < limit:
                entry = {**item, "validator": validator}
                if rule is not None:
                    entry["rule"] = dict(rule)
                items.append(entry)
        if count or args.get("include_empty", False):
            summary.append({"validator": validator, "title": row["title"], "count": count})
        total += count

    report = {"summary": summary, "items": items, "total": total}
    if business_module:
        # Coverage is independent of filters, empty items and limit.
        portal_ids = {row["id"] for row in rows}
        missing = sorted(rules.keys() - portal_ids)
        report["coverage"] = {"expected": len(rules), "present": len(rules) - len(missing), "missing": missing}
        if missing:
            # Full IDs are already in coverage.missing; avoid repeating the
            # common prefix in the note, especially during warmup.
            names = ", ".join(validator.removeprefix(BUSINESS_VALIDATOR_PREFIX) for validator in missing)
            note = f"Нет бизнес-валидаторов: {names}."
            if not any(validator.startswith(BUSINESS_VALIDATOR_PREFIX) for validator in portal_ids):
                note = f"{WARMUP_HINT}. {note}"
            report["note"] = note
    return report


def format_problem_report(report: dict, max_chars: int, text: str) -> str:
    """Keep JSON and pre-limit counts intact when problem details exceed the output cap."""
    if max_chars <= 0 or len(text) <= max_chars:
        return text

    def compact(value: Any) -> str:
        return json.dumps(value, ensure_ascii=False, separators=(",", ":"))

    text = compact(report)
    if len(text) <= max_chars:
        return text

    trimmed = {**report, "items": [], "items_truncated": True}
    used = len(compact(trimmed))
    if used > max_chars:
        # At unusually small caps or with very many validators, even the
        # summary may not fit. Do not silently drop validator counts.
        return compact({"error": "Сводка валидаторов не помещается в лимит ответа.",
                        "total": report["total"],
                        "hint": "Запросите сводки по более узким префиксам group с limit=0 "
                                "или увеличьте MAX_RESPONSE_CHARS (0 — без лимита)."})
    for item in report["items"]:
        used += len(compact(item)) + bool(trimmed["items"])
        if used > max_chars:
            break
        trimmed["items"].append(item)
    return compact(trimmed)

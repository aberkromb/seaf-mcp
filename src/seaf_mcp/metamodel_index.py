"""Index of JSONata examples from a local SEAF metamodel repository.

Enabled when SEAF_METAMODEL_PATH points at the repo; without it
find_jsonata_examples keeps working on the built-in cookbook (016).

Safety: only *.yaml inside the configured directory is read via
yaml.safe_load; symlinks escaping the directory are not followed; foreign
(kadzo.*, seaf.company.ds.kadzo) and __dev__ modules are excluded; file
count and size are capped. Validation fixtures are not indexed, and the
business package has a lower expression length limit. One bad file never
breaks the whole index.
The index is cached and rebuilt when file mtimes change.
"""

import json
import logging
import os
import re
from pathlib import PurePath

import yaml

logger = logging.getLogger(__name__)

SECTION_RE = re.compile(r"seaf\.company\.[a-z0-9_]+(?:\.[a-z0-9_]+)*")

BUSINESS_PACKAGE = "seaf-company-business"
BUSINESS_MAX_EXPRESSION_CHARS = 5_000

DEFAULT_EXCLUDED_DIRS = ("__dev__",)
DEFAULT_EXCLUDED_ID_PREFIXES = (
    "kadzo.", "seaf.company.ds.kadzo",
    "eco_facades.", "docs.kadzo.", "to_kadzo",  # фасады/экспорт чужого модуля
)


class MetamodelIndex:
    def __init__(self, path: str, max_files: int = 2000,
                 max_file_bytes: int = 1_000_000,
                 max_expression_chars: int = 10_000,
                 excluded_dirs: tuple = DEFAULT_EXCLUDED_DIRS,
                 excluded_id_prefixes: tuple = DEFAULT_EXCLUDED_ID_PREFIXES):
        self.path = path
        self.max_files = max_files
        self.max_file_bytes = max_file_bytes
        self.max_expression_chars = max_expression_chars
        self.excluded_dirs = frozenset(excluded_dirs)
        self.excluded_id_prefixes = tuple(excluded_id_prefixes)
        self._fingerprint = None
        self._entries: list[dict] = []
        self.skipped_files = 0

    @property
    def available(self) -> bool:
        return bool(self.path) and os.path.isdir(self.path)

    def entries(self) -> list[dict]:
        """Cached entries; rebuilt when any file mtime changes."""
        if not self.available:
            return []
        fingerprint = self._scan_files()
        if fingerprint != self._fingerprint:
            self._entries = self._extract(fingerprint)
            self._fingerprint = fingerprint
            logger.info(f"Metamodel index rebuilt: {len(self._entries)} examples "
                        f"from {len(fingerprint)} files ({self.path})")
        return self._entries

    def _scan_files(self) -> tuple:
        """(relpath, mtime, is_business) for each candidate YAML, capped at max_files."""
        root = os.path.realpath(self.path)
        root_prefix = os.path.join(root, "")
        root_name = os.path.basename(root)
        # The configured path may point inside the business package.
        root_in_business = BUSINESS_PACKAGE in PurePath(root).parts
        found = []
        for dirpath, dirnames, filenames in os.walk(self.path, followlinks=False):
            parts = (root_name, *PurePath(os.path.relpath(dirpath, self.path)).parts)
            in_business = root_in_business or BUSINESS_PACKAGE in parts
            in_validations = parts[-1] == "validations"
            dirnames[:] = [d for d in dirnames
                           if d not in self.excluded_dirs
                           and not (in_validations and d == "fixtures")
                           and not os.path.islink(os.path.join(dirpath, d))]
            for name in filenames:
                if not name.endswith((".yaml", ".yml")):
                    continue
                full = os.path.join(dirpath, name)
                is_business = in_business
                if os.path.islink(full):
                    target = os.path.realpath(full)
                    if not target.startswith(root_prefix):
                        continue
                    target_dirs = PurePath(os.path.relpath(target, root)).parts[:-1]
                    if (self.excluded_dirs.intersection(target_dirs)
                            or ("validations", "fixtures") in zip((root_name, *target_dirs), target_dirs)):
                        continue
                    is_business = root_in_business or BUSINESS_PACKAGE in target_dirs
                try:
                    stat = os.stat(full)
                except OSError:
                    continue
                if stat.st_size > self.max_file_bytes:
                    continue
                found.append((os.path.relpath(full, self.path), stat.st_mtime_ns, is_business))
                if len(found) >= self.max_files:
                    return tuple(sorted(found))
        return tuple(sorted(found))

    def _extract(self, fingerprint: tuple) -> list[dict]:
        entries = []
        self.skipped_files = 0
        for relpath, _, is_business in fingerprint:
            full = os.path.join(self.path, relpath)
            expression_limit = self.max_expression_chars
            if is_business:
                expression_limit = min(expression_limit, BUSINESS_MAX_EXPRESSION_CHARS)
            file_entries = []
            try:
                with open(full, encoding="utf-8") as f:
                    data = yaml.safe_load(f)
                if isinstance(data, dict):
                    self._walk(data, relpath, [], file_entries, expression_limit, set())
            except (yaml.YAMLError, OSError, UnicodeDecodeError, RecursionError) as e:
                self.skipped_files += 1
                logger.warning(f"Skipping unreadable YAML {relpath}: {type(e).__name__}")
                continue
            entries.extend(file_entries)
        return entries

    def _excluded_id(self, text: str) -> bool:
        return any(text.startswith(p) for p in self.excluded_id_prefixes)

    def _walk(self, node, relpath: str, stack: list[str], entries: list[dict],
              expression_limit: int, ancestors: set[int]) -> None:
        # PyYAML can return cyclic containers through aliases. Only prune cycles,
        # not aliases reused in another branch with a different context.
        node_id = id(node)
        if node_id in ancestors:
            return
        if isinstance(node, dict):
            source = node.get("source")
            if isinstance(source, str) and source.strip():
                origin = node.get("origin")
                sections = SECTION_RE.findall(source)
                ids = ([str(origin)] if origin else []) + stack + sections
                if any(self._excluded_id(i) for i in ids):
                    return
                if len(source) <= expression_limit:
                    context = ".".join(stack[-2:]) if stack else relpath
                    title = node.get("title")
                    if origin is not None and not isinstance(origin, str):
                        # Keep valid alias maps; malformed YAML metadata must not break tool output.
                        try:
                            json.dumps(origin, allow_nan=False)
                        except (TypeError, ValueError, RecursionError):
                            origin = None
                    entries.append({
                        "id": f"yaml:{relpath}#{context}",
                        "question": str(title) if title else context,
                        "group": "metamodel",
                        "sections": sorted(set(sections)),
                        "expression": source.strip(),
                        "explanation": f"Из метамодели SEAF ({relpath}, {context}); "
                                       "может требовать $params — это фрагмент представления/датасета, "
                                       "адаптируйте под свой запрос",
                        "source_file": relpath,
                        "origin": origin,
                    })
            children = ((v, stack + [str(k)]) for k, v in node.items() if isinstance(v, (dict, list)))
        else:
            children = ((v, stack) for v in node if isinstance(v, (dict, list)))
        ancestors.add(node_id)
        for child, context_stack in children:
            self._walk(child, relpath, context_stack, entries, expression_limit, ancestors)
        ancestors.remove(node_id)

"""Input sanitizers (index patterns + Query DSL) and small formatting helpers."""

from __future__ import annotations

import re
from typing import Any

import orjson

# Keys blocked by the query sanitizer to keep `_search` calls strictly read-only and safe.
BLOCKED_QUERY_KEYS: frozenset[str] = frozenset(
    {
        "script",
        "script_fields",
        "runtime_mappings",
        "delete_by_query",
        "update_by_query",
    }
)

# Control characters stripped from strings (preserves tab \t, newline \n, carriage return \r).
_CONTROL_CHARS_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")

# Allowed index / wildcard characters (blocks path traversal and query-string injection).
_SAFE_INDEX_RE = re.compile(r"^[A-Za-z0-9._,*+-]+$")

# Strips trailing date suffixes on rolling indices, e.g. `rucio_replica-os-2026.12.18`.
_DATE_SUFFIX_RE = re.compile(r"[-_]\d{4}([._-]\d{2}){0,2}([-_].*)?$")

# Extracts tenant names from `.kibana_-313929023_dunetenant_1`.
_TENANT_INDEX_RE = re.compile(r"^\.kibana_-?\d+_([a-zA-Z0-9_-]+)_\d+$")


def human_bytes(num_bytes: int | float | None) -> str:
    """Format a byte count into a readable string like '12.40 GB'."""
    size = float(num_bytes or 0)
    for unit in ("B", "KB", "MB", "GB", "TB", "PB"):
        if abs(size) < 1024.0:
            return f"{size:.2f} {unit}" if unit != "B" else f"{int(size)} B"
        size /= 1024.0
    return f"{size:.2f} EB"


def index_family(index_name: str) -> str:
    """Collapse rolling date-stamped index names into a logical family name."""
    if index_name.startswith("."):
        return index_name
    return _DATE_SUFFIX_RE.sub("", index_name) or index_name


def tenant_from_kibana_index(index_name: str) -> str:
    """Extract a readable tenant name from a `.kibana*` index name."""
    match = _TENANT_INDEX_RE.match(index_name)
    return match.group(1) if match else index_name.lstrip(".")


def sanitize_index_name(index: str) -> str:
    """Validate an index name or wildcard pattern so it cannot escape the URL path."""
    cleaned = _CONTROL_CHARS_RE.sub("", str(index or "").strip())
    if not cleaned:
        raise ValueError("Index name cannot be empty.")
    if not _SAFE_INDEX_RE.fullmatch(cleaned) or ".." in cleaned:
        raise ValueError(f"Unsafe or invalid index pattern: {index!r}")
    return cleaned


def sanitize_query_json(
    payload: str | bytes | dict[str, Any],
    max_size: int = 100,
    max_depth: int = 20,
) -> dict[str, Any]:
    """
    Parse (with `orjson`) and sanitize an OpenSearch Query DSL JSON body.

    Enforces valid JSON objects, strips control chars, rejects blocked keys
    (e.g. inline Painless `script`), limits nesting depth, and clamps `size`.
    """
    if isinstance(payload, (str, bytes)):
        try:
            data = orjson.loads(payload)
        except orjson.JSONDecodeError as exc:
            raise ValueError(f"Invalid JSON query: {exc}") from exc
    elif isinstance(payload, dict):
        try:
            data = orjson.loads(orjson.dumps(payload))
        except (TypeError, orjson.JSONDecodeError) as exc:
            raise ValueError(f"Query payload is not valid JSON: {exc}") from exc
    else:
        raise ValueError("Query payload must be a JSON string or JSON object.")

    if not isinstance(data, dict):
        raise ValueError("OpenSearch query body must be a JSON object.")

    def _clean(node: Any, depth: int) -> Any:
        if depth > max_depth:
            raise ValueError(f"Query JSON exceeds max nesting depth of {max_depth}.")
        if isinstance(node, str):
            return _CONTROL_CHARS_RE.sub("", node)
        if isinstance(node, list):
            return [_clean(item, depth + 1) for item in node]
        if isinstance(node, dict):
            cleaned: dict[str, Any] = {}
            for raw_key, val in node.items():
                key = _CONTROL_CHARS_RE.sub("", str(raw_key))
                if key.lower() in BLOCKED_QUERY_KEYS:
                    raise ValueError(f"Blocked query key for read-only safety: {key!r}")
                cleaned[key] = _clean(val, depth + 1)
            return cleaned
        return node

    sanitized: dict[str, Any] = _clean(data, 0)
    if "size" in sanitized:
        sanitized["size"] = max(0, min(int(sanitized["size"]), max_size))
    return sanitized

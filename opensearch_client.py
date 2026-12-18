"""
Production-style read-only OpenSearch client built on industry-standard Python libraries:

  - opensearch-py:    Official OpenSearch client (connection pooling, TLS, auth, 3x retries)
  - pydantic-settings: Typed `.env` + environment variable loading with SecretStr masking
  - pydantic v2:      Strict input validation and typed response parsing
  - orjson:           Fast, strict RFC 8259 JSON parsing and serialization
"""

from __future__ import annotations

import re
from collections import defaultdict
from pathlib import Path
from typing import Any, Literal

import orjson
from opensearchpy import JSONSerializer, OpenSearch, SerializationError
from pydantic import AnyHttpUrl, BaseModel, ConfigDict, Field, SecretStr, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

# Transient HTTP codes retried automatically by opensearch-py's transport layer.
RETRYABLE_HTTP_CODES: tuple[int, ...] = (429, 500, 502, 503, 504)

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

# Allowed index name / wildcard characters (blocks path traversal and query-string injection).
_SAFE_INDEX_RE = re.compile(r"^[A-Za-z0-9._,*+-]+$")

# Matches trailing date suffixes on rolling indices, e.g.:
#   rucio_replica-os-2026.12.18               -> rucio_replica-os
#   declad-logs-np04-os-2026-12               -> declad-logs-np04-os
#   fts_monitoring_complete-2026.12.18-os-kafka -> fts_monitoring_complete
_DATE_SUFFIX_RE = re.compile(r"[-_]\d{4}([._-]\d{2}){0,2}([-_].*)?$")

# Extracts tenant name from OpenSearch Dashboards indices like ".kibana_-313929023_dunetenant_1".
_TENANT_INDEX_RE = re.compile(r"^\.kibana_-?\d+_([a-zA-Z0-9_-]+)_\d+$")

ENV_FILE = Path(__file__).resolve().parent / ".env"


# ---------------------------------------------------------------------------
# Configuration & JSON serialization (pydantic-settings + orjson)
# ---------------------------------------------------------------------------


class OpenSearchSettings(BaseSettings):
    """Typed OpenSearch credentials loaded from OS environment variables and `.env`."""

    model_config = SettingsConfigDict(
        env_file=ENV_FILE,
        env_file_encoding="utf-8",
        extra="ignore",
    )

    os_cluster: AnyHttpUrl = Field(description="Base HTTPS URL of the OpenSearch cluster.")
    os_user: str = Field(min_length=1, description="Read-only OpenSearch username.")
    os_pass: SecretStr = Field(description="Read-only OpenSearch password (masked in repr/logs).")

    @field_validator("os_pass")
    @classmethod
    def _non_empty_password(cls, value: SecretStr) -> SecretStr:
        if not value.get_secret_value():
            raise ValueError("OS_PASS cannot be empty.")
        return value


class OrjsonSerializer(JSONSerializer):
    """Drop-in opensearch-py serializer backed by `orjson` for fast, strict JSON I/O."""

    def loads(self, s: str | bytes) -> Any:
        try:
            return orjson.loads(s)
        except (orjson.JSONDecodeError, TypeError) as exc:
            raise SerializationError(s, exc) from exc

    def dumps(self, data: Any) -> str:
        if isinstance(data, str):
            return data
        try:
            return orjson.dumps(data, default=self.default).decode("utf-8")
        except (TypeError, ValueError) as exc:
            raise SerializationError(data, exc) from exc


# ---------------------------------------------------------------------------
# Input sanitization & typed OpenSearch response models (Pydantic v2)
# ---------------------------------------------------------------------------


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
    if match:
        return match.group(1)
    return index_name.lstrip(".")


def sanitize_index_name(index: str) -> str:
    """Validate an index name or wildcard pattern so it cannot escape the OpenSearch URL path."""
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

    Enforces:
      - Valid RFC 8259 JSON object (`dict`).
      - Strips ASCII control characters from all keys and string values.
      - Rejects blocked keys (e.g. inline Painless `script`, `delete_by_query`).
      - Enforces maximum JSON nesting depth.
      - Clamps top-level `size` to `[0, max_size]`.
    """
    if isinstance(payload, (str, bytes)):
        try:
            data = orjson.loads(payload)
        except orjson.JSONDecodeError as exc:
            raise ValueError(f"Invalid JSON query: {exc}") from exc
    elif isinstance(payload, dict):
        # Round-trip through orjson to guarantee strict JSON-serializable primitives.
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
        size = int(sanitized["size"])
        sanitized["size"] = max(0, min(size, max_size))

    return sanitized


class _ResolvedIndexItem(BaseModel):
    model_config = ConfigDict(extra="ignore")
    name: str
    aliases: list[str] = Field(default_factory=list)


class _ResolveIndexResponse(BaseModel):
    model_config = ConfigDict(extra="ignore")
    indices: list[_ResolvedIndexItem] = Field(default_factory=list)


class _DocsMetric(BaseModel):
    model_config = ConfigDict(extra="ignore")
    count: int = 0


class _StoreMetric(BaseModel):
    model_config = ConfigDict(extra="ignore")
    size_in_bytes: int = 0


class _ShardMetrics(BaseModel):
    model_config = ConfigDict(extra="ignore")
    docs: _DocsMetric = Field(default_factory=_DocsMetric)
    store: _StoreMetric = Field(default_factory=_StoreMetric)


class _IndexStatsEntry(BaseModel):
    model_config = ConfigDict(extra="ignore")
    primaries: _ShardMetrics = Field(default_factory=_ShardMetrics)
    total: _ShardMetrics = Field(default_factory=_ShardMetrics)


class _IndexStatsResponse(BaseModel):
    model_config = ConfigDict(extra="ignore")
    indices: dict[str, _IndexStatsEntry] = Field(default_factory=dict)


class _SumAgg(BaseModel):
    model_config = ConfigDict(extra="ignore")
    value: float = 0.0


class _IndexBucket(BaseModel):
    model_config = ConfigDict(extra="ignore")
    key: str
    doc_count: int = 0
    field_sum: _SumAgg = Field(default_factory=_SumAgg)


class _ByIndexAgg(BaseModel):
    model_config = ConfigDict(extra="ignore")
    buckets: list[_IndexBucket] = Field(default_factory=list)


class _IngestionAggs(BaseModel):
    model_config = ConfigDict(extra="ignore")
    by_index: _ByIndexAgg = Field(default_factory=_ByIndexAgg)


class _IngestionSearchResponse(BaseModel):
    model_config = ConfigDict(extra="ignore")
    took: int | None = None
    aggregations: _IngestionAggs = Field(default_factory=_IngestionAggs)


class _SavedObjectHit(BaseModel):
    model_config = ConfigDict(extra="ignore", populate_by_name=True)
    id: str = Field(default="", alias="_id")
    index: str = Field(default="", alias="_index")
    source: dict[str, Any] = Field(default_factory=dict, alias="_source")


class _HitsEnvelope(BaseModel):
    model_config = ConfigDict(extra="ignore")
    hits: list[_SavedObjectHit] = Field(default_factory=list)


class _SavedObjectsResponse(BaseModel):
    model_config = ConfigDict(extra="ignore")
    hits: _HitsEnvelope = Field(default_factory=_HitsEnvelope)


# ---------------------------------------------------------------------------
# High-level read-only OpenSearch client wrapping `opensearch-py`
# ---------------------------------------------------------------------------


class OpenSearchClient:
    """
    Read-only OpenSearch client backed by `opensearch-py`, Pydantic v2, and `orjson`.

    Delegates HTTP connection pooling, TLS verification, Basic Auth, and automatic
    retries on transient failures (429, 5xx, timeouts) to `opensearch-py`.
    """

    def __init__(
        self,
        settings: OpenSearchSettings | None = None,
        *,
        client: OpenSearch | None = None,
        timeout: int = 30,
        max_retries: int = 3,
    ) -> None:
        if client is not None:
            self.client = client
            self.user = settings.os_user if settings else "unknown"
            self.cluster = str(settings.os_cluster).rstrip("/") if settings else ""
            return

        cfg = settings or OpenSearchSettings()  # type: ignore[call-arg]
        self.cluster = str(cfg.os_cluster).rstrip("/")
        self.user = cfg.os_user
        self.client = OpenSearch(
            hosts=[self.cluster],
            http_auth=(cfg.os_user, cfg.os_pass.get_secret_value()),
            use_ssl=self.cluster.startswith("https://"),
            verify_certs=True,
            timeout=timeout,
            max_retries=max_retries,
            retry_on_timeout=True,
            retry_on_status=RETRYABLE_HTTP_CODES,
            serializer=OrjsonSerializer(),
            headers={"User-Agent": "os-ro-mcp/0.2"},
        )

    def get_auth_info(self) -> dict[str, Any]:
        """Return authenticated user roles and tenants from OpenSearch Security."""
        return self.client.transport.perform_request("GET", "/_plugins/_security/authinfo")

    def list_accessible_indices(
        self, pattern: str = "*", include_system: bool = False
    ) -> list[str]:
        """List concrete index names that the authenticated user can read."""
        safe_pattern = sanitize_index_name(pattern)
        raw = self.client.indices.resolve_index(name=safe_pattern)
        parsed = _ResolveIndexResponse.model_validate(raw)
        names = [item.name for item in parsed.indices]
        if not include_system:
            names = [n for n in names if not n.startswith(".")]
        return sorted(names)

    def get_index_stats(self) -> dict[str, _IndexStatsEntry]:
        """Fetch doc counts and store sizes for indices using a compact `filter_path`."""
        filter_path = (
            "indices.*.primaries.docs.count,"
            "indices.*.primaries.store.size_in_bytes,"
            "indices.*.total.store.size_in_bytes"
        )
        raw = self.client.indices.stats(
            metric=["store", "docs"],
            params={"level": "indices", "filter_path": filter_path},
        )
        return _IndexStatsResponse.model_validate(raw).indices

    def summarize_indices(
        self,
        pattern: str = "*",
        include_system: bool = False,
        detailed: bool = False,
    ) -> dict[str, Any]:
        """
        Summarize all indices accessible to this user, grouped by logical family.

        Intersects `/_resolve/index/{pattern}` (permission-scoped) with `/_stats`
        so we report accurate sizes strictly for indices this user can read.
        """
        accessible = self.list_accessible_indices(pattern=pattern, include_system=include_system)
        all_stats = self.get_index_stats()

        families: dict[str, dict[str, Any]] = defaultdict(
            lambda: {
                "index_count": 0,
                "docs": 0,
                "primary_bytes": 0,
                "total_bytes": 0,
                "earliest_index": None,
                "latest_index": None,
            }
        )
        details: list[dict[str, Any]] = []
        total_docs = 0
        total_primary_bytes = 0
        total_store_bytes = 0

        for name in accessible:
            st = all_stats.get(name, _IndexStatsEntry())
            docs = st.primaries.docs.count
            pri_b = st.primaries.store.size_in_bytes
            tot_b = st.total.store.size_in_bytes

            total_docs += docs
            total_primary_bytes += pri_b
            total_store_bytes += tot_b

            fam = families[index_family(name)]
            fam["index_count"] += 1
            fam["docs"] += docs
            fam["primary_bytes"] += pri_b
            fam["total_bytes"] += tot_b
            if fam["earliest_index"] is None:
                fam["earliest_index"] = name
            fam["latest_index"] = name

            if detailed:
                details.append(
                    {
                        "index": name,
                        "docs": docs,
                        "primary_size": human_bytes(pri_b),
                        "total_size": human_bytes(tot_b),
                        "primary_bytes": pri_b,
                    }
                )

        family_rows = [
            {
                "family": fam_name,
                "index_count": info["index_count"],
                "docs": info["docs"],
                "primary_size": human_bytes(info["primary_bytes"]),
                "total_size": human_bytes(info["total_bytes"]),
                "primary_bytes": info["primary_bytes"],
                "earliest_index": info["earliest_index"],
                "latest_index": info["latest_index"],
            }
            for fam_name, info in sorted(
                families.items(), key=lambda kv: -kv[1]["primary_bytes"]
            )
        ]

        result: dict[str, Any] = {
            "user": self.user,
            "pattern": pattern,
            "accessible_index_count": len(accessible),
            "family_count": len(family_rows),
            "totals": {
                "docs": total_docs,
                "primary_size": human_bytes(total_primary_bytes),
                "total_size_with_replicas": human_bytes(total_store_bytes),
                "primary_bytes": total_primary_bytes,
            },
            "families": family_rows,
        }
        if detailed:
            details.sort(key=lambda item: -item["primary_bytes"])
            result["indices"] = details[:200]
            if len(details) > 200:
                result["indices_truncated"] = (
                    f"Showing top 200 of {len(details)} indices by size."
                )
        return result

    def list_dashboards_and_visualizations(
        self,
        object_type: Literal["all", "dashboard", "visualization"] = "all",
        tenant: str | None = None,
        search: str | None = None,
        limit: int = 200,
    ) -> dict[str, Any]:
        """
        List IDs and titles of dashboards and visualizations from active `.kibana*` indices.

        Active OpenSearch Dashboards tenant indices carry aliases (retired migration indices
        like `.kibana_1..14` do not), so filtering to aliased indices avoids stale duplicates.
        """
        auth = self.get_auth_info()
        resolved = _ResolveIndexResponse.model_validate(
            self.client.indices.resolve_index(name=".kibana*")
        )
        active_kibana = [item.name for item in resolved.indices if item.aliases]
        target = ",".join(active_kibana) if active_kibana else ".kibana*"

        types = ["dashboard", "visualization"] if object_type == "all" else [object_type]
        query_body = sanitize_query_json(
            {
                "size": 2500,
                "query": {"terms": {"type": types}},
                "_source": [
                    "type",
                    "dashboard.title",
                    "dashboard.description",
                    "visualization.title",
                    "visualization.description",
                    "updated_at",
                ],
            },
            max_size=2500,
        )
        raw = self.client.search(index=target, body=query_body)
        parsed = _SavedObjectsResponse.model_validate(raw)

        tenant_filter = tenant.lower() if tenant else None
        search_filter = search.lower() if search else None

        tenant_counts: dict[str, dict[str, int]] = defaultdict(
            lambda: {"dashboard": 0, "visualization": 0}
        )
        items: list[dict[str, Any]] = []

        for hit in parsed.hits.hits:
            src = hit.source
            obj_type = str(src.get("type", ""))
            meta = src.get(obj_type) if isinstance(src.get(obj_type), dict) else {}
            title = str(meta.get("title", "(untitled)"))
            item_tenant = tenant_from_kibana_index(hit.index)

            if obj_type in ("dashboard", "visualization"):
                tenant_counts[item_tenant][obj_type] += 1

            if tenant_filter and tenant_filter not in item_tenant.lower():
                continue
            if search_filter and search_filter not in title.lower():
                continue

            items.append(
                {
                    "id": hit.id,
                    "type": obj_type,
                    "title": title,
                    "tenant": item_tenant,
                    "updated_at": src.get("updated_at"),
                }
            )

        items.sort(
            key=lambda x: (
                x["tenant"],
                0 if x["type"] == "dashboard" else 1,
                x["title"].lower(),
            )
        )
        capped_limit = max(1, min(int(limit), 1000))

        return {
            "user": self.user,
            "user_tenants": auth.get("tenants", {}),
            "counts_by_tenant": dict(sorted(tenant_counts.items())),
            "filters": {
                "object_type": object_type,
                "tenant": tenant or None,
                "search": search or None,
            },
            "total_matching": len(items),
            "returned": min(len(items), capped_limit),
            "items": items[:capped_limit],
        }

    def summarize_ingestion(
        self,
        start: str = "now-24h",
        end: str = "now",
        index_pattern: str = "*",
        time_field: str = "@timestamp",
        sum_field: str | None = None,
    ) -> dict[str, Any]:
        """
        Summarize documents (and estimated storage size) ingested over a time window.

        Optionally sums a numeric field (e.g. `bytes` or `file_size`) per index when `sum_field` is set.
        """
        safe_pattern = sanitize_index_name(index_pattern)
        target = "*,-.*" if safe_pattern == "*" else safe_pattern

        index_aggs: dict[str, Any] = {}
        if sum_field:
            index_aggs["field_sum"] = {"sum": {"field": sum_field}}

        query_body = sanitize_query_json(
            {
                "size": 0,
                "track_total_hits": True,
                "query": {"range": {time_field: {"gte": start, "lte": end}}},
                "aggs": {
                    "by_index": {
                        "terms": {"field": "_index", "size": 200},
                        **({"aggs": index_aggs} if index_aggs else {}),
                    }
                },
            }
        )
        raw = self.client.search(index=target, body=query_body)
        parsed = _IngestionSearchResponse.model_validate(raw)
        all_stats = self.get_index_stats()

        families: dict[str, dict[str, Any]] = defaultdict(
            lambda: {
                "docs_ingested": 0,
                "estimated_primary_bytes": 0,
                "active_indices": 0,
                "field_sum": 0.0,
            }
        )
        by_index: list[dict[str, Any]] = []
        total_docs = 0
        total_est_bytes = 0
        total_field_sum = 0.0

        for bucket in parsed.aggregations.by_index.buckets:
            idx = bucket.key
            docs_in_window = bucket.doc_count
            st = all_stats.get(idx, _IndexStatsEntry()).primaries
            idx_docs = st.docs.count
            idx_bytes = st.store.size_in_bytes

            est_bytes = int(docs_in_window * (idx_bytes / idx_docs)) if idx_docs > 0 else 0
            fsum = bucket.field_sum.value if sum_field else 0.0

            total_docs += docs_in_window
            total_est_bytes += est_bytes
            total_field_sum += fsum

            fam = families[index_family(idx)]
            fam["docs_ingested"] += docs_in_window
            fam["estimated_primary_bytes"] += est_bytes
            fam["active_indices"] += 1
            fam["field_sum"] += fsum

            row: dict[str, Any] = {
                "index": idx,
                "docs_ingested": docs_in_window,
                "estimated_primary_size": human_bytes(est_bytes),
                "estimated_primary_bytes": est_bytes,
            }
            if sum_field:
                row[f"sum_{sum_field}"] = fsum
            by_index.append(row)

        family_rows = []
        for fam_name, info in sorted(
            families.items(), key=lambda kv: -kv[1]["docs_ingested"]
        ):
            row = {
                "family": fam_name,
                "active_indices": info["active_indices"],
                "docs_ingested": info["docs_ingested"],
                "estimated_primary_size": human_bytes(info["estimated_primary_bytes"]),
                "estimated_primary_bytes": info["estimated_primary_bytes"],
            }
            if sum_field:
                row[f"sum_{sum_field}"] = info["field_sum"]
            family_rows.append(row)

        totals: dict[str, Any] = {
            "docs_ingested": total_docs,
            "estimated_primary_size": human_bytes(total_est_bytes),
            "estimated_primary_bytes": total_est_bytes,
        }
        if sum_field:
            totals[f"sum_{sum_field}"] = total_field_sum
            if any(tok in sum_field.lower() for tok in ("byte", "size")):
                totals[f"sum_{sum_field}_human"] = human_bytes(total_field_sum)

        return {
            "window": {
                "start": start,
                "end": end,
                "time_field": time_field,
                "index_pattern": index_pattern,
            },
            "took_ms": parsed.took,
            "totals": totals,
            "by_family": family_rows,
            "by_index": by_index[:30],
        }

    def list_anomaly_detectors(self, limit: int = 100) -> dict[str, Any]:
        """
        List configured OpenSearch Anomaly Detection detectors (read-only).

        Learning example of calling OpenSearch directly when `opensearch-py` has no
        typed helper for a plugin endpoint: `client.transport.perform_request(...)`
        sends the raw REST call while still reusing TLS, Basic Auth, `orjson`, and
        automatic 3x retries.
        """
        capped_limit = max(1, min(int(limit), 500))
        query_body = sanitize_query_json(
            {"size": capped_limit, "query": {"match_all": {}}},
            max_size=500,
        )
        raw = self.client.transport.perform_request(
            "POST",
            "/_plugins/_anomaly_detection/detectors/_search",
            body=query_body,
        )

        hits_block = raw.get("hits", {})
        total_raw = hits_block.get("total", 0)
        total = total_raw.get("value", 0) if isinstance(total_raw, dict) else int(total_raw)

        detectors = []
        for hit in hits_block.get("hits", []):
            src = hit.get("_source", {})
            detectors.append(
                {
                    "id": hit.get("_id"),
                    "name": src.get("name", "(unnamed)"),
                    "description": src.get("description", ""),
                    "indices": src.get("indices", []),
                    "time_field": src.get("time_field"),
                    "last_update_time": src.get("last_update_time"),
                }
            )

        return {
            "user": self.user,
            "total": total,
            "returned": len(detectors),
            "detectors": detectors,
        }

    def search(self, index: str, query_json: str | dict[str, Any]) -> dict[str, Any]:
        """Run a read-only, sanitized `_search` query against an accessible index pattern."""
        safe_index = sanitize_index_name(index)
        clean_body = sanitize_query_json(query_json, max_size=50)
        return self.client.search(index=safe_index, body=clean_body)

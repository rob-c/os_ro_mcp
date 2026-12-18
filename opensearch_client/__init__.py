"""
Read-only OpenSearch client package built on `opensearch-py`, Pydantic v2, and `orjson`.

Split into small, focused modules so each file is easy to read on its own:
  - config.py    -> `.env` / SecretStr settings + `orjson` serializer
  - sanitize.py  -> Query DSL & index-name sanitizers + formatting helpers
  - models.py    -> Pydantic v2 response schemas
  - indices.py   -> Accessible index resolution, stats, and family summaries
  - ingestion.py -> Time-window ingestion aggregation and sanitized `_search`
  - plugins.py   -> Security authinfo, `.kibana*` saved objects, Anomaly Detection
"""

from __future__ import annotations

from typing import Any, Literal

from opensearchpy import OpenSearch

from . import indices as _indices
from . import ingestion as _ingestion
from . import plugins as _plugins
from .config import ENV_FILE, RETRYABLE_HTTP_CODES, OpenSearchSettings, OrjsonSerializer
from .models import IndexStatsEntry
from .sanitize import (
    BLOCKED_QUERY_KEYS,
    human_bytes,
    index_family,
    sanitize_index_name,
    sanitize_query_json,
    tenant_from_kibana_index,
)

__all__ = [
    "BLOCKED_QUERY_KEYS",
    "ENV_FILE",
    "RETRYABLE_HTTP_CODES",
    "OpenSearch",
    "OpenSearchClient",
    "OpenSearchSettings",
    "OrjsonSerializer",
    "human_bytes",
    "index_family",
    "sanitize_index_name",
    "sanitize_query_json",
    "tenant_from_kibana_index",
]


class OpenSearchClient:
    """Thin facade wiring `opensearch-py` (TLS, Basic Auth, `orjson`, 3x retries) to read-only operations."""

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
        return _plugins.get_auth_info(self.client)

    def list_accessible_indices(self, pattern: str = "*", include_system: bool = False) -> list[str]:
        return _indices.list_accessible_indices(self.client, pattern=pattern, include_system=include_system)

    def get_index_stats(self) -> dict[str, IndexStatsEntry]:
        return _indices.get_index_stats(self.client)

    def summarize_indices(
        self, pattern: str = "*", include_system: bool = False, detailed: bool = False
    ) -> dict[str, Any]:
        return _indices.summarize_indices(
            self.client, self.user, pattern=pattern, include_system=include_system, detailed=detailed
        )

    def list_dashboards_and_visualizations(
        self,
        object_type: Literal["all", "dashboard", "visualization"] = "all",
        tenant: str | None = None,
        search: str | None = None,
        limit: int = 200,
    ) -> dict[str, Any]:
        return _plugins.list_dashboards_and_visualizations(
            self.client, self.user, object_type=object_type, tenant=tenant, search=search, limit=limit
        )

    def summarize_ingestion(
        self,
        start: str = "now-24h",
        end: str = "now",
        index_pattern: str = "*",
        time_field: str = "@timestamp",
        sum_field: str | None = None,
    ) -> dict[str, Any]:
        return _ingestion.summarize_ingestion(
            self.client,
            start=start,
            end=end,
            index_pattern=index_pattern,
            time_field=time_field,
            sum_field=sum_field,
        )

    def list_anomaly_detectors(self, limit: int = 100) -> dict[str, Any]:
        return _plugins.list_anomaly_detectors(self.client, self.user, limit=limit)

    def search(self, index: str, query_json: str | dict[str, Any]) -> dict[str, Any]:
        return _ingestion.search(self.client, index=index, query_json=query_json)

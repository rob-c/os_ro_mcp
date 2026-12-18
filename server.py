#!/usr/bin/env python3
"""
Read-only OpenSearch MCP server built with the official `mcp` Python SDK (FastMCP).

Delegates:
  - JSON-RPC 2.0 / MCP stdio framing & capability negotiation -> `mcp.server.fastmcp.FastMCP`
  - Parameter validation & JSON Schema generation             -> `pydantic` v2
  - Fast JSON serialization                                   -> `orjson`
  - OpenSearch HTTP transport, auth, TLS & 3x retries         -> `opensearch-py`

Run via uv:
  uv run os-ro-mcp
"""

from __future__ import annotations

from functools import lru_cache
from typing import Any, Literal

import orjson
from mcp.server.fastmcp import FastMCP
from mcp.types import ToolAnnotations
from pydantic import Field

from opensearch_client import (
    OpenSearchClient,
    sanitize_index_name,
    sanitize_query_json,
)

SERVER_INSTRUCTIONS = (
    "Read-only OpenSearch MCP server. Use summarize_indices for cluster/family "
    "storage overviews, summarize_ingestion for time-range ingestion volume, "
    "list_dashboards_and_visualizations for saved dashboards/visualizations, "
    "list_anomaly_detectors for Anomaly Detection detectors, and "
    "query_opensearch for custom read-only _search queries (prefer size=0 with aggs)."
)

READ_ONLY_ANNOTATIONS = ToolAnnotations(
    readOnlyHint=True,
    destructiveHint=False,
    idempotentHint=True,
    openWorldHint=True,
)

mcp = FastMCP(
    name="os-ro-mcp",
    instructions=SERVER_INSTRUCTIONS,
)


@lru_cache(maxsize=1)
def get_client() -> OpenSearchClient:
    """Lazily construct the shared read-only OpenSearchClient."""
    return OpenSearchClient()


def _to_json_text(payload: Any) -> str:
    return orjson.dumps(payload, option=orjson.OPT_INDENT_2).decode("utf-8")


@mcp.tool(annotations=READ_ONLY_ANNOTATIONS)
def summarize_indices(
    pattern: str = Field(
        default="*",
        description="Index wildcard filter (default '*'). Examples: 'rucio*', 'ingestd*', 'justin*'.",
    ),
    include_system: bool = Field(
        default=False,
        description="Include hidden/system indices starting with '.' (default false).",
    ),
    detailed: bool = Field(
        default=False,
        description="Also return individual indices sorted by size (default false).",
    ),
) -> str:
    """Summarize all OpenSearch indices accessible to the configured user, grouped by index family with document counts, primary size, and total size."""
    sanitize_index_name(pattern)
    result = get_client().summarize_indices(
        pattern=pattern,
        include_system=include_system,
        detailed=detailed,
    )
    return _to_json_text(result)


@mcp.tool(annotations=READ_ONLY_ANNOTATIONS)
def list_dashboards_and_visualizations(
    object_type: Literal["all", "dashboard", "visualization"] = Field(
        default="all",
        description="Filter by saved object type (default 'all').",
    ),
    tenant: str = Field(
        default="",
        description="Optional tenant substring filter (e.g. 'dune', 'global'). Leave empty for all tenants.",
    ),
    search: str = Field(
        default="",
        description="Optional case-insensitive substring filter on title. Leave empty for no filter.",
    ),
    limit: int = Field(
        default=200,
        ge=1,
        le=1000,
        description="Max items to return (default 200, max 1000). Totals are always included.",
    ),
) -> str:
    """List IDs, types, titles, and tenants of all OpenSearch Dashboards visualizations and dashboards this user has access to see."""
    result = get_client().list_dashboards_and_visualizations(
        object_type=object_type,
        tenant=tenant or None,
        search=search or None,
        limit=limit,
    )
    return _to_json_text(result)


@mcp.tool(annotations=READ_ONLY_ANNOTATIONS)
def summarize_ingestion(
    start: str = Field(
        default="now-24h",
        description="Start of range: OpenSearch date math ('now-24h', 'now-7d') or ISO-8601 timestamp.",
    ),
    end: str = Field(
        default="now",
        description="End of range: OpenSearch date math ('now') or ISO-8601 timestamp.",
    ),
    index_pattern: str = Field(
        default="*",
        description="Index wildcard pattern (default '*' for all accessible non-system indices).",
    ),
    time_field: str = Field(
        default="@timestamp",
        description="Timestamp field to filter on (default '@timestamp').",
    ),
    sum_field: str = Field(
        default="",
        description="Optional numeric field to sum over the window (e.g. 'bytes', 'file_size'). Leave empty to omit.",
    ),
) -> str:
    """Summarize how much data (documents and estimated OpenSearch storage size) was ingested across accessible indices within a timestamp range. Optionally sums a numeric field (e.g. 'bytes' or 'file_size')."""
    sanitize_index_name(index_pattern)
    result = get_client().summarize_ingestion(
        start=start,
        end=end,
        index_pattern=index_pattern,
        time_field=time_field,
        sum_field=sum_field or None,
    )
    return _to_json_text(result)


@mcp.tool(annotations=READ_ONLY_ANNOTATIONS)
def list_anomaly_detectors(
    limit: int = Field(
        default=100,
        ge=1,
        le=500,
        description="Max anomaly detectors to return (default 100, max 500).",
    ),
) -> str:
    """List OpenSearch Anomaly Detection detectors via a direct plugin REST call (not wrapped by opensearch-py)."""
    result = get_client().list_anomaly_detectors(limit=limit)
    return _to_json_text(result)


@mcp.tool(annotations=READ_ONLY_ANNOTATIONS)
def query_opensearch(
    index: str = Field(
        description="Index name or wildcard pattern (e.g. 'ingestd-logs-np04-*', 'rucio_dids-os-*').",
    ),
    query_json: str = Field(
        description='OpenSearch Query DSL as a JSON string, e.g. \'{"size": 0, "aggs": {...}}\'.',
    ),
) -> str:
    """Run a read-only OpenSearch _search query against an accessible index pattern. The query JSON is sanitized before being sent (blocks scripts/writes, caps size <= 50)."""
    safe_index = sanitize_index_name(index)
    clean_body = sanitize_query_json(query_json, max_size=50)
    result = get_client().search(index=safe_index, query_json=clean_body)
    return _to_json_text(result)


def main() -> None:
    """Run the MCP server over stdio."""
    mcp.run(transport="stdio")


if __name__ == "__main__":
    main()

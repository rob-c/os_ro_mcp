"""OpenSearch plugin & Dashboards queries (Security, `.kibana*`, Anomaly Detection)."""

from __future__ import annotations

from collections import defaultdict
from typing import Any, Literal

from opensearchpy import OpenSearch

from .models import ResolveIndexResponse, SavedObjectsResponse
from .sanitize import sanitize_query_json, tenant_from_kibana_index


def get_auth_info(os_client: OpenSearch) -> dict[str, Any]:
    """Return authenticated user roles and tenants via OpenSearch Security."""
    return os_client.transport.perform_request("GET", "/_plugins/_security/authinfo")


def list_dashboards_and_visualizations(
    os_client: OpenSearch,
    user: str,
    object_type: Literal["all", "dashboard", "visualization"] = "all",
    tenant: str | None = None,
    search: str | None = None,
    limit: int = 200,
) -> dict[str, Any]:
    """
    List dashboards and visualizations from active (aliased) `.kibana*` indices.

    Retired migration indices (`.kibana_1..14`, `.kibana_backup`) carry no alias,
    so filtering to aliased indices avoids stale duplicates.
    """
    auth = get_auth_info(os_client)
    resolved = ResolveIndexResponse.model_validate(os_client.indices.resolve_index(name=".kibana*"))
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
    parsed = SavedObjectsResponse.model_validate(os_client.search(index=target, body=query_body))

    tenant_filter = tenant.lower() if tenant else None
    search_filter = search.lower() if search else None
    tenant_counts: dict[str, dict[str, int]] = defaultdict(lambda: {"dashboard": 0, "visualization": 0})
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

    items.sort(key=lambda x: (x["tenant"], 0 if x["type"] == "dashboard" else 1, x["title"].lower()))
    capped_limit = max(1, min(int(limit), 1000))

    return {
        "user": user,
        "user_tenants": auth.get("tenants", {}),
        "counts_by_tenant": dict(sorted(tenant_counts.items())),
        "filters": {"object_type": object_type, "tenant": tenant or None, "search": search or None},
        "total_matching": len(items),
        "returned": min(len(items), capped_limit),
        "items": items[:capped_limit],
    }


def list_anomaly_detectors(
    os_client: OpenSearch,
    user: str,
    limit: int = 100,
) -> dict[str, Any]:
    """
    List OpenSearch Anomaly Detection detectors (read-only).

    Learning example of calling OpenSearch directly when `opensearch-py` has no
    typed wrapper for a plugin: `transport.perform_request(...)` sends the raw
    REST call while reusing TLS, Basic Auth, `orjson`, and 3x retries.
    """
    capped_limit = max(1, min(int(limit), 500))
    query_body = sanitize_query_json({"size": capped_limit, "query": {"match_all": {}}}, max_size=500)
    raw = os_client.transport.perform_request(
        "POST",
        "/_plugins/_anomaly_detection/detectors/_search",
        body=query_body,
    )

    hits_block = raw.get("hits", {})
    total_raw = hits_block.get("total", 0)
    total = total_raw.get("value", 0) if isinstance(total_raw, dict) else int(total_raw)

    detectors = [
        {
            "id": hit.get("_id"),
            "name": hit.get("_source", {}).get("name", "(unnamed)"),
            "description": hit.get("_source", {}).get("description", ""),
            "indices": hit.get("_source", {}).get("indices", []),
            "time_field": hit.get("_source", {}).get("time_field"),
            "last_update_time": hit.get("_source", {}).get("last_update_time"),
        }
        for hit in hits_block.get("hits", [])
    ]

    return {"user": user, "total": total, "returned": len(detectors), "detectors": detectors}

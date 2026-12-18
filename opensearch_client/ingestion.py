"""Time-window ingestion summaries and sanitized read-only `_search` queries."""

from __future__ import annotations

from collections import defaultdict
from typing import Any

from opensearchpy import OpenSearch

from .indices import get_index_stats
from .models import IndexStatsEntry, IngestionSearchResponse
from .sanitize import human_bytes, index_family, sanitize_index_name, sanitize_query_json


def summarize_ingestion(
    os_client: OpenSearch,
    start: str = "now-24h",
    end: str = "now",
    index_pattern: str = "*",
    time_field: str = "@timestamp",
    sum_field: str | None = None,
) -> dict[str, Any]:
    """
    Summarize documents (and estimated primary storage) ingested over a time window.

    Optionally sums a numeric field (e.g. `bytes` or `file_size`) per index.
    """
    safe_pattern = sanitize_index_name(index_pattern)
    target = "*,-.*" if safe_pattern == "*" else safe_pattern

    index_aggs = {"field_sum": {"sum": {"field": sum_field}}} if sum_field else {}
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

    parsed = IngestionSearchResponse.model_validate(os_client.search(index=target, body=query_body))
    all_stats = get_index_stats(os_client)

    families: dict[str, dict[str, Any]] = defaultdict(
        lambda: {"docs_ingested": 0, "estimated_primary_bytes": 0, "active_indices": 0, "field_sum": 0.0}
    )
    by_index: list[dict[str, Any]] = []
    total_docs = total_est_bytes = 0
    total_field_sum = 0.0

    for bucket in parsed.aggregations.by_index.buckets:
        idx = bucket.key
        docs_in_window = bucket.doc_count
        st = all_stats.get(idx, IndexStatsEntry()).primaries
        idx_docs, idx_bytes = st.docs.count, st.store.size_in_bytes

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

    family_rows = [
        {
            "family": fam_name,
            "active_indices": info["active_indices"],
            "docs_ingested": info["docs_ingested"],
            "estimated_primary_size": human_bytes(info["estimated_primary_bytes"]),
            "estimated_primary_bytes": info["estimated_primary_bytes"],
            **({f"sum_{sum_field}": info["field_sum"]} if sum_field else {}),
        }
        for fam_name, info in sorted(families.items(), key=lambda kv: -kv[1]["docs_ingested"])
    ]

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
        "window": {"start": start, "end": end, "time_field": time_field, "index_pattern": index_pattern},
        "took_ms": parsed.took,
        "totals": totals,
        "by_family": family_rows,
        "by_index": by_index[:30],
    }


def search(os_client: OpenSearch, index: str, query_json: str | dict[str, Any]) -> dict[str, Any]:
    """Run a read-only, sanitized `_search` query against an accessible index pattern."""
    safe_index = sanitize_index_name(index)
    clean_body = sanitize_query_json(query_json, max_size=50)
    return os_client.search(index=safe_index, body=clean_body)

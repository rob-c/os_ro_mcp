"""Index discovery, stats lookup, and family-level storage summaries."""

from __future__ import annotations

from collections import defaultdict
from typing import Any

from opensearchpy import OpenSearch

from .models import IndexStatsEntry, IndexStatsResponse, ResolveIndexResponse
from .sanitize import human_bytes, index_family, sanitize_index_name

STATS_FILTER_PATH = (
    "indices.*.primaries.docs.count,"
    "indices.*.primaries.store.size_in_bytes,"
    "indices.*.total.store.size_in_bytes"
)


def list_accessible_indices(
    os_client: OpenSearch,
    pattern: str = "*",
    include_system: bool = False,
) -> list[str]:
    """List concrete index names that the authenticated user can read."""
    safe_pattern = sanitize_index_name(pattern)
    raw = os_client.indices.resolve_index(name=safe_pattern)
    parsed = ResolveIndexResponse.model_validate(raw)
    names = [item.name for item in parsed.indices]
    if not include_system:
        names = [n for n in names if not n.startswith(".")]
    return sorted(names)


def get_index_stats(os_client: OpenSearch) -> dict[str, IndexStatsEntry]:
    """Fetch doc counts and store sizes using a compact `filter_path`."""
    raw = os_client.indices.stats(
        metric=["store", "docs"],
        params={"level": "indices", "filter_path": STATS_FILTER_PATH},
    )
    return IndexStatsResponse.model_validate(raw).indices


def summarize_indices(
    os_client: OpenSearch,
    user: str,
    pattern: str = "*",
    include_system: bool = False,
    detailed: bool = False,
) -> dict[str, Any]:
    """
    Summarize accessible indices grouped by logical family.

    Intersects `/_resolve/index/{pattern}` (permission-scoped) with `/_stats`
    so sizes reflect only indices this user can actually read.
    """
    accessible = list_accessible_indices(os_client, pattern=pattern, include_system=include_system)
    all_stats = get_index_stats(os_client)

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
    total_docs = total_pri = total_store = 0

    for name in accessible:
        st = all_stats.get(name, IndexStatsEntry())
        docs = st.primaries.docs.count
        pri_b = st.primaries.store.size_in_bytes
        tot_b = st.total.store.size_in_bytes

        total_docs += docs
        total_pri += pri_b
        total_store += tot_b

        fam = families[index_family(name)]
        fam["index_count"] += 1
        fam["docs"] += docs
        fam["primary_bytes"] += pri_b
        fam["total_bytes"] += tot_b
        fam["earliest_index"] = fam["earliest_index"] or name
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
        for fam_name, info in sorted(families.items(), key=lambda kv: -kv[1]["primary_bytes"])
    ]

    result: dict[str, Any] = {
        "user": user,
        "pattern": pattern,
        "accessible_index_count": len(accessible),
        "family_count": len(family_rows),
        "totals": {
            "docs": total_docs,
            "primary_size": human_bytes(total_pri),
            "total_size_with_replicas": human_bytes(total_store),
            "primary_bytes": total_pri,
        },
        "families": family_rows,
    }
    if detailed:
        details.sort(key=lambda item: -item["primary_bytes"])
        result["indices"] = details[:200]
        if len(details) > 200:
            result["indices_truncated"] = f"Showing top 200 of {len(details)} indices by size."
    return result

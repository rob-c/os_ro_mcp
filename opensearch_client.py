"""
Stateless, read-only OpenSearch REST client built strictly on Python's stdlib.

Key design points:
  - Loads OS_CLUSTER / OS_USER / OS_PASS from .env without overriding env vars
    passed explicitly by an MCP host.
  - Runs every outgoing JSON body through `sanitize_query_json` before it hits
    the wire (read-only guardrails, no inline Painless scripts, bounded `size`).
  - Retries transient failures (429, 5xx, socket timeouts) up to 3 times with
    linear backoff, while failing fast on 4xx client/permission errors.
  - Works under least-privilege read-only roles: `/_cat/indices` often returns
    403 (`cluster:monitor/health`), so we intersect `/_resolve/index/*` with
    `/_stats/store,docs` instead.
"""

import base64
import json
import os
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from collections import defaultdict
from pathlib import Path

# HTTP status codes that are worth retrying (rate limits & transient server errors).
RETRYABLE_HTTP_CODES = {429, 500, 502, 503, 504}

# Keys blocked by the JSON sanitizer to keep queries strictly read-only and safe.
BLOCKED_QUERY_KEYS = {
    "script",
    "script_fields",
    "runtime_mappings",
    "delete_by_query",
    "update_by_query",
}

# Control characters stripped from strings (keeps tab \t, newline \n, carriage return \r).
_CONTROL_CHARS_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")

# Matches trailing date suffixes on rolling indices, e.g.:
#   rucio_replica-os-2026.12.18  -> rucio_replica-os
#   declad-logs-np04-os-2026-12  -> declad-logs-np04-os
#   fts_monitoring_complete-2026.12.18-os-kafka -> fts_monitoring_complete
_DATE_SUFFIX_RE = re.compile(r"[-_]\d{4}([._-]\d{2}){0,2}([-_].*)?$")

# Extracts tenant name from OpenSearch Dashboards indices like ".kibana_-313929023_dunetenant_1".
_TENANT_INDEX_RE = re.compile(r"^\.kibana_-?\d+_([a-zA-Z0-9_-]+)_\d+$")


def load_dotenv(env_path=None):
    """Load KEY=VALUE pairs from .env into os.environ (existing env vars win)."""
    # Resolve relative to this module so GUI/desktop MCP hosts running from `/` still find .env.
    path = Path(env_path) if env_path else Path(__file__).resolve().parent / ".env"
    if not path.is_file():
        return
    for raw_line in path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        key = key.strip()
        value = value.strip().strip('"').strip("'")
        os.environ.setdefault(key, value)


def human_bytes(num_bytes):
    """Format a byte count into a readable string like '12.4 GB'."""
    size = float(num_bytes or 0)
    for unit in ("B", "KB", "MB", "GB", "TB", "PB"):
        if abs(size) < 1024.0:
            return f"{size:.2f} {unit}" if unit != "B" else f"{int(size)} B"
        size /= 1024.0
    return f"{size:.2f} EB"


def sanitize_index_name(index):
    """Ensure an index or wildcard pattern cannot escape the OpenSearch URL path."""
    cleaned = _CONTROL_CHARS_RE.sub("", str(index or "").strip())
    if not cleaned:
        raise ValueError("Index name cannot be empty.")
    # Allow letters, digits, wildcards (*), commas (multi-index), hyphens, underscores, dots.
    if not re.fullmatch(r"[A-Za-z0-9._,*+-]+", cleaned) or ".." in cleaned:
        raise ValueError(f"Unsafe or invalid index pattern: {index!r}")
    return cleaned


def sanitize_query_json(payload, max_size=100, max_depth=20):
    """
    Validate and sanitize an OpenSearch JSON query body before sending it.

    What this sanitizer enforces:
      - Must be valid JSON representing a JSON object (dict).
      - Strips control characters / null bytes from all keys and string values.
      - Rejects disallowed keys (e.g. inline Painless 'script' blocks).
      - Limits JSON nesting depth to prevent malformed/abusive payloads.
      - Caps top-level 'size' to avoid accidentally pulling millions of hits.
    """
    if isinstance(payload, str):
        try:
            data = json.loads(payload)
        except json.JSONDecodeError as exc:
            raise ValueError(f"Invalid JSON query: {exc}") from exc
    elif isinstance(payload, dict):
        # Round-trip through JSON to guarantee plain JSON-serializable values.
        data = json.loads(json.dumps(payload))
    else:
        raise ValueError("Query payload must be a JSON object or JSON string.")

    if not isinstance(data, dict):
        raise ValueError("OpenSearch query body must be a JSON object.")

    def _clean(node, depth):
        if depth > max_depth:
            raise ValueError(f"Query JSON exceeds max nesting depth of {max_depth}.")
        if isinstance(node, str):
            return _CONTROL_CHARS_RE.sub("", node)
        if isinstance(node, list):
            return [_clean(item, depth + 1) for item in node]
        if isinstance(node, dict):
            cleaned = {}
            for raw_key, val in node.items():
                key = _CONTROL_CHARS_RE.sub("", str(raw_key))
                if key.lower() in BLOCKED_QUERY_KEYS:
                    raise ValueError(f"Blocked query key for read-only safety: {key!r}")
                cleaned[key] = _clean(val, depth + 1)
            return cleaned
        return node

    sanitized = _clean(data, 0)

    # Cap top-level 'size' so queries stay fast and bounded.
    if "size" in sanitized:
        size = int(sanitized["size"])
        sanitized["size"] = max(0, min(size, max_size))

    return sanitized


def index_family(index_name):
    """Collapse rolling date-stamped index names into a logical family name."""
    if index_name.startswith("."):
        return index_name
    return _DATE_SUFFIX_RE.sub("", index_name) or index_name


def tenant_from_kibana_index(index_name):
    """Extract a readable tenant name from a .kibana* index name."""
    match = _TENANT_INDEX_RE.match(index_name)
    if match:
        return match.group(1)
    return index_name.lstrip(".")


class OpenSearchClient:
    """Stateless, read-only HTTP client for OpenSearch with JSON sanitization and 3x retries."""

    def __init__(self, cluster=None, user=None, password=None, timeout=30, max_retries=3):
        load_dotenv()
        self.cluster = (cluster or os.environ.get("OS_CLUSTER", "")).rstrip("/")
        self.user = user or os.environ.get("OS_USER", "")
        self.password = password or os.environ.get("OS_PASS", "")
        self.timeout = timeout
        self.max_retries = max_retries

        if not self.cluster or not self.user or not self.password:
            raise RuntimeError(
                "Missing OpenSearch credentials. Set OS_CLUSTER, OS_USER, and OS_PASS in .env."
            )

        token = base64.b64encode(f"{self.user}:{self.password}".encode("utf-8")).decode("ascii")
        self._base_headers = {
            "Authorization": f"Basic {token}",
            "User-Agent": "os-ro-mcp/0.1",
            "Accept": "application/json",
        }

    def request(self, method, path, body=None, max_size=100):
        """
        Send an HTTP request to OpenSearch with JSON sanitization and up to 3 retries.

        Retries on network errors and transient HTTP errors (429, 5xx).
        Fails immediately on permanent client errors (400, 401, 403, 404).
        """
        headers = dict(self._base_headers)
        encoded_body = None
        if body is not None:
            clean_body = sanitize_query_json(body, max_size=max_size)
            encoded_body = json.dumps(clean_body).encode("utf-8")
            headers["Content-Type"] = "application/json"

        url = f"{self.cluster}{path}"
        last_error = None

        for attempt in range(1, self.max_retries + 1):
            req = urllib.request.Request(url, data=encoded_body, headers=headers, method=method)
            try:
                with urllib.request.urlopen(req, timeout=self.timeout) as resp:
                    return json.loads(resp.read().decode("utf-8", errors="replace"))

            except urllib.error.HTTPError as exc:
                detail = exc.read().decode("utf-8", errors="replace")[:500]
                last_error = RuntimeError(f"OpenSearch HTTP {exc.code} on {path}: {detail}")
                if exc.code not in RETRYABLE_HTTP_CODES or attempt == self.max_retries:
                    raise last_error from exc
                print(
                    f"[os-ro-mcp] attempt {attempt}/{self.max_retries} got HTTP {exc.code}; retrying...",
                    file=sys.stderr,
                )

            except (urllib.error.URLError, TimeoutError, OSError) as exc:
                last_error = RuntimeError(f"OpenSearch connection error on {path}: {exc}")
                if attempt == self.max_retries:
                    raise last_error from exc
                print(
                    f"[os-ro-mcp] attempt {attempt}/{self.max_retries} failed ({exc}); retrying...",
                    file=sys.stderr,
                )

            time.sleep(0.5 * attempt)

        raise last_error  # pragma: no cover

    # ------------------------------------------------------------------
    # High-level read-only operations used by the MCP tools
    # ------------------------------------------------------------------

    def get_auth_info(self):
        """Return authenticated user roles and tenants from OpenSearch Security."""
        return self.request("GET", "/_plugins/_security/authinfo")

    def list_accessible_indices(self, pattern="*", include_system=False):
        """List concrete index names that the authenticated user can read."""
        safe_pattern = sanitize_index_name(pattern)
        encoded = urllib.parse.quote(safe_pattern, safe="*,-")
        resolved = self.request("GET", f"/_resolve/index/{encoded}")
        names = [item["name"] for item in resolved.get("indices", [])]
        if not include_system:
            names = [n for n in names if not n.startswith(".")]
        return sorted(names)

    def get_index_stats(self):
        """Fetch doc counts and store sizes for indices using a compact filter_path."""
        filter_path = (
            "indices.*.primaries.docs.count,"
            "indices.*.primaries.store.size_in_bytes,"
            "indices.*.total.store.size_in_bytes"
        )
        data = self.request("GET", f"/_stats/store,docs?level=indices&filter_path={filter_path}")
        return data.get("indices", {})

    def summarize_indices(self, pattern="*", include_system=False, detailed=False):
        """
        Summarize all indices accessible to this user, grouped by logical family.

        With OpenSearch Security's `do_not_fail_on_forbidden`, `/_stats` can return
        cluster-wide indices while `/_resolve/index/{pattern}` stays permission-scoped.
        Intersecting the two gives accurate sizes strictly for indices this user can read.
        """
        accessible = self.list_accessible_indices(pattern=pattern, include_system=include_system)
        all_stats = self.get_index_stats()

        families = defaultdict(lambda: {
            "index_count": 0,
            "docs": 0,
            "primary_bytes": 0,
            "total_bytes": 0,
            "earliest_index": None,
            "latest_index": None,
        })
        details = []
        total_docs = 0
        total_primary_bytes = 0
        total_store_bytes = 0

        for name in accessible:
            st = all_stats.get(name, {})
            docs = st.get("primaries", {}).get("docs", {}).get("count", 0)
            pri_b = st.get("primaries", {}).get("store", {}).get("size_in_bytes", 0)
            tot_b = st.get("total", {}).get("store", {}).get("size_in_bytes", 0)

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
                details.append({
                    "index": name,
                    "docs": docs,
                    "primary_size": human_bytes(pri_b),
                    "total_size": human_bytes(tot_b),
                    "primary_bytes": pri_b,
                })

        family_rows = []
        for fam_name, info in sorted(families.items(), key=lambda kv: -kv[1]["primary_bytes"]):
            family_rows.append({
                "family": fam_name,
                "index_count": info["index_count"],
                "docs": info["docs"],
                "primary_size": human_bytes(info["primary_bytes"]),
                "total_size": human_bytes(info["total_bytes"]),
                "primary_bytes": info["primary_bytes"],
                "earliest_index": info["earliest_index"],
                "latest_index": info["latest_index"],
            })

        result = {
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
                result["indices_truncated"] = f"Showing top 200 of {len(details)} indices by size."
        return result

    def list_dashboards_and_visualizations(
        self, object_type="all", tenant=None, search=None, limit=200
    ):
        """
        List IDs and titles of dashboards and visualizations from active .kibana* indices.

        Active OpenSearch Dashboards tenant indices carry aliases (retired migration indices
        like .kibana_1..14 and .kibana_backup do not), so filtering to aliased indices avoids
        duplicate/stale entries.
        """
        auth = self.get_auth_info()
        resolved = self.request("GET", "/_resolve/index/.kibana*")
        active_kibana = [
            item["name"] for item in resolved.get("indices", []) if item.get("aliases")
        ]
        target = ",".join(active_kibana) if active_kibana else ".kibana*"

        types = ["dashboard", "visualization"] if object_type == "all" else [object_type]
        query_body = {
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
        }
        resp = self.request("POST", f"/{target}/_search", body=query_body, max_size=2500)

        tenant_filter = tenant.lower() if tenant else None
        search_filter = search.lower() if search else None

        tenant_counts = defaultdict(lambda: {"dashboard": 0, "visualization": 0})
        items = []

        for hit in resp.get("hits", {}).get("hits", []):
            src = hit.get("_source", {})
            obj_type = src.get("type", "")
            meta = src.get(obj_type, {}) if isinstance(src.get(obj_type), dict) else {}
            title = meta.get("title", "(untitled)")
            item_tenant = tenant_from_kibana_index(hit.get("_index", ""))

            if obj_type in ("dashboard", "visualization"):
                tenant_counts[item_tenant][obj_type] += 1

            if tenant_filter and tenant_filter not in item_tenant.lower():
                continue
            if search_filter and search_filter not in title.lower():
                continue

            items.append({
                "id": hit.get("_id"),
                "type": obj_type,
                "title": title,
                "tenant": item_tenant,
                "updated_at": src.get("updated_at"),
            })

        # Show dashboards first, then visualizations, sorted alphabetically by title.
        items.sort(key=lambda x: (x["tenant"], 0 if x["type"] == "dashboard" else 1, x["title"].lower()))
        capped_limit = max(1, min(int(limit), 1000))

        return {
            "user": self.user,
            "user_tenants": auth.get("tenants", {}),
            "counts_by_tenant": dict(sorted(tenant_counts.items())),
            "filters": {"object_type": object_type, "tenant": tenant, "search": search},
            "total_matching": len(items),
            "returned": min(len(items), capped_limit),
            "items": items[:capped_limit],
        }

    def summarize_ingestion(
        self,
        start="now-24h",
        end="now",
        index_pattern="*",
        time_field="@timestamp",
        sum_field=None,
    ):
        """
        Summarize documents (and estimated storage size) ingested over a time window.

        Optionally sums a numeric field (e.g. 'bytes' or 'file_size') per index if sum_field is given.
        """
        safe_pattern = sanitize_index_name(index_pattern)
        # Exclude hidden/system indices (like .kibana*) when querying everything.
        target = "*,-.*" if safe_pattern == "*" else safe_pattern
        encoded = urllib.parse.quote(target, safe="*,-")

        index_aggs = {}
        if sum_field:
            index_aggs["field_sum"] = {"sum": {"field": sum_field}}

        query_body = {
            "size": 0,
            "track_total_hits": True,
            "query": {
                "range": {
                    time_field: {"gte": start, "lte": end},
                }
            },
            "aggs": {
                "by_index": {
                    "terms": {"field": "_index", "size": 200},
                    **({"aggs": index_aggs} if index_aggs else {}),
                }
            },
        }
        resp = self.request("POST", f"/{encoded}/_search", body=query_body)
        all_stats = self.get_index_stats()

        buckets = resp.get("aggregations", {}).get("by_index", {}).get("buckets", [])
        families = defaultdict(lambda: {
            "docs_ingested": 0,
            "estimated_primary_bytes": 0,
            "active_indices": 0,
            "field_sum": 0.0,
        })
        by_index = []
        total_docs = 0
        total_est_bytes = 0
        total_field_sum = 0.0

        for bucket in buckets:
            idx = bucket["key"]
            docs_in_window = bucket["doc_count"]
            st = all_stats.get(idx, {}).get("primaries", {})
            idx_docs = st.get("docs", {}).get("count", 0)
            idx_bytes = st.get("store", {}).get("size_in_bytes", 0)

            # Estimate storage ingested in this window using this index's avg bytes/doc.
            est_bytes = int(docs_in_window * (idx_bytes / idx_docs)) if idx_docs > 0 else 0
            fsum = bucket.get("field_sum", {}).get("value", 0.0) if sum_field else 0.0

            total_docs += docs_in_window
            total_est_bytes += est_bytes
            total_field_sum += fsum

            fam = families[index_family(idx)]
            fam["docs_ingested"] += docs_in_window
            fam["estimated_primary_bytes"] += est_bytes
            fam["active_indices"] += 1
            fam["field_sum"] += fsum

            row = {
                "index": idx,
                "docs_ingested": docs_in_window,
                "estimated_primary_size": human_bytes(est_bytes),
                "estimated_primary_bytes": est_bytes,
            }
            if sum_field:
                row[f"sum_{sum_field}"] = fsum
            by_index.append(row)

        family_rows = []
        for fam_name, info in sorted(families.items(), key=lambda kv: -kv[1]["docs_ingested"]):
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

        totals = {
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
            "took_ms": resp.get("took"),
            "totals": totals,
            "by_family": family_rows,
            "by_index": by_index[:30],
        }

    def search(self, index, query_json):
        """Run a read-only, JSON-sanitized _search query against an accessible index pattern."""
        safe_index = sanitize_index_name(index)
        encoded = urllib.parse.quote(safe_index, safe="*,-")
        return self.request("POST", f"/{encoded}/_search", body=query_json, max_size=50)

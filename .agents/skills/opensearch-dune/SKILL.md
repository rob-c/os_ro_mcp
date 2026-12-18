---
name: opensearch-dune
description: Query and summarize DUNE data, indices, storage sizes, ingestion volume over time ranges, Anomaly Detection detectors, and dashboards/visualizations in OpenSearch via the stateless opensearch-ro MCP server. Use whenever the user asks about DUNE data in OS/OpenSearch, index sizes, recent ingestion volume (e.g. last 24h), anomaly detectors, or accessible dashboards and visualizations.
---

# OpenSearch DUNE Data Skill

Use the `opensearch-ro` MCP tools directly rather than ad-hoc `curl` or shell scripts — credentials, JSON sanitization, least-privilege index resolution, and 3x retries are handled inside the server.

## Workflows

### 1. "Summarize the DUNE data in OS"
Call both tools (in parallel where supported):
1. `summarize_indices()` — accessible index families (Rucio, FTS, JustIN, Ingestd, Declad, EHN1, Minerva 2x2, DUNE services), index counts, doc counts, and primary/total store sizes.
2. `list_dashboards_and_visualizations(tenant="dune", object_type="dashboard")` — DUNE dashboards plus per-tenant dashboard/visualization totals.

Report:
- Totals (accessible indices, documents, primary size, size with replicas).
- A compact table of the largest / most relevant index families.
- Available DUNE dashboards and total visualization count.

### 2. "How much data was ingested in the last 24hr for DUNE?" (or any time window)
Call `summarize_ingestion(start="now-24h", end="now")`:
- Accepts OpenSearch date math (`now-24h`, `now-7d`, `now-1h`, `now`) or ISO-8601 timestamps (`2026-12-17T00:00:00Z`).
- Returns exact **documents ingested** and **estimated OpenSearch primary storage** per index family and active index.
- Optional narrowing:
  - Single subsystem: pass `index_pattern` (e.g. `"rucio*"`, `"justin*"`, `"ingestd*"`, `"declad*"`, `"ehn1*"`).
  - Recorded physics/file volume rather than OpenSearch index bytes: pass `sum_field="bytes"` (for `rucio_dids-os-*` / `rucio_replica-os-*`) or `sum_field="file_size"` (for `fts_monitoring_complete-*`, which indexes time under `timestamp` rather than `@timestamp`).

### 3. "List all visualizations and dashboards I can access"
Call `list_dashboards_and_visualizations(...)`:
- Omit `tenant` for counts across every accessible tenant, or pass `tenant="dune"` to focus on the DUNE tenant.
- Narrow with `object_type` (`"dashboard"`, `"visualization"`, or `"all"`) and `search` (case-insensitive title substring).

### 4. "List OpenSearch anomaly detectors"
Call `list_anomaly_detectors(limit=100)` to list configured OpenSearch Anomaly Detection detectors (IDs, names, descriptions, target indices, and time fields).

### 5. Custom Read-Only Queries
Use `query_opensearch(index=..., query_json=...)` with `"size": 0` and aggregations for fast summaries (`query_json` is a JSON string). Queries are sanitized before execution (read-only, no inline scripts, `size <= 50`).

## Notes
- Keep `detailed=false` on `summarize_indices` unless per-day indices are specifically requested.
- Prefer `summarize_ingestion` over raw `query_opensearch` for time-range volume questions — it combines index filtering, stats lookup, and family aggregation in a single call.

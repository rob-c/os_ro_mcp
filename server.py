#!/usr/bin/env python3
"""
Stateless MCP (Model Context Protocol) server for read-only OpenSearch access.

Speaks newline-delimited JSON-RPC 2.0 over stdin/stdout (no HTTP listener,
no daemon, no external dependencies). Handles four methods:
  - initialize   (protocol negotiation + server instructions)
  - ping         (liveness check)
  - tools/list   (advertises JSON Schemas + read-only annotations)
  - tools/call   (dispatches to OpenSearchClient and returns JSON text)

Wire rule: stdout is exclusively for JSON-RPC frames; diagnostics go to stderr.
"""

import json
import sys

from opensearch_client import OpenSearchClient

SERVER_INFO = {"name": "os-ro-mcp", "version": "0.1.0"}
SUPPORTED_PROTOCOL_VERSIONS = ("2025-03-26", "2024-11-05")
DEFAULT_PROTOCOL_VERSION = SUPPORTED_PROTOCOL_VERSIONS[0]

SERVER_INSTRUCTIONS = (
    "Read-only OpenSearch MCP server. Use summarize_indices for cluster/family "
    "storage overviews, summarize_ingestion for time-range ingestion volume, "
    "list_dashboards_and_visualizations for saved dashboards/visualizations, and "
    "query_opensearch for custom read-only _search queries (prefer size=0 with aggs)."
)

# Advertised on every tool so MCP hosts can safely auto-approve read-only calls.
READ_ONLY_ANNOTATIONS = {
    "readOnlyHint": True,
    "destructiveHint": False,
    "idempotentHint": True,
    "openWorldHint": True,
}

TOOLS = [
    {
        "name": "summarize_indices",
        "description": (
            "Summarize all OpenSearch indices accessible to the configured user, "
            "grouped by index family with document counts, primary size, and total size."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "pattern": {
                    "type": "string",
                    "description": "Index wildcard filter (default '*'). Examples: 'rucio*', 'ingestd*', 'justin*'.",
                    "default": "*",
                },
                "include_system": {
                    "type": "boolean",
                    "description": "Include hidden/system indices starting with '.' (default false).",
                    "default": False,
                },
                "detailed": {
                    "type": "boolean",
                    "description": "Also return individual indices sorted by size (default false).",
                    "default": False,
                },
            },
        },
        "annotations": READ_ONLY_ANNOTATIONS,
    },
    {
        "name": "list_dashboards_and_visualizations",
        "description": (
            "List IDs, types, titles, and tenants of all OpenSearch Dashboards "
            "visualizations and dashboards this user has access to see."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "object_type": {
                    "type": "string",
                    "enum": ["all", "dashboard", "visualization"],
                    "description": "Filter by saved object type (default 'all').",
                    "default": "all",
                },
                "tenant": {
                    "type": "string",
                    "description": "Optional tenant substring filter (e.g. 'dune', 'global').",
                },
                "search": {
                    "type": "string",
                    "description": "Optional case-insensitive substring filter on title.",
                },
                "limit": {
                    "type": "integer",
                    "description": "Max items to return (default 200, max 1000). Totals are always included.",
                    "default": 200,
                },
            },
        },
        "annotations": READ_ONLY_ANNOTATIONS,
    },
    {
        "name": "summarize_ingestion",
        "description": (
            "Summarize how much data (documents and estimated OpenSearch storage size) "
            "was ingested across accessible indices within a timestamp range. "
            "Optionally sums a numeric field (e.g. 'bytes' or 'file_size')."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "start": {
                    "type": "string",
                    "description": "Start of range: OpenSearch date math ('now-24h', 'now-7d') or ISO-8601 timestamp.",
                    "default": "now-24h",
                },
                "end": {
                    "type": "string",
                    "description": "End of range: OpenSearch date math ('now') or ISO-8601 timestamp.",
                    "default": "now",
                },
                "index_pattern": {
                    "type": "string",
                    "description": "Index wildcard pattern (default '*' for all accessible non-system indices).",
                    "default": "*",
                },
                "time_field": {
                    "type": "string",
                    "description": "Timestamp field to filter on (default '@timestamp').",
                    "default": "@timestamp",
                },
                "sum_field": {
                    "type": "string",
                    "description": "Optional numeric field to sum over the window (e.g. 'bytes', 'file_size').",
                },
            },
        },
        "annotations": READ_ONLY_ANNOTATIONS,
    },
    {
        "name": "query_opensearch",
        "description": (
            "Run a read-only OpenSearch _search query against an accessible index pattern. "
            "The query JSON is sanitized before being sent (blocks scripts/writes, caps size <= 50)."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "index": {
                    "type": "string",
                    "description": "Index name or wildcard pattern (e.g. 'ingestd-logs-np04-*', 'rucio_dids-os-*').",
                },
                # Typed as a single JSON string (not a union) because strict OpenAI/Codex
                # schema validators reject `type: ["object", "string"]`.
                "query_json": {
                    "type": "string",
                    "description": (
                        "OpenSearch Query DSL as a JSON string, e.g. "
                        '\'{"size": 0, "aggs": {...}}\'.'
                    ),
                },
            },
            "required": ["index", "query_json"],
        },
        "annotations": READ_ONLY_ANNOTATIONS,
    },
]


def dispatch_tool(client, name, args):
    """Route an MCP tool call to the matching OpenSearchClient method."""
    args = args or {}

    if name == "summarize_indices":
        return client.summarize_indices(
            pattern=args.get("pattern", "*"),
            include_system=bool(args.get("include_system", False)),
            detailed=bool(args.get("detailed", False)),
        )

    if name == "list_dashboards_and_visualizations":
        return client.list_dashboards_and_visualizations(
            object_type=args.get("object_type", "all"),
            tenant=args.get("tenant"),
            search=args.get("search"),
            limit=args.get("limit", 200),
        )

    if name == "summarize_ingestion":
        return client.summarize_ingestion(
            start=args.get("start", "now-24h"),
            end=args.get("end", "now"),
            index_pattern=args.get("index_pattern", "*"),
            time_field=args.get("time_field", "@timestamp"),
            sum_field=args.get("sum_field"),
        )

    if name == "query_opensearch":
        return client.search(
            index=args["index"],
            query_json=args["query_json"],
        )

    raise ValueError(f"Unknown tool: {name}")


def send_message(message):
    """Write one JSON-RPC frame to stdout (any stray print() on stdout breaks framing)."""
    sys.stdout.write(json.dumps(message) + "\n")
    sys.stdout.flush()


def handle_request(get_client, req):
    """Process one JSON-RPC 2.0 request and return a response dict (or None for notifications)."""
    req_id = req.get("id")
    method = req.get("method", "")
    params = req.get("params") or {}

    # JSON-RPC notifications have no 'id' and must not receive a response.
    if req_id is None:
        return None

    if method == "initialize":
        requested_version = params.get("protocolVersion")
        negotiated_version = (
            requested_version
            if requested_version in SUPPORTED_PROTOCOL_VERSIONS
            else DEFAULT_PROTOCOL_VERSION
        )
        return {
            "jsonrpc": "2.0",
            "id": req_id,
            "result": {
                "protocolVersion": negotiated_version,
                "capabilities": {"tools": {}},
                "serverInfo": SERVER_INFO,
                "instructions": SERVER_INSTRUCTIONS,
            },
        }

    if method == "ping":
        return {"jsonrpc": "2.0", "id": req_id, "result": {}}

    if method == "tools/list":
        return {"jsonrpc": "2.0", "id": req_id, "result": {"tools": TOOLS}}

    if method == "tools/call":
        tool_name = params.get("name", "")
        tool_args = params.get("arguments") or {}
        try:
            result = dispatch_tool(get_client(), tool_name, tool_args)
            return {
                "jsonrpc": "2.0",
                "id": req_id,
                "result": {
                    "content": [{"type": "text", "text": json.dumps(result, indent=2)}],
                    "isError": False,
                },
            }
        except Exception as exc:
            return {
                "jsonrpc": "2.0",
                "id": req_id,
                "result": {
                    "content": [{"type": "text", "text": f"Error: {exc}"}],
                    "isError": True,
                },
            }

    return {
        "jsonrpc": "2.0",
        "id": req_id,
        "error": {"code": -32601, "message": f"Method not found: {method}"},
    }


def main():
    """Main stdio loop: read one JSON-RPC message per line until EOF."""
    # Defer OpenSearchClient creation until the first tools/call so initialize/tools/list
    # succeed even before .env is configured (and missing creds return a clean tool error).
    client_box = [None]

    def get_client():
        if client_box[0] is None:
            client_box[0] = OpenSearchClient()
        return client_box[0]

    for raw_line in sys.stdin:
        line = raw_line.strip()
        if not line:
            continue
        try:
            request = json.loads(line)
        except json.JSONDecodeError as exc:
            send_message({
                "jsonrpc": "2.0",
                "id": None,
                "error": {"code": -32700, "message": f"Parse error: {exc}"},
            })
            continue

        response = handle_request(get_client, request)
        if response is not None:
            send_message(response)


if __name__ == "__main__":
    main()

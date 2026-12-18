#!/usr/bin/env bash
# Example 2: Drive the stdio MCP server directly from bash.
#
# Stdio MCP is just newline-delimited JSON-RPC 2.0 on stdin/stdout — pipe raw
# frames through `examples/_mcp_stdio.py` (keeps stdin open until replies arrive,
# then closes cleanly with no `sleep` hacks). Pipe output into `jq .` if desired.
#
# Run:
#   bash examples/02_call_from_cli.sh

set -euo pipefail
cd "$(dirname "$0")/.."

PYTHON="${PYTHON:-python3}"
[[ -x ".venv/bin/python" ]] && PYTHON=".venv/bin/python"

INIT='{"jsonrpc":"2.0","id":1,"method":"initialize","params":{"protocolVersion":"2024-11-05","capabilities":{},"clientInfo":{"name":"example-02-cli","version":"0.1.0"}}}'
READY='{"jsonrpc":"2.0","method":"notifications/initialized"}'

mcp_call() {
  printf '%s\n' "$INIT" "$READY" "$1" | "$PYTHON" examples/_mcp_stdio.py | tail -n 1
}

echo "=== 1. List available MCP tools ==="
mcp_call '{"jsonrpc":"2.0","id":2,"method":"tools/list"}'

echo
echo "=== 2. Summarize accessible indices ==="
mcp_call '{"jsonrpc":"2.0","id":2,"method":"tools/call","params":{"name":"summarize_indices","arguments":{}}}' \
  | "$PYTHON" -c 'import json,sys; d=json.loads(json.loads(sys.stdin.read())["result"]["content"][0]["text"]); print(d["accessible_index_count"], "indices,", d["totals"]["primary_size"])'

echo
echo "=== 3. Last 24h ingestion volume ==="
mcp_call '{"jsonrpc":"2.0","id":2,"method":"tools/call","params":{"name":"summarize_ingestion","arguments":{"start":"now-24h","end":"now"}}}' \
  | "$PYTHON" -c 'import json,sys; t=json.loads(json.loads(sys.stdin.read())["result"]["content"][0]["text"])["totals"]; print(t["docs_ingested"], "docs,", t["estimated_primary_size"])'

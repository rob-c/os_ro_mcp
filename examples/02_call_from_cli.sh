#!/usr/bin/env bash
# Example 2: Calling the stateless MCP server directly from the command line.
#
# Because MCP over stdio is newline-delimited JSON-RPC 2.0 on stdin/stdout,
# you can pipe JSON lines directly into `server.py` — no HTTP server or
# special client required!
#
# Works with both `uv sync` and `python3 -m venv .venv && .venv/bin/pip install -r requirements.txt`
# (or an active conda/venv Python with requirements.txt installed).
#
# Run:
#   bash examples/02_call_from_cli.sh
#
# Tip: pipe any command below through `| jq .` for pretty-printed JSON.

set -euo pipefail
cd "$(dirname "$0")/.."

if [[ -x ".venv/bin/python" ]]; then
  PYTHON=".venv/bin/python"
else
  PYTHON="${PYTHON:-python3}"
fi

INIT_MSG='{"jsonrpc":"2.0","id":1,"method":"initialize","params":{"protocolVersion":"2024-11-05","capabilities":{},"clientInfo":{"name":"example-02-cli","version":"0.1.0"}}}'
READY_MSG='{"jsonrpc":"2.0","method":"notifications/initialized"}'

echo "=== 1. Handshake + list available MCP tools ==="
(
  printf '%s\n' \
    "$INIT_MSG" \
    "$READY_MSG" \
    '{"jsonrpc":"2.0","id":2,"method":"tools/list"}'
  sleep 10
) | "$PYTHON" server.py | head -n 2

echo
echo "=== 2. Summarize accessible indices + list DUNE dashboards ==="
(
  printf '%s\n' \
    "$INIT_MSG" \
    "$READY_MSG" \
    '{"jsonrpc":"2.0","id":2,"method":"tools/call","params":{"name":"summarize_indices","arguments":{}}}' \
    '{"jsonrpc":"2.0","id":3,"method":"tools/call","params":{"name":"list_dashboards_and_visualizations","arguments":{"tenant":"dune","object_type":"dashboard","limit":5}}}'
  sleep 30
) | "$PYTHON" server.py | head -n 3 | "$PYTHON" -c '
import orjson, sys
for line in sys.stdin:
    msg = orjson.loads(line)
    if msg.get("id") == 2:
        data = orjson.loads(msg["result"]["content"][0]["text"])
        print("Index summary:", data["accessible_index_count"], "indices,", data["totals"]["primary_size"])
    elif msg.get("id") == 3:
        data = orjson.loads(msg["result"]["content"][0]["text"])
        print("DUNE dashboards:", data["total_matching"], "found; first 3:", [x["title"] for x in data["items"][:3]])
'

echo
echo "=== 3. One-liner: How much data was ingested in the last 24h? ==="
(
  printf '%s\n' \
    "$INIT_MSG" \
    "$READY_MSG" \
    '{"jsonrpc":"2.0","id":2,"method":"tools/call","params":{"name":"summarize_ingestion","arguments":{"start":"now-24h","end":"now"}}}'
  sleep 30
) | "$PYTHON" server.py | head -n 2

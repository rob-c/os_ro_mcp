#!/usr/bin/env bash
# Example 2: Driving the MCP server directly from bash.
#
# Stdio MCP is just newline-delimited JSON-RPC 2.0 on stdin/stdout — so you can
# pipe raw frames straight into `python3 server.py` to debug tools or inspect
# the exact wire traffic an AI client exchanges under the hood.
#
# Run:
#   bash examples/02_call_from_cli.sh
#
# (Pipe any individual `python3 server.py` call through `jq .` to pretty-print.)

set -euo pipefail
cd "$(dirname "$0")/.."

echo "=== 1. Handshake + list available MCP tools ==="
python3 server.py <<'EOF'
{"jsonrpc":"2.0","id":1,"method":"initialize","params":{"protocolVersion":"2024-11-05"}}
{"jsonrpc":"2.0","method":"notifications/initialized"}
{"jsonrpc":"2.0","id":2,"method":"tools/list"}
EOF

echo
echo "=== 2. Summarize accessible indices + list DUNE dashboards ==="
# Each response is one JSON-RPC line; here we pull the inner tool JSON text with python3 (or jq).
python3 server.py <<'EOF' | python3 -c '
import json, sys
for line in sys.stdin:
    msg = json.loads(line)
    if msg.get("id") == 2:
        data = json.loads(msg["result"]["content"][0]["text"])
        print("Index summary:", data["accessible_index_count"], "indices,", data["totals"]["primary_size"])
    elif msg.get("id") == 3:
        data = json.loads(msg["result"]["content"][0]["text"])
        print("DUNE dashboards:", data["total_matching"], "found; first 3:", [x["title"] for x in data["items"][:3]])
'
{"jsonrpc":"2.0","id":1,"method":"initialize","params":{"protocolVersion":"2024-11-05"}}
{"jsonrpc":"2.0","id":2,"method":"tools/call","params":{"name":"summarize_indices","arguments":{}}}
{"jsonrpc":"2.0","id":3,"method":"tools/call","params":{"name":"list_dashboards_and_visualizations","arguments":{"tenant":"dune","object_type":"dashboard","limit":5}}}
EOF

echo
echo "=== 3. One-liner: How much data was ingested in the last 24h? ==="
printf '%s\n' \
  '{"jsonrpc":"2.0","id":1,"method":"initialize","params":{"protocolVersion":"2024-11-05"}}' \
  '{"jsonrpc":"2.0","id":2,"method":"tools/call","params":{"name":"summarize_ingestion","arguments":{"start":"now-24h","end":"now"}}}' \
  | python3 server.py \
  | tail -n 1 \
  | python3 -c 'import json, sys; print(json.loads(sys.stdin.read())["result"]["content"][0]["text"])'

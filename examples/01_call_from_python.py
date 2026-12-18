#!/usr/bin/env python3
"""
Example 1: Driving the MCP server from plain Python (no MCP SDK required).

An MCP host (Pi, Claude, Codex, or this script) is just a process that:
  1. Spawns `server.py` with stdin/stdout pipes.
  2. Exchanges newline-delimited JSON-RPC 2.0 (`initialize` -> `tools/list` -> `tools/call`).
  3. Closes stdin so the stateless server exits cleanly.

Run:
  uv run python examples/01_call_from_python.py
  # or with a classic venv / pip install -r requirements.txt:
  .venv/bin/python examples/01_call_from_python.py
"""

import json
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SERVER = ROOT / "server.py"


class SimpleMCPClient:
    """Minimal stdio MCP client speaking raw JSON-RPC 2.0 over subprocess pipes."""

    def __init__(self, command):
        self._proc = subprocess.Popen(
            command,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            # Keep stderr separate from stdout so retry logs never corrupt JSON-RPC framing.
            stderr=sys.stderr,
            text=True,
        )
        self._next_id = 1

    def send_notification(self, method, params=None):
        msg = {"jsonrpc": "2.0", "method": method}
        if params is not None:
            msg["params"] = params
        self._proc.stdin.write(json.dumps(msg) + "\n")
        self._proc.stdin.flush()

    def request(self, method, params=None):
        req_id = self._next_id
        self._next_id += 1
        msg = {"jsonrpc": "2.0", "id": req_id, "method": method}
        if params is not None:
            msg["params"] = params
        self._proc.stdin.write(json.dumps(msg) + "\n")
        self._proc.stdin.flush()

        line = self._proc.stdout.readline()
        if not line:
            raise RuntimeError("MCP server closed stdout unexpectedly.")
        return json.loads(line)

    def call_tool(self, name, arguments=None):
        resp = self.request("tools/call", {"name": name, "arguments": arguments or {}})
        result = resp["result"]
        text = result["content"][0]["text"]
        if result.get("isError"):
            raise RuntimeError(text)
        return json.loads(text)

    def close(self):
        self._proc.stdin.close()
        self._proc.wait(timeout=5)


def main():
    mcp = SimpleMCPClient([sys.executable, str(SERVER)])
    try:
        # 1. MCP Handshake (spec-compliant initialize + notifications/initialized)
        init = mcp.request(
            "initialize",
            {
                "protocolVersion": "2024-11-05",
                "capabilities": {},
                "clientInfo": {"name": "example-01-python", "version": "0.1.0"},
            },
        )
        mcp.send_notification("notifications/initialized")
        print("Connected to:", init["result"]["serverInfo"])

        # 2. Discover tools advertised by the server
        tools = mcp.request("tools/list")["result"]["tools"]
        print("Available tools:", [t["name"] for t in tools])

        # 3. Call `summarize_indices`
        summary = mcp.call_tool("summarize_indices")
        print(
            f"\nIndices: {summary['accessible_index_count']} accessible "
            f"across {summary['family_count']} families "
            f"(primary={summary['totals']['primary_size']})"
        )
        for fam in summary["families"][:5]:
            print(f"  - {fam['family']}: {fam['primary_size']} ({fam['docs']:,} docs)")

        # 4. Call `list_dashboards_and_visualizations`
        dash = mcp.call_tool(
            "list_dashboards_and_visualizations",
            {"tenant": "dune", "object_type": "dashboard", "limit": 5},
        )
        print(f"\nDUNE dashboards ({dash['total_matching']} total, showing first 5):")
        for item in dash["items"]:
            print(f"  - [{item['id']}] {item['title']}")

        # 5. Call `summarize_ingestion` for the last 24 hours
        ing = mcp.call_tool("summarize_ingestion", {"start": "now-24h", "end": "now"})
        print(
            f"\nLast 24h ingestion: {ing['totals']['docs_ingested']:,} docs "
            f"(~{ing['totals']['estimated_primary_size']} primary)"
        )
        for fam in ing["by_family"][:5]:
            print(f"  - {fam['family']}: {fam['docs_ingested']:,} docs (~{fam['estimated_primary_size']})")
    finally:
        mcp.close()


if __name__ == "__main__":
    main()

"""Shared stdio MCP client helper used by the Python examples (~50 LoC)."""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
SERVER = ROOT / "server.py"


class SimpleMCPClient:
    """Minimal stdio MCP client speaking raw newline-delimited JSON-RPC 2.0."""

    def __init__(self, command: list[str]) -> None:
        self._proc = subprocess.Popen(
            command,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=sys.stderr,  # keep logs off stdout so JSON-RPC framing stays intact
            text=True,
        )
        self._next_id = 1
        self.server_info: dict[str, Any] = {}

    @classmethod
    def connect(cls, client_name: str = "os-ro-mcp-example") -> "SimpleMCPClient":
        """Spawn `server.py` and complete the MCP initialize handshake."""
        client = cls([sys.executable, str(SERVER)])
        init = client.request(
            "initialize",
            {
                "protocolVersion": "2024-11-05",
                "capabilities": {},
                "clientInfo": {"name": client_name, "version": "0.1.0"},
            },
        )
        client.server_info = init["result"]["serverInfo"]
        client.notify("notifications/initialized")
        return client

    def __enter__(self) -> "SimpleMCPClient":
        return self

    def __exit__(self, *_: Any) -> None:
        self.close()

    def notify(self, method: str, params: dict[str, Any] | None = None) -> None:
        msg: dict[str, Any] = {"jsonrpc": "2.0", "method": method}
        if params is not None:
            msg["params"] = params
        assert self._proc.stdin is not None
        self._proc.stdin.write(json.dumps(msg) + "\n")
        self._proc.stdin.flush()

    def request(self, method: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
        req_id = self._next_id
        self._next_id += 1
        msg: dict[str, Any] = {"jsonrpc": "2.0", "id": req_id, "method": method}
        if params is not None:
            msg["params"] = params
        assert self._proc.stdin is not None and self._proc.stdout is not None
        self._proc.stdin.write(json.dumps(msg) + "\n")
        self._proc.stdin.flush()
        line = self._proc.stdout.readline()
        if not line:
            raise RuntimeError("MCP server closed stdout unexpectedly.")
        return json.loads(line)

    def list_tools(self) -> list[dict[str, Any]]:
        return self.request("tools/list")["result"]["tools"]

    def call_tool_text(self, name: str, arguments: dict[str, Any] | None = None) -> str:
        result = self.request("tools/call", {"name": name, "arguments": arguments or {}})["result"]
        text = result["content"][0]["text"]
        if result.get("isError"):
            raise RuntimeError(text)
        return text

    def call_tool(self, name: str, arguments: dict[str, Any] | None = None) -> Any:
        return json.loads(self.call_tool_text(name, arguments))

    def close(self) -> None:
        if self._proc.stdin and not self._proc.stdin.closed:
            self._proc.stdin.close()
        self._proc.wait(timeout=5)


if __name__ == "__main__":
    # CLI helper used by `02_call_from_cli.sh`: pipes raw JSON-RPC lines from stdin
    # into `server.py`, prints each response, and closes stdin cleanly (no sleep hacks).
    raw_lines = [line.strip() for line in sys.stdin if line.strip()]
    expected_replies = sum(1 for line in raw_lines if "id" in json.loads(line))
    proc = subprocess.Popen(
        [sys.executable, str(SERVER)],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=sys.stderr,
        text=True,
    )
    assert proc.stdin is not None and proc.stdout is not None
    proc.stdin.write("\n".join(raw_lines) + "\n")
    proc.stdin.flush()
    for _ in range(expected_replies):
        sys.stdout.write(proc.stdout.readline())
    proc.stdin.close()
    proc.wait(timeout=5)

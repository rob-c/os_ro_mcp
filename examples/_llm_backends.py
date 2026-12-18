"""Tiny LLM adapters for Example 3: OpenAI-compatible HTTP + offline --demo stand-in."""

from __future__ import annotations

import json
import os
import urllib.request
from typing import Any


def mcp_tools_to_openai(mcp_tools: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Convert MCP `tools/list` entries into OpenAI Chat Completions `tools` format."""
    return [
        {
            "type": "function",
            "function": {
                "name": t["name"],
                "description": t.get("description", ""),
                "parameters": t.get("inputSchema", {"type": "object", "properties": {}}),
            },
        }
        for t in mcp_tools
    ]


def call_openai_llm(messages: list[dict[str, Any]], tools: list[dict[str, Any]]) -> dict[str, Any]:
    """Call an OpenAI-compatible `/chat/completions` endpoint using stdlib urllib."""
    api_key = os.environ.get("OPENAI_API_KEY", "")
    base_url = os.environ.get("OPENAI_BASE_URL", "https://api.openai.com/v1").rstrip("/")
    model = os.environ.get("OPENAI_MODEL", "gpt-4o-mini")
    if not api_key:
        raise RuntimeError("Set OPENAI_API_KEY (or pass --demo to run without an external LLM).")

    body = json.dumps({"model": model, "messages": messages, "tools": tools}).encode("utf-8")
    req = urllib.request.Request(
        f"{base_url}/chat/completions",
        data=body,
        headers={"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"},
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=60) as resp:
        return json.loads(resp.read().decode("utf-8"))["choices"][0]["message"]


def call_demo_llm(messages: list[dict[str, Any]], _tools: list[dict[str, Any]]) -> dict[str, Any]:
    """Deterministic LLM stand-in so you can trace real MCP calls with no API key."""
    tool_results = [m for m in messages if m.get("role") == "tool"]
    if not tool_results:
        return {
            "role": "assistant",
            "content": None,
            "tool_calls": [
                {"id": "call_1", "type": "function", "function": {"name": "summarize_indices", "arguments": "{}"}},
                {
                    "id": "call_2",
                    "type": "function",
                    "function": {"name": "summarize_ingestion", "arguments": '{"start":"now-24h","end":"now"}'},
                },
            ],
        }

    idx = json.loads(tool_results[0]["content"])
    ing = json.loads(tool_results[1]["content"])
    top = ", ".join(f"{f['family']} ({f['primary_size']})" for f in idx["families"][:3])
    return {
        "role": "assistant",
        "content": (
            f"DUNE OpenSearch Summary (from live MCP tool calls):\n"
            f"- Accessible indices: {idx['accessible_index_count']} across {idx['family_count']} families\n"
            f"- Total primary size: {idx['totals']['primary_size']} (with replicas: {idx['totals']['total_size_with_replicas']})\n"
            f"- Largest families: {top}\n"
            f"- Last 24h ingested: {ing['totals']['docs_ingested']:,} docs "
            f"(~{ing['totals']['estimated_primary_size']} primary across {len(ing['by_family'])} active families)"
        ),
    }

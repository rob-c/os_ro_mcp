#!/usr/bin/env python3
"""
Example 3: What an LLM agent actually does to trigger MCP tools.

There is no hidden framework magic inside hosts like Pi, Claude Code, or Codex.
The entire tool-use loop is ~40 lines of glue:
  1. Spawn `server.py` and pull tool JSON Schemas dynamically via `tools/list`.
  2. Send the user prompt + SKILL.md context + tool schemas to an LLM.
  3. Whenever the LLM returns `tool_calls`, execute them against `server.py`
     over stdio (`tools/call`) and append the JSON results back into `messages`.
  4. Loop until the LLM produces a final answer.

Usage:
  # Simulated LLM turn (no API key needed; still makes real MCP calls to OpenSearch):
  uv run python examples/03_call_from_llm_agent.py --demo
  # or with a classic venv / pip install -r requirements.txt:
  .venv/bin/python examples/03_call_from_llm_agent.py --demo

  # Live LLM via OpenAI or any OpenAI-compatible server (Ollama, vLLM, LiteLLM):
  OPENAI_API_KEY=sk-... uv run python examples/03_call_from_llm_agent.py \
    "How much data was ingested in the last 24hr for DUNE?"
  OPENAI_BASE_URL=http://localhost:11434/v1 OPENAI_API_KEY=ollama OPENAI_MODEL=llama3.1 \
    uv run python examples/03_call_from_llm_agent.py "Summarize the DUNE data in OS"
"""

import importlib.util
import json
import os
import sys
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SERVER = ROOT / "server.py"
SKILL_PATH = ROOT / ".agents" / "skills" / "opensearch-dune" / "SKILL.md"


def load_mcp_client_class():
    """Reuse SimpleMCPClient from Example 1 to avoid duplicating the stdio helper."""
    spec = importlib.util.spec_from_file_location("ex1", Path(__file__).parent / "01_call_from_python.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod.SimpleMCPClient


def mcp_tools_to_openai_tools(mcp_tools):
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


def call_openai_compatible_llm(messages, tools):
    """Call an OpenAI-compatible /chat/completions endpoint using only stdlib urllib."""
    api_key = os.environ.get("OPENAI_API_KEY", "")
    base_url = os.environ.get("OPENAI_BASE_URL", "https://api.openai.com/v1").rstrip("/")
    model = os.environ.get("OPENAI_MODEL", "gpt-4o-mini")
    if not api_key:
        raise RuntimeError(
            "Set OPENAI_API_KEY (or pass --demo to run without an external LLM)."
        )

    payload = json.dumps({"model": model, "messages": messages, "tools": tools}).encode("utf-8")
    req = urllib.request.Request(
        f"{base_url}/chat/completions",
        data=payload,
        headers={
            "Authorization": f"Bearer {api_key}",
            "Content-Type": "application/json",
        },
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=60) as resp:
        data = json.loads(resp.read().decode("utf-8"))
    return data["choices"][0]["message"]


def call_demo_llm(messages, tools):
    """
    Deterministic stand-in for an LLM so you can trace the full tool-calling
    loop without an API key (still runs real MCP calls against OpenSearch).
    """
    tool_results = [m for m in messages if m.get("role") == "tool"]
    if not tool_results:
        return {
            "role": "assistant",
            "content": None,
            "tool_calls": [
                {
                    "id": "call_1",
                    "type": "function",
                    "function": {"name": "summarize_indices", "arguments": "{}"},
                },
                {
                    "id": "call_2",
                    "type": "function",
                    "function": {
                        "name": "summarize_ingestion",
                        "arguments": json.dumps({"start": "now-24h", "end": "now"}),
                    },
                },
            ],
        }

    idx = json.loads(tool_results[0]["content"])
    ing = json.loads(tool_results[1]["content"])
    top_fams = ", ".join(f"{f['family']} ({f['primary_size']})" for f in idx["families"][:3])
    return {
        "role": "assistant",
        "content": (
            f"DUNE OpenSearch Summary (from live MCP tool calls):\n"
            f"- Accessible indices: {idx['accessible_index_count']} across {idx['family_count']} families\n"
            f"- Total primary size: {idx['totals']['primary_size']} "
            f"(with replicas: {idx['totals']['total_size_with_replicas']})\n"
            f"- Largest families: {top_fams}\n"
            f"- Last 24h ingested: {ing['totals']['docs_ingested']:,} docs "
            f"(~{ing['totals']['estimated_primary_size']} primary across {len(ing['by_family'])} active families)"
        ),
    }


def run_agent(prompt, demo=False):
    SimpleMCPClient = load_mcp_client_class()
    mcp = SimpleMCPClient([sys.executable, str(SERVER)])
    try:
        # Step 1: Connect to MCP server and fetch tool schemas dynamically
        mcp.request(
            "initialize",
            {
                "protocolVersion": "2024-11-05",
                "capabilities": {},
                "clientInfo": {"name": "example-03-agent", "version": "0.1.0"},
            },
        )
        mcp.send_notification("notifications/initialized")
        mcp_tools = mcp.request("tools/list")["result"]["tools"]
        llm_tools = mcp_tools_to_openai_tools(mcp_tools)

        # Step 2: Seed system prompt with SKILL.md (the same pattern Pi uses!)
        skill_text = SKILL_PATH.read_text(encoding="utf-8") if SKILL_PATH.is_file() else ""
        messages = [
            {"role": "system", "content": f"You are a helpful assistant.\n\n{skill_text}"},
            {"role": "user", "content": prompt},
        ]

        llm_fn = call_demo_llm if demo else call_openai_compatible_llm
        print(f"User: {prompt}\n")

        # Step 3 & 4: Agent tool-calling loop
        for step in range(1, 6):
            assistant_msg = llm_fn(messages, llm_tools)
            messages.append(assistant_msg)

            tool_calls = assistant_msg.get("tool_calls") or []
            if not tool_calls:
                print(f"Assistant (final answer):\n{assistant_msg.get('content', '')}")
                return

            for call in tool_calls:
                fn_name = call["function"]["name"]
                fn_args = json.loads(call["function"].get("arguments") or "{}")
                print(f"[step {step}] LLM requested MCP tool -> {fn_name}({json.dumps(fn_args)})")

                # Execute the real MCP tool over stdio!
                mcp_resp = mcp.request("tools/call", {"name": fn_name, "arguments": fn_args})
                tool_text = mcp_resp["result"]["content"][0]["text"]
                print(f"[step {step}] MCP returned {len(tool_text)} chars")

                messages.append({
                    "role": "tool",
                    "tool_call_id": call["id"],
                    "content": tool_text,
                })
    finally:
        mcp.close()


if __name__ == "__main__":
    demo_mode = "--demo" in sys.argv
    args = [a for a in sys.argv[1:] if a != "--demo"]
    user_prompt = (
        " ".join(args)
        if args
        else "Summarize the DUNE data in OS and tell me how much was ingested in the last 24hr."
    )
    run_agent(user_prompt, demo=demo_mode)

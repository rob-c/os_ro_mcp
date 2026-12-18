#!/usr/bin/env python3
"""
Example 3: The ~35-line tool-calling loop an LLM agent runs over stdio MCP.

Transport plumbing lives in `_mcp_stdio.py`; LLM HTTP/demo adapters live in `_llm_backends.py`.

Run:
  uv run python examples/03_call_from_llm_agent.py --demo
  OPENAI_API_KEY=sk-... uv run python examples/03_call_from_llm_agent.py "How much data was ingested in the last 24hr for DUNE?"
"""

from __future__ import annotations

import json
import sys

from _llm_backends import call_demo_llm, call_openai_llm, mcp_tools_to_openai
from _mcp_stdio import ROOT, SimpleMCPClient

SKILL_PATH = ROOT / ".agents" / "skills" / "opensearch-dune" / "SKILL.md"


def run_agent(prompt: str, demo: bool = False) -> None:
    llm_fn = call_demo_llm if demo else call_openai_llm
    skill_text = SKILL_PATH.read_text(encoding="utf-8") if SKILL_PATH.is_file() else ""

    with SimpleMCPClient.connect("example-03-agent") as mcp:
        llm_tools = mcp_tools_to_openai(mcp.list_tools())
        messages: list[dict] = [
            {"role": "system", "content": f"You are a helpful assistant.\n\n{skill_text}"},
            {"role": "user", "content": prompt},
        ]
        print(f"User: {prompt}\n")

        for step in range(1, 6):
            reply = llm_fn(messages, llm_tools)
            messages.append(reply)

            tool_calls = reply.get("tool_calls") or []
            if not tool_calls:
                print(f"Assistant (final answer):\n{reply.get('content', '')}")
                return

            for call in tool_calls:
                name = call["function"]["name"]
                args = json.loads(call["function"].get("arguments") or "{}")
                print(f"[step {step}] LLM requested MCP tool -> {name}({json.dumps(args)})")

                # Forward the tool call over stdio and feed its JSON back to the LLM.
                tool_text = mcp.call_tool_text(name, args)
                print(f"[step {step}] MCP returned {len(tool_text)} chars")
                messages.append({"role": "tool", "tool_call_id": call["id"], "content": tool_text})


if __name__ == "__main__":
    demo_mode = "--demo" in sys.argv
    extra = [a for a in sys.argv[1:] if a != "--demo"]
    question = " ".join(extra) or "Summarize the DUNE data in OS and tell me how much was ingested in the last 24hr."
    run_agent(question, demo=demo_mode)

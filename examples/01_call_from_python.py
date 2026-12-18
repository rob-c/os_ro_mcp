#!/usr/bin/env python3
"""
Example 1: Drive the MCP server from plain Python (see `_mcp_stdio.py` for transport glue).

Run:
  uv run python examples/01_call_from_python.py
  .venv/bin/python examples/01_call_from_python.py
"""

from _mcp_stdio import SimpleMCPClient


def main() -> None:
    with SimpleMCPClient.connect("example-01-python") as mcp:
        print("Connected to:", mcp.server_info)
        print("Available tools:", [t["name"] for t in mcp.list_tools()])

        # 1. Accessible index families & storage totals
        summary = mcp.call_tool("summarize_indices")
        print(
            f"\nIndices: {summary['accessible_index_count']} accessible across "
            f"{summary['family_count']} families (primary={summary['totals']['primary_size']})"
        )
        for fam in summary["families"][:5]:
            print(f"  - {fam['family']}: {fam['primary_size']} ({fam['docs']:,} docs)")

        # 2. DUNE dashboards
        dash = mcp.call_tool(
            "list_dashboards_and_visualizations",
            {"tenant": "dune", "object_type": "dashboard", "limit": 5},
        )
        print(f"\nDUNE dashboards ({dash['total_matching']} total, showing first 5):")
        for item in dash["items"]:
            print(f"  - [{item['id']}] {item['title']}")

        # 3. Last 24h ingestion volume
        ing = mcp.call_tool("summarize_ingestion", {"start": "now-24h", "end": "now"})
        print(
            f"\nLast 24h ingestion: {ing['totals']['docs_ingested']:,} docs "
            f"(~{ing['totals']['estimated_primary_size']} primary)"
        )
        for fam in ing["by_family"][:5]:
            print(f"  - {fam['family']}: {fam['docs_ingested']:,} docs (~{fam['estimated_primary_size']})")


if __name__ == "__main__":
    main()

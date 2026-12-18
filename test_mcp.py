#!/usr/bin/env python3
"""
Tests for os-ro-mcp (pytest + optional live OpenSearch integration checks):
  - Pydantic settings & SecretStr password masking
  - orjson serializer & query/index sanitizers
  - opensearch-py client configuration (retries, TLS, serializer) & aggregation logic
  - End-to-end stdio MCP protocol test against FastMCP (`server.py`)

Usage:
  uv run pytest                 # offline unit + stdio protocol tests
  uv run python test_mcp.py --live  # offline tests + live cluster MCP checks
"""

from __future__ import annotations

import sys
from pathlib import Path
from unittest import mock

import anyio
import orjson
import pytest
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client
from opensearchpy import SerializationError
from pydantic import SecretStr, ValidationError

from opensearch_client import (
    RETRYABLE_HTTP_CODES,
    OpenSearchClient,
    OpenSearchSettings,
    OrjsonSerializer,
    sanitize_index_name,
    sanitize_query_json,
)

SERVER_PATH = Path(__file__).resolve().parent / "server.py"


# ---------------------------------------------------------------------------
# Settings & SecretStr protection
# ---------------------------------------------------------------------------


def test_settings_masks_password_in_repr():
    settings = OpenSearchSettings(
        _env_file=None,
        os_cluster="https://example.invalid",
        os_user="readonly_user",
        os_pass=SecretStr("super-secret-value"),
    )
    assert "super-secret-value" not in repr(settings)
    assert "super-secret-value" not in str(settings)
    assert settings.os_pass.get_secret_value() == "super-secret-value"


def test_settings_rejects_invalid_url_and_empty_password():
    with pytest.raises(ValidationError):
        OpenSearchSettings(
            _env_file=None,
            os_cluster="not-a-url",
            os_user="u",
            os_pass=SecretStr("p"),
        )
    with pytest.raises(ValidationError):
        OpenSearchSettings(
            _env_file=None,
            os_cluster="https://example.invalid",
            os_user="u",
            os_pass=SecretStr(""),
        )


# ---------------------------------------------------------------------------
# orjson serializer & sanitizers
# ---------------------------------------------------------------------------


def test_orjson_serializer_round_trip_and_errors():
    ser = OrjsonSerializer()
    encoded = ser.dumps({"size": 0, "query": {"match_all": {}}})
    assert isinstance(encoded, str)
    assert ser.loads(encoded) == {"size": 0, "query": {"match_all": {}}}
    with pytest.raises(SerializationError):
        ser.loads("{bad json")


def test_sanitize_query_json_size_cap_and_control_chars():
    q = sanitize_query_json({"size": 99999, "query": {"match_all": {}}}, max_size=50)
    assert q["size"] == 50

    cleaned = sanitize_query_json('{"query": {"term": {"host": "abc\\u0000def\\u0007"}}}')
    assert cleaned["query"]["term"]["host"] == "abcdef"


@pytest.mark.parametrize(
    "bad_query",
    [
        {"query": {"script": {"script": "doc['x'].value > 1"}}},
        {"delete_by_query": {"match_all": {}}},
        {"script_fields": {"x": {}}},
        "{not valid json",
        "[1, 2, 3]",
    ],
)
def test_sanitize_query_json_rejects_unsafe_or_invalid(bad_query):
    with pytest.raises(ValueError):
        sanitize_query_json(bad_query)


def test_sanitize_query_json_blocks_deep_nesting():
    nested: dict = {}
    cur = nested
    for _ in range(25):
        cur["a"] = {}
        cur = cur["a"]
    with pytest.raises(ValueError, match="max nesting depth"):
        sanitize_query_json(nested, max_depth=20)


def test_sanitize_index_name():
    assert sanitize_index_name("rucio_dids-os-*") == "rucio_dids-os-*"
    assert sanitize_index_name("*,-.*") == "*,-.*"
    for bad in ("", "../_cluster", "foo/bar", "idx?pretty=true", "idx with spaces"):
        with pytest.raises(ValueError):
            sanitize_index_name(bad)


# ---------------------------------------------------------------------------
# opensearch-py client wiring & Pydantic response parsing
# ---------------------------------------------------------------------------


def test_opensearch_client_configures_retries_tls_and_orjson():
    settings = OpenSearchSettings(
        _env_file=None,
        os_cluster="https://example.invalid/",
        os_user="ro_user",
        os_pass=SecretStr("ro_pass"),
    )
    with mock.patch("opensearch_client.OpenSearch") as mock_os:
        OpenSearchClient(settings=settings, timeout=45, max_retries=3)

    mock_os.assert_called_once()
    kwargs = mock_os.call_args.kwargs
    assert kwargs["hosts"] == ["https://example.invalid"]
    assert kwargs["http_auth"] == ("ro_user", "ro_pass")
    assert kwargs["use_ssl"] is True
    assert kwargs["verify_certs"] is True
    assert kwargs["timeout"] == 45
    assert kwargs["max_retries"] == 3
    assert kwargs["retry_on_timeout"] is True
    assert kwargs["retry_on_status"] == RETRYABLE_HTTP_CODES
    assert isinstance(kwargs["serializer"], OrjsonSerializer)


def test_summarize_indices_and_ingestion_with_mocked_opensearch_py():
    fake_os = mock.MagicMock()
    fake_os.indices.resolve_index.return_value = {
        "indices": [
            {"name": "rucio_dids-os-2026.12.17", "aliases": []},
            {"name": "rucio_dids-os-2026.12.18", "aliases": []},
            {"name": ".kibana_1", "aliases": []},
        ]
    }
    fake_os.indices.stats.return_value = {
        "indices": {
            "rucio_dids-os-2026.12.17": {
                "primaries": {"docs": {"count": 100}, "store": {"size_in_bytes": 1000}},
                "total": {"store": {"size_in_bytes": 2000}},
            },
            "rucio_dids-os-2026.12.18": {
                "primaries": {"docs": {"count": 200}, "store": {"size_in_bytes": 4000}},
                "total": {"store": {"size_in_bytes": 8000}},
            },
        }
    }
    fake_os.search.return_value = {
        "took": 12,
        "aggregations": {
            "by_index": {
                "buckets": [
                    {
                        "key": "rucio_dids-os-2026.12.18",
                        "doc_count": 50,
                        "field_sum": {"value": 2048.0},
                    }
                ]
            }
        },
    }

    settings = OpenSearchSettings(
        _env_file=None,
        os_cluster="https://example.invalid",
        os_user="ro_user",
        os_pass=SecretStr("ro_pass"),
    )
    client = OpenSearchClient(settings=settings, client=fake_os)

    summary = client.summarize_indices()
    assert summary["accessible_index_count"] == 2
    assert summary["family_count"] == 1
    assert summary["totals"]["docs"] == 300
    assert summary["totals"]["primary_bytes"] == 5000

    ing = client.summarize_ingestion(start="now-24h", end="now", sum_field="bytes")
    assert ing["totals"]["docs_ingested"] == 50
    assert ing["totals"]["estimated_primary_bytes"] == 1000
    assert ing["totals"]["sum_bytes"] == 2048.0
    assert ing["totals"]["sum_bytes_human"] == "2.00 KB"


def test_list_anomaly_detectors_uses_raw_transport():
    fake_os = mock.MagicMock()
    fake_os.transport.perform_request.return_value = {
        "hits": {
            "total": {"value": 1},
            "hits": [
                {
                    "_id": "det-1",
                    "_source": {
                        "name": "dune-ingest-rate",
                        "description": "Watch ingestd spikes",
                        "indices": ["ingestd-logs-*"],
                        "time_field": "@timestamp",
                        "last_update_time": 1700000000000,
                    },
                }
            ],
        }
    }
    settings = OpenSearchSettings(
        _env_file=None,
        os_cluster="https://example.invalid",
        os_user="ro_user",
        os_pass=SecretStr("ro_pass"),
    )
    client = OpenSearchClient(settings=settings, client=fake_os)

    result = client.list_anomaly_detectors(limit=25)
    fake_os.transport.perform_request.assert_called_once_with(
        "POST",
        "/_plugins/_anomaly_detection/detectors/_search",
        body={"size": 25, "query": {"match_all": {}}},
    )
    assert result["total"] == 1
    assert result["detectors"][0]["id"] == "det-1"
    assert result["detectors"][0]["name"] == "dune-ingest-rate"
    assert result["detectors"][0]["indices"] == ["ingestd-logs-*"]


# ---------------------------------------------------------------------------
# End-to-end stdio MCP protocol test (official MCP ClientSession + FastMCP)
# ---------------------------------------------------------------------------


def test_stdio_mcp_handshake_schemas_and_sanitizer():
    async def _run():
        params = StdioServerParameters(command=sys.executable, args=[str(SERVER_PATH)])
        async with stdio_client(params) as (read, write):
            async with ClientSession(read, write) as session:
                init_result = await session.initialize()
                tools_result = await session.list_tools()
                bad_call = await session.call_tool(
                    "query_opensearch",
                    {
                        "index": "dune_services",
                        "query_json": '{"script_fields": {"x": {}}}',
                    },
                )
                return init_result, tools_result, bad_call

    init_result, tools_result, bad_call = anyio.run(_run)

    assert init_result.serverInfo.name == "os-ro-mcp"
    assert init_result.instructions

    tools = tools_result.tools
    assert [t.name for t in tools] == [
        "summarize_indices",
        "list_dashboards_and_visualizations",
        "summarize_ingestion",
        "list_anomaly_detectors",
        "query_opensearch",
    ]

    # Verify cross-client compatibility: single primitive types (no union arrays / anyOf)
    # and read-only annotations on every tool.
    for tool in tools:
        assert tool.annotations is not None
        assert tool.annotations.readOnlyHint is True
        for prop_name, prop_schema in tool.inputSchema.get("properties", {}).items():
            assert isinstance(
                prop_schema.get("type"), str
            ), f"{tool.name}.{prop_name} must use a single JSON Schema type string"
            assert "anyOf" not in prop_schema

    # Sanitizer must block script_fields before touching OpenSearch or requiring .env!
    assert bad_call.isError is True
    assert "Blocked query key" in bad_call.content[0].text


def run_live_checks() -> None:
    """Exercise core MCP tools end-to-end against the real OpenSearch cluster in .env."""
    print("\n--- Running LIVE stdio MCP checks ---")

    async def _run_live():
        params = StdioServerParameters(command=sys.executable, args=[str(SERVER_PATH)])
        async with stdio_client(params) as (read, write):
            async with ClientSession(read, write) as session:
                await session.initialize()
                r_idx = await session.call_tool("summarize_indices", {})
                r_dash = await session.call_tool(
                    "list_dashboards_and_visualizations",
                    {"tenant": "dune", "object_type": "dashboard"},
                )
                r_ing = await session.call_tool(
                    "summarize_ingestion", {"start": "now-24h", "end": "now"}
                )
                r_search = await session.call_tool(
                    "query_opensearch",
                    {
                        "index": "dune_services",
                        "query_json": '{"size": 1, "query": {"match_all": {}}}',
                    },
                )
                return r_idx, r_dash, r_ing, r_search

    r_idx, r_dash, r_ing, r_search = anyio.run(_run_live)

    assert not r_idx.isError, r_idx.content[0].text
    idx_summary = orjson.loads(r_idx.content[0].text)
    print(
        f"[OK] summarize_indices: {idx_summary['accessible_index_count']} indices in "
        f"{idx_summary['family_count']} families, total primary size = "
        f"{idx_summary['totals']['primary_size']}"
    )

    assert not r_dash.isError, r_dash.content[0].text
    dash = orjson.loads(r_dash.content[0].text)
    print(
        f"[OK] list_dashboards_and_visualizations (dune dashboards): "
        f"{dash['total_matching']} matching, counts_by_tenant={dash['counts_by_tenant']}"
    )

    assert not r_ing.isError, r_ing.content[0].text
    ing = orjson.loads(r_ing.content[0].text)
    print(
        f"[OK] summarize_ingestion (last 24h): {ing['totals']['docs_ingested']:,} docs, "
        f"est. primary size = {ing['totals']['estimated_primary_size']} "
        f"({len(ing['by_family'])} active families)"
    )

    assert not r_search.isError, r_search.content[0].text
    search_res = orjson.loads(r_search.content[0].text)
    print(
        f"[OK] query_opensearch (dune_services): returned {len(search_res['hits']['hits'])} hit(s)"
    )


if __name__ == "__main__":
    live = "--live" in sys.argv
    exit_code = pytest.main([__file__, "-v"])
    if exit_code != 0:
        sys.exit(exit_code)
    if live:
        run_live_checks()

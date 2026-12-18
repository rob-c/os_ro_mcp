#!/usr/bin/env python3
"""
Tests for os-ro-mcp:
  - Offline unit tests (JSON sanitizer, index sanitizer, 3x retry logic, stdio MCP protocol)
  - Optional --live integration tests against the OpenSearch cluster in .env

Usage:
  python3 test_mcp.py          # offline tests only
  python3 test_mcp.py --live   # offline tests + live cluster MCP tool checks
"""

import io
import json
import os
import subprocess
import sys
import unittest
import urllib.error
from pathlib import Path
from unittest import mock

from opensearch_client import (
    OpenSearchClient,
    sanitize_index_name,
    sanitize_query_json,
)

SERVER_PATH = Path(__file__).resolve().parent / "server.py"


class TestSanitizers(unittest.TestCase):
    def test_valid_query_and_size_cap(self):
        q = sanitize_query_json({"size": 99999, "query": {"match_all": {}}}, max_size=50)
        self.assertEqual(q["size"], 50)

    def test_strips_control_characters(self):
        q = sanitize_query_json('{"query": {"term": {"host": "abc\\u0000def\\u0007"}}}')
        self.assertEqual(q["query"]["term"]["host"], "abcdef")

    def test_blocks_painless_script(self):
        with self.assertRaises(ValueError):
            sanitize_query_json({"query": {"script": {"script": "doc['x'].value > 1"}}})

    def test_blocks_delete_by_query(self):
        with self.assertRaises(ValueError):
            sanitize_query_json({"delete_by_query": {"match_all": {}}})

    def test_blocks_deep_nesting(self):
        nested = {}
        cur = nested
        for _ in range(25):
            cur["a"] = {}
            cur = cur["a"]
        with self.assertRaises(ValueError):
            sanitize_query_json(nested, max_depth=20)

    def test_rejects_invalid_json_string(self):
        with self.assertRaises(ValueError):
            sanitize_query_json("{not valid json")

    def test_index_name_sanitization(self):
        self.assertEqual(sanitize_index_name("rucio_dids-os-*"), "rucio_dids-os-*")
        self.assertEqual(sanitize_index_name("*,-.*"), "*,-.*")
        for bad in ("", "../_cluster", "foo/bar", "idx?pretty=true", "idx with spaces"):
            with self.assertRaises(ValueError):
                sanitize_index_name(bad)


class TestRetryLogic(unittest.TestCase):
    def _make_client(self):
        return OpenSearchClient(
            cluster="https://example.invalid",
            user="u",
            password="p",
            max_retries=3,
        )

    def test_retries_transient_503_and_succeeds_on_third_attempt(self):
        client = self._make_client()

        class FakeResp:
            def __enter__(self):
                return self

            def __exit__(self, *args):
                return False

            def read(self):
                return b'{"ok": true}'

        err_503 = urllib.error.HTTPError(
            "https://example.invalid/_test", 503, "Unavailable", {}, io.BytesIO(b"busy")
        )
        calls = {"n": 0}

        def fake_urlopen(req, timeout=30):
            calls["n"] += 1
            if calls["n"] < 3:
                raise err_503
            return FakeResp()

        with mock.patch("urllib.request.urlopen", side_effect=fake_urlopen), mock.patch("time.sleep"):
            res = client.request("GET", "/_test")

        self.assertEqual(res, {"ok": True})
        self.assertEqual(calls["n"], 3)

    def test_does_not_retry_403_forbidden(self):
        client = self._make_client()
        err_403 = urllib.error.HTTPError(
            "https://example.invalid/_test", 403, "Forbidden", {}, io.BytesIO(b"denied")
        )
        calls = {"n": 0}

        def fake_urlopen(req, timeout=30):
            calls["n"] += 1
            raise err_403

        with mock.patch("urllib.request.urlopen", side_effect=fake_urlopen), mock.patch("time.sleep"):
            with self.assertRaises(RuntimeError):
                client.request("GET", "/_test")

        self.assertEqual(calls["n"], 1)

    def test_gives_up_after_3_network_errors(self):
        client = self._make_client()
        calls = {"n": 0}

        def fake_urlopen(req, timeout=30):
            calls["n"] += 1
            raise urllib.error.URLError("connection reset")

        with mock.patch("urllib.request.urlopen", side_effect=fake_urlopen), mock.patch("time.sleep"):
            with self.assertRaises(RuntimeError):
                client.request("GET", "/_test")

        self.assertEqual(calls["n"], 3)


def run_mcp_session(messages, env_overrides=None):
    """Spawn server.py over stdio, send JSON-RPC messages, and return parsed responses."""
    payload = "\n".join(json.dumps(m) for m in messages) + "\n"
    env = dict(os.environ)
    if env_overrides:
        env.update(env_overrides)
    proc = subprocess.run(
        [sys.executable, str(SERVER_PATH)],
        input=payload,
        text=True,
        capture_output=True,
        timeout=60,
        check=True,
        env=env,
    )
    return [json.loads(line) for line in proc.stdout.splitlines() if line.strip()]


# Dummy credentials for offline stdio tests (used in CI where no .env exists).
OFFLINE_TEST_ENV = {
    "OS_CLUSTER": "https://example.invalid",
    "OS_USER": "your_readonly_user",
    "OS_PASS": "your_password",
}


class TestStdioMCP(unittest.TestCase):
    def test_handshake_and_tools_list(self):
        responses = run_mcp_session([
            {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2024-11-05"}},
            {"jsonrpc": "2.0", "method": "notifications/initialized"},
            {"jsonrpc": "2.0", "id": 2, "method": "tools/list"},
            {"jsonrpc": "2.0", "id": 3, "method": "tools/call", "params": {
                "name": "query_opensearch",
                "arguments": {"index": "dune_services", "query_json": {"script_fields": {"x": {}}}},
            }},
        ], env_overrides=OFFLINE_TEST_ENV)
        self.assertEqual(len(responses), 3)  # notification receives no response
        init_result = responses[0]["result"]
        self.assertEqual(init_result["serverInfo"]["name"], "os-ro-mcp")
        self.assertEqual(init_result["protocolVersion"], "2024-11-05")
        self.assertTrue(init_result.get("instructions"))

        tools = responses[1]["result"]["tools"]
        tool_names = [t["name"] for t in tools]
        self.assertEqual(
            tool_names,
            [
                "summarize_indices",
                "list_dashboards_and_visualizations",
                "summarize_ingestion",
                "query_opensearch",
            ],
        )
        # Ensure schemas avoid union types (breaks Codex/OpenAI strict validators)
        # and advertise read-only annotations for all tools.
        for tool in tools:
            self.assertTrue(tool.get("annotations", {}).get("readOnlyHint"))
            for prop_name, prop_schema in tool["inputSchema"].get("properties", {}).items():
                self.assertIsInstance(
                    prop_schema.get("type"),
                    str,
                    f"{tool['name']}.{prop_name} must use a single JSON Schema type string",
                )

        # Sanitizer should block script_fields before any network call is attempted!
        self.assertTrue(responses[2]["result"]["isError"])
        self.assertIn("Blocked query key", responses[2]["result"]["content"][0]["text"])

    def test_protocol_version_negotiation_and_json_string_query(self):
        responses = run_mcp_session([
            {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2099-01-01"}},
            {"jsonrpc": "2.0", "id": 2, "method": "tools/call", "params": {
                "name": "query_opensearch",
                "arguments": {
                    "index": "dune_services",
                    "query_json": '{"delete_by_query": {"match_all": {}}}',
                },
            }},
        ], env_overrides=OFFLINE_TEST_ENV)
        self.assertEqual(responses[0]["result"]["protocolVersion"], "2025-03-26")
        self.assertTrue(responses[1]["result"]["isError"])
        self.assertIn("Blocked query key", responses[1]["result"]["content"][0]["text"])


def run_live_checks():
    """Exercise all 4 MCP tools end-to-end against the real OpenSearch cluster in .env."""
    print("\n--- Running LIVE stdio MCP checks ---")
    responses = run_mcp_session([
        {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2024-11-05"}},
        {"jsonrpc": "2.0", "id": 2, "method": "tools/call", "params": {
            "name": "summarize_indices",
            "arguments": {},
        }},
        {"jsonrpc": "2.0", "id": 3, "method": "tools/call", "params": {
            "name": "list_dashboards_and_visualizations",
            "arguments": {"tenant": "dune", "object_type": "dashboard"},
        }},
        {"jsonrpc": "2.0", "id": 4, "method": "tools/call", "params": {
            "name": "summarize_ingestion",
            "arguments": {"start": "now-24h", "end": "now"},
        }},
        {"jsonrpc": "2.0", "id": 5, "method": "tools/call", "params": {
            "name": "query_opensearch",
            "arguments": {
                "index": "dune_services",
                "query_json": {"size": 1, "query": {"match_all": {}}},
            },
        }},
    ])

    by_id = {r["id"]: r["result"] for r in responses}

    assert not by_id[2]["isError"], by_id[2]["content"][0]["text"]
    idx_summary = json.loads(by_id[2]["content"][0]["text"])
    print(
        f"[OK] summarize_indices: {idx_summary['accessible_index_count']} indices in "
        f"{idx_summary['family_count']} families, total primary size = "
        f"{idx_summary['totals']['primary_size']}"
    )

    assert not by_id[3]["isError"], by_id[3]["content"][0]["text"]
    dash = json.loads(by_id[3]["content"][0]["text"])
    print(
        f"[OK] list_dashboards_and_visualizations (dune dashboards): "
        f"{dash['total_matching']} matching, counts_by_tenant={dash['counts_by_tenant']}"
    )

    assert not by_id[4]["isError"], by_id[4]["content"][0]["text"]
    ing = json.loads(by_id[4]["content"][0]["text"])
    print(
        f"[OK] summarize_ingestion (last 24h): {ing['totals']['docs_ingested']:,} docs, "
        f"est. primary size = {ing['totals']['estimated_primary_size']} "
        f"({len(ing['by_family'])} active families)"
    )

    assert not by_id[5]["isError"], by_id[5]["content"][0]["text"]
    search_res = json.loads(by_id[5]["content"][0]["text"])
    print(
        f"[OK] query_opensearch (dune_services): returned {len(search_res['hits']['hits'])} hit(s)"
    )


if __name__ == "__main__":
    live = "--live" in sys.argv
    argv = [a for a in sys.argv if a != "--live"]
    suite = unittest.defaultTestLoader.loadTestsFromModule(sys.modules[__name__])
    result = unittest.TextTestRunner(verbosity=2).run(suite)
    if not result.wasSuccessful():
        sys.exit(1)
    if live:
        run_live_checks()

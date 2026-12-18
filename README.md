<p align="center">
  <img src="assets/logo.jpg" alt="os-ro-mcp — Stateless Read-Only OpenSearch MCP" width="760">
</p>

# os-ro-mcp — Stateless Read-Only OpenSearch MCP

A compact, **zero-dependency** Python [MCP (Model Context Protocol)](https://modelcontextprotocol.io/) server that gives AI coding agents, desktop assistants, or plain scripts safe, read-only access to an OpenSearch cluster.

```text
  Client (Pi / Claude / Codex / script)
        │  newline-delimited JSON-RPC 2.0 over stdin/stdout
        ▼
    server.py  ──▶  opensearch_client.py (JSON sanitizer + 3x retry)
        │  HTTPS Basic Auth
        ▼
    OpenSearch cluster
```

No daemon, no port binding, no virtualenv, no `pip install`. The client spawns `server.py` on demand over `stdio`, exchanges JSON-RPC lines, and lets the process exit when the session closes.

### Design Choices Worth Knowing

- **Least-privilege friendly:** Many read-only OpenSearch accounts get `403 Forbidden` on `/_cat/indices` (which requires `cluster:monitor/health`). Instead, this server intersects `/_resolve/index/*` (permission-scoped) with `/_stats/store,docs`, and reads dashboards/visualizations directly from active aliased `.kibana*` indices — skipping retired `.kibana_1..N` migration snapshots and `.kibana_backup`.
- **Guarded by default:** Every outgoing query passes through a JSON sanitizer (read-only, blocks inline Painless `script` / `script_fields` / `runtime_mappings` / mutating keys, strips control characters, caps `size`), every tool advertises `readOnlyHint: true`, and transient `429`/`5xx`/network faults retry 3 times with backoff while `4xx` auth/syntax errors fail fast.
- **Portable across clients:** Pure Python 3 stdlib (3.9+), negotiates MCP protocol `2025-03-26` and `2024-11-05`, and keeps tool schemas strict so Claude, Codex, Pi, Gemini, VS Code, Cursor, Windsurf, and custom scripts all accept them cleanly.

---

## 1. Preflight

Doing this once takes ~60 seconds and guarantees that any later hiccup is a client-config quirk rather than credentials, Python version, or VPN access.

```bash
git clone https://github.com/rob-c/os_ro_mcp.git
cd os_ro_mcp
cp .env.example .env
```

Fill in `.env` (git-ignored; loaded automatically relative to `server.py` regardless of working directory, and overridable via environment variables):

```dotenv
OS_CLUSTER=https://your-opensearch-cluster.example.org
OS_USER=your_readonly_user
OS_PASS=your_password
```

Grab the two exact paths you'll need for client configs — desktop apps on macOS/Windows launch without your shell `PATH` or current working directory:

**macOS / Linux:**
```bash
which python3            # e.g. /opt/homebrew/bin/python3 or /usr/bin/python3
echo "$(pwd)/server.py"  # e.g. /Users/you/src/os_ro_mcp/server.py
```

**Windows (PowerShell):**
```powershell
(Get-Command python).Source         # e.g. C:\Python312\python.exe
"$((Get-Location).Path)\server.py"  # e.g. C:\Users\you\os_ro_mcp\server.py
```

Run the self-test before wiring up any AI client:

```bash
python3 test_mcp.py          # offline: sanitizer, 3x retry, JSON-RPC handshake (~50ms)
python3 test_mcp.py --live   # end-to-end against the cluster in .env
```

---

## 2. Wire Up Your Client

Substitute `/ABSOLUTE/PATH/TO/os_ro_mcp/server.py` (and the full interpreter path from Preflight where noted).

### Terminal Agents

<details>
<summary><strong>Pi (pi.dev)</strong></summary>

Inside this repository, Pi auto-discovers both `.pi/mcp.json` and `.agents/skills/opensearch-dune/SKILL.md` with no extra config.

To register globally across all working directories:

```bash
pi mcp add opensearch-ro -- python3 /ABSOLUTE/PATH/TO/os_ro_mcp/server.py
mkdir -p ~/.pi/agent/skills
ln -s /ABSOLUTE/PATH/TO/os_ro_mcp/.agents/skills/opensearch-dune ~/.pi/agent/skills/opensearch-dune
```

Verify in Pi with `/mcp` or by asking which OpenSearch tools are registered.

</details>

<details>
<summary><strong>Claude Code</strong></summary>

Register globally (`--scope user`; omit for project-local only):

```bash
claude mcp add --transport stdio --scope user opensearch-ro -- python3 /ABSOLUTE/PATH/TO/os_ro_mcp/server.py
```

Or add manually to `~/.claude.json` (global) / `.mcp.json` (project):

```json
{
  "mcpServers": {
    "opensearch-ro": {
      "command": "python3",
      "args": ["/ABSOLUTE/PATH/TO/os_ro_mcp/server.py"]
    }
  }
}
```

Optional skill link:

```bash
mkdir -p ~/.claude/skills
ln -s /ABSOLUTE/PATH/TO/os_ro_mcp/.agents/skills/opensearch-dune ~/.claude/skills/opensearch-dune
```

Verify inside `claude` with `/mcp` (`opensearch-ro` connected, 4 tools).

</details>

<details>
<summary><strong>Codex CLI</strong></summary>

```bash
codex mcp add opensearch-ro -- python3 /ABSOLUTE/PATH/TO/os_ro_mcp/server.py
```

Or edit `~/.codex/config.toml` directly (note: Codex uses **TOML**, not JSON):

```toml
[mcp_servers.opensearch-ro]
command = "python3"
args = ["/ABSOLUTE/PATH/TO/os_ro_mcp/server.py"]

# Optional env overrides (only needed if not using .env):
# [mcp_servers.opensearch-ro.env]
# OS_CLUSTER = "https://your-opensearch-cluster.example.org"
# OS_USER = "your_readonly_user"
# OS_PASS = "your_password"
```

Verify with `codex mcp list` (or `/mcp` in-session). Codex also picks up `.agents/skills/opensearch-dune/SKILL.md` automatically inside this repo.

</details>

<details>
<summary><strong>Gemini CLI</strong></summary>

```bash
gemini mcp add opensearch-ro python3 /ABSOLUTE/PATH/TO/os_ro_mcp/server.py
```

Or merge into `~/.gemini/settings.json` (global) / `.gemini/settings.json` (project):

```json
{
  "mcpServers": {
    "opensearch-ro": {
      "command": "python3",
      "args": ["/ABSOLUTE/PATH/TO/os_ro_mcp/server.py"]
    }
  }
}
```

Verify inside `gemini` with `/mcp`.

</details>

<details>
<summary><strong>Antigravity CLI (<code>agy</code>) / App</strong></summary>

Merge into `~/.gemini/antigravity/mcp_config.json`:

```json
{
  "mcpServers": {
    "opensearch-ro": {
      "command": "python3",
      "args": ["/ABSOLUTE/PATH/TO/os_ro_mcp/server.py"]
    }
  }
}
```

When opened in this workspace, `.agents/skills/opensearch-dune/SKILL.md` is discovered automatically.

</details>

### Desktop Apps & Editors

<details>
<summary><strong>Claude Desktop (macOS &amp; Windows)</strong></summary>

Desktop apps do not source shell profiles, so use the full `python3` / `python.exe` path from Preflight.

Open the config via **Settings → Developer → Edit Config**, or edit directly:
- **macOS:** `~/Library/Application Support/Claude/claude_desktop_config.json`
- **Windows:** `%APPDATA%\Claude\claude_desktop_config.json`

**macOS:**
```json
{
  "mcpServers": {
    "opensearch-ro": {
      "command": "/opt/homebrew/bin/python3",
      "args": ["/ABSOLUTE/PATH/TO/os_ro_mcp/server.py"]
    }
  }
}
```
*(Match the exact path returned by `which python3` — e.g. `/usr/bin/python3`.)*

**Windows:**
```json
{
  "mcpServers": {
    "opensearch-ro": {
      "command": "C:\\Python312\\python.exe",
      "args": ["C:\\Users\\yourname\\os_ro_mcp\\server.py"]
    }
  }
}
```

Fully quit and relaunch Claude Desktop (`Cmd + Q` on macOS, or tray icon → **Quit** on Windows — closing the window leaves the process running and does not reload config). In a new chat, the tools menu should list `opensearch-ro` with 4 tools.

</details>

<details>
<summary><strong>VS Code (Copilot Agent Mode)</strong></summary>

VS Code uses `"servers"` as its top-level key rather than `"mcpServers"`.

Add to `.vscode/mcp.json` (workspace) or open via Command Palette → **`MCP: Open User Configuration`** (global):

```json
{
  "servers": {
    "opensearch-ro": {
      "type": "stdio",
      "command": "python3",
      "args": ["/ABSOLUTE/PATH/TO/os_ro_mcp/server.py"]
    }
  }
}
```

Verify via **`MCP: List Servers`** in the Command Palette, then switch Copilot Chat to **Agent** mode and confirm the 4 tools appear under the tools icon.

</details>

<details>
<summary><strong>Cursor</strong></summary>

Add via **Cursor Settings → Tools & Integrations → New MCP Server**, or edit `~/.cursor/mcp.json` (global) / `.cursor/mcp.json` (project):

```json
{
  "mcpServers": {
    "opensearch-ro": {
      "command": "/opt/homebrew/bin/python3",
      "args": ["/ABSOLUTE/PATH/TO/os_ro_mcp/server.py"]
    }
  }
}
```

Check **Tools & Integrations** for a green status dot (`4 tools enabled`).

</details>

<details>
<summary><strong>Windsurf</strong></summary>

Edit via **Windsurf Settings → Cascade → MCP Servers → View raw config** (or `~/.codeium/windsurf/mcp_config.json`):

```json
{
  "mcpServers": {
    "opensearch-ro": {
      "command": "/opt/homebrew/bin/python3",
      "args": ["/ABSOLUTE/PATH/TO/os_ro_mcp/server.py"]
    }
  }
}
```

Click **Refresh** in the MCP panel to load the 4 tools.

</details>

<details>
<summary><strong>Other Stdio MCP Clients (LM Studio, Zed, Goose, MCP Inspector)</strong></summary>

| Field | Value |
| --- | --- |
| **Transport** | `stdio` |
| **Command** | Full path to `python3` / `python.exe` |
| **Args** | `["/ABSOLUTE/PATH/TO/os_ro_mcp/server.py"]` |
| **Env** *(optional)* | `OS_CLUSTER`, `OS_USER`, `OS_PASS` *(overrides `.env`)* |

Interactive browser debugger (no AI client needed):
```bash
npx @modelcontextprotocol/inspector python3 /ABSOLUTE/PATH/TO/os_ro_mcp/server.py
```

</details>

---

## 3. Example Prompts

Once wired up, try asking:

- *"Summarize the DUNE data in OS — index families, document counts, and storage sizes."*
- *"How much data was ingested in the last 24hr for DUNE?"*
- *"List all DUNE dashboards and visualizations I have access to."*
- *"How much data was ingested into Rucio indices between `2026-12-17T00:00:00Z` and `2026-12-18T00:00:00Z`?"*

---

## 4. Three Ways to Drive the MCP Directly

MCP isn't tied to any specific AI product — it's just JSON-RPC 2.0 over stdio. The [`examples/`](examples/) folder demonstrates all three layers:

1. **From normal Python** ([`examples/01_call_from_python.py`](examples/01_call_from_python.py)) — spawns `server.py` with `subprocess.Popen`, runs the handshake (`initialize` → `notifications/initialized` → `tools/list` → `tools/call`), and parses the structured results:
   ```bash
   python3 examples/01_call_from_python.py
   ```
2. **From the command line** ([`examples/02_call_from_cli.sh`](examples/02_call_from_cli.sh)) — pipes raw JSON-RPC lines straight into `python3 server.py` via heredoc and `printf`, useful for quick debugging or inspecting the exact wire format:
   ```bash
   bash examples/02_call_from_cli.sh
   ```
3. **Inside a minimal LLM agent loop** ([`examples/03_call_from_llm_agent.py`](examples/03_call_from_llm_agent.py)) — the ~40-line tool-calling loop that hosts like Pi/Claude/Codex run under the hood (`tools/list` + `SKILL.md` → LLM emits `tool_calls` → agent forwards them to `server.py` → LLM synthesizes the answer):
   ```bash
   # Simulated LLM turn (no API key needed; still makes real MCP calls to OpenSearch):
   python3 examples/03_call_from_llm_agent.py --demo

   # Against OpenAI (or Ollama / vLLM / LiteLLM via OPENAI_BASE_URL + OPENAI_MODEL):
   OPENAI_API_KEY=sk-... python3 examples/03_call_from_llm_agent.py \
     "How much data was ingested in the last 24hr for DUNE?"
   ```

---

## 5. Exposed Tools

| Tool | Read-Only | What it does |
| --- | :---: | --- |
| `summarize_indices` | Yes | Groups accessible indices into logical families with index counts, doc counts, and primary/total sizes. |
| `list_dashboards_and_visualizations` | Yes | Lists IDs, types, titles, and tenants of saved dashboards and visualizations across active `.kibana*` indices. |
| `summarize_ingestion` | Yes | Aggregates documents and estimated primary storage ingested over a time window (`start`, `end`, optional `index_pattern` / `sum_field`). |
| `query_opensearch` | Yes | Executes a sanitized, read-only `_search` query (`size <= 50`, no inline scripts) against an accessible index pattern. |

---

## 6. Diagnostics & Known Client Quirks

<details>
<summary><strong>Common failure modes and where to look</strong></summary>

1. **Isolate the server from the client first:**
   ```bash
   python3 /ABSOLUTE/PATH/TO/os_ro_mcp/test_mcp.py --live
   ```
   If this passes, the server and cluster credentials are fine and the issue is purely in the client config.

2. **`spawn python3 ENOENT` (desktop apps on macOS):**
   GUI apps do not inherit your shell `PATH`. Use the exact binary path from `which python3` (e.g. `/opt/homebrew/bin/python3` or `/usr/bin/python3`).

3. **`can't open file 'server.py'`:**
   The client launched in a different working directory than this repo. Pass the absolute path to `server.py`.

4. **Config edits ignored by Claude Desktop:**
   Closing the window leaves the app resident on macOS/Windows; do a full Quit (`Cmd + Q`) and relaunch.

5. **Client config syntax mismatches:**
   - Codex reads **TOML** (`~/.codex/config.toml`), not JSON.
   - VS Code expects `"servers"` at the top level rather than `"mcpServers"`.
   - JSON configs do not allow trailing commas; Windows paths need escaped backslashes (`\\`).

6. **Where clients write MCP stderr logs:**
   - **Claude Desktop (macOS):** `~/Library/Logs/Claude/mcp-server-opensearch-ro.log`
   - **Claude Desktop (Windows):** `%APPDATA%\Claude\Logs\mcp-server-opensearch-ro.log`
   - **CLI agents (Pi, Claude Code, Codex, Gemini):** inspect via `/mcp`.

</details>

---

## Project Layout

```text
os_ro_mcp/
├── server.py                               # Stateless stdio MCP server (JSON-RPC 2.0, stdlib only)
├── opensearch_client.py                    # Read-only OpenSearch client + JSON sanitizer + 3x retry
├── test_mcp.py                             # Offline unit tests + optional --live cluster checks
├── examples/
│   ├── 01_call_from_python.py              # (i)   Drive the MCP server from normal Python
│   ├── 02_call_from_cli.sh                 # (ii)  Drive the MCP server over stdin/stdout from bash
│   └── 03_call_from_llm_agent.py           # (iii) Minimal LLM tool-calling loop over stdio MCP
├── assets/
│   ├── logo.jpg                            # GitHub banner logo
│   └── octopus.svg                         # Standalone reusable vector octopus emblem (transparent)
├── .pi/mcp.json                            # Project-level Pi MCP config
├── .agents/skills/opensearch-dune/SKILL.md # Agent skill for DUNE summaries & time-range queries
├── .env.example                            # Credential template
└── .env                                    # Local credentials (git-ignored)
```

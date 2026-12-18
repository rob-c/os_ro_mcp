<p align="center">
  <img src="assets/logo.jpg" alt="os-ro-mcp — Read-Only OpenSearch MCP Server" width="760">
</p>

# os-ro-mcp — Production-Style Read-Only OpenSearch MCP Server

A clean, production-style [Model Context Protocol (MCP)](https://modelcontextprotocol.io/) server in Python that gives **any** MCP-compatible AI assistant (CLI or desktop app) safe, read-only access to an OpenSearch cluster.

> **New to MCP?** An MCP server is just a small local helper program that your AI app launches in the background when you ask a question. There is **no web server to host and no TCP port to open** — your AI app talks directly to the server over standard input/output (`stdio`).

### Production Library Stack (No Hand-Rolled Plumbing)
Instead of reinventing HTTP retries, `.env` parsing, JSON validation, or JSON-RPC framing from scratch, every concern is delegated to an industry-standard Python library:
- **[`opensearch-py`](https://opensearch.org/docs/latest/clients/python-high-level/):** Official OpenSearch client (connection pooling, TLS verification, Basic Auth, automatic 3x retries on `429`/`5xx`/timeouts, typed `indices.resolve_index`, `indices.stats`, and `search` APIs).
- **[`mcp`](https://github.com/modelcontextprotocol/python-sdk) (`FastMCP`):** Official Model Context Protocol SDK for spec-compliant stdio framing, protocol negotiation, and `ToolAnnotations(readOnlyHint=True)`.
- **[`pydantic` v2](https://docs.pydantic.dev/) + [`pydantic-settings`](https://docs.pydantic.dev/latest/concepts/pydantic_settings/):** Typed `.env`/environment config with `SecretStr` password masking, strict schema generation, and typed response models.
- **[`orjson`](https://github.com/ijl/orjson):** Rust-backed, strict RFC 8259 JSON parsing and serialization (plugged directly into `opensearch-py` via `OrjsonSerializer`).
- **Two first-class Python setups:** Works with either **`uv`** (`pyproject.toml` + `uv.lock`) **or** classic **`venv` / `conda` + `pip install -r requirements.txt`**. Both are tested in CI.

---

## Step 1: One-Time Setup (Required for All Tools)

Complete these 4 quick steps **once** before connecting your AI app. Doing this first guarantees the environment, server, and your credentials work before you touch any client config.

### 1. Clone and install dependencies (pick **ONE** method)

```bash
git clone https://github.com/rob-c/os_ro_mcp.git
cd os_ro_mcp
```

Now pick whichever Python workflow you already use (**Python 3.11+ required**):

<details open>
<summary><strong>Option A: <code>uv</code> (Recommended — fastest, locked via <code>pyproject.toml</code> + <code>uv.lock</code>)</strong></summary>

If you don't have [`uv`](https://docs.astral.sh/uv/getting-started/installation/) yet:
```bash
# macOS / Linux:
curl -LsSf https://astral.sh/uv/install.sh | sh

# Windows (PowerShell):
powershell -ExecutionPolicy ByPass -c "irm https://astral.sh/uv/install.ps1 | iex"
```

Create `.venv` and install exact locked versions:
```bash
uv sync
```

</details>

<details open>
<summary><strong>Option B: Classic <code>venv</code> (or <code>conda</code>) + <code>pip install -r requirements.txt</code></strong></summary>

**macOS / Linux (`venv`):**
```bash
python3 -m venv .venv
.venv/bin/pip install --upgrade pip
.venv/bin/pip install -r requirements.txt
```

**Windows PowerShell (`venv`):**
```powershell
python -m venv .venv
.venv\Scripts\pip install --upgrade pip
.venv\Scripts\pip install -r requirements.txt
```

**Conda users:**
```bash
conda create -n os-ro-mcp python=3.12 -y
conda activate os-ro-mcp
pip install -r requirements.txt
```

*(Note: Both Option A and Option B create `.venv` inside `os_ro_mcp` — unless you used conda — so `.venv/bin/python server.py` works under **either** setup!)*

</details>

### 2. Note your exact paths (you'll paste these in Step 2)

Desktop apps in particular do **not** run inside this folder and do **not** inherit your terminal's `PATH` or activated `conda`/`venv`. Run the snippet matching your setup inside `os_ro_mcp` and keep the output handy:

**macOS / Linux:**
```bash
# If using `uv`:
which uv                          # e.g. /Users/alice/.local/bin/uv
pwd                               # e.g. /Users/alice/src/os_ro_mcp

# If using `venv` + `requirements.txt` (also works after `uv sync`!):
echo "$(pwd)/.venv/bin/python"    # e.g. /Users/alice/src/os_ro_mcp/.venv/bin/python
echo "$(pwd)/server.py"           # e.g. /Users/alice/src/os_ro_mcp/server.py

# If using `conda` (with your conda env activated):
which python                      # e.g. /Users/alice/miniforge3/envs/os-ro-mcp/bin/python
echo "$(pwd)/server.py"           # e.g. /Users/alice/src/os_ro_mcp/server.py
```

**Windows (PowerShell):**
```powershell
# If using `uv`:
(Get-Command uv).Source                       # e.g. C:\Users\alice\.local\bin\uv.exe
(Get-Location).Path                           # e.g. C:\Users\alice\os_ro_mcp

# If using `venv` + `requirements.txt`:
"$((Get-Location).Path)\.venv\Scripts\python.exe"
"$((Get-Location).Path)\server.py"
```

### 3. Create and protect your `.env` file (NEVER commit it to GitHub!)

Your OpenSearch credentials belong **only** in a local `.env` file in the root of this repository. **Do NOT edit `.env.example` with real credentials** — `.env.example` is tracked by git!

1. **Copy the template and lock down file permissions** (important on shared university/lab machines so other users on the host cannot read your password):

   **macOS / Linux:**
   ```bash
   cp .env.example .env
   chmod 600 .env
   ```

   **Windows (PowerShell):**
   ```powershell
   Copy-Item .env.example .env
   ```

2. **Edit `.env`** with your **read-only** OpenSearch account (never use an admin account):
   ```dotenv
   OS_CLUSTER=https://your-opensearch-cluster.example.org
   OS_USER=your_readonly_user
   OS_PASS=your_password
   ```

   Formatting rules:
   - `OS_CLUSTER`: full `https://...` base URL of the cluster (no trailing slash or `/_search` path).
   - `OS_USER`: your read-only OpenSearch username.
   - `OS_PASS`: your password. If it contains spaces or special characters, wrap it in single quotes (`OS_PASS='<your password>'`).
   - Do **not** prefix lines with `export` and do **not** put spaces around `=`.

3. **Enable the local secret-protection git hook** (one-time per clone, blocks committing `.env` or hardcoded passwords even if someone runs `git add -f`):
   ```bash
   git config core.hooksPath .githooks
   ```

4. **Verify `.env` is ignored by git** (recommended before making any commits):
   ```bash
   git check-ignore -v .env   # should print: .gitignore:2:.env    .env
   git status                 # .env must NOT appear under "Untracked files"
   ```

> **How this repo keeps `.env` off GitHub (3 layers of defense):**
> 1. [`.gitignore`](.gitignore) ignores `.env`, `.env.*`, `*.env`, and editor swap/backup files (`*.swp`, `*~`, `*.bak`) while allowing only `.env.example`.
> 2. [`.githooks/pre-commit`](.githooks/pre-commit) blocks staging any `.env` file or non-placeholder `OS_PASS` / API key locally.
> 3. [`.github/workflows/ci.yml`](.github/workflows/ci.yml) re-runs the same secret check automatically on every GitHub push and pull request.
>
> *(`.env` is loaded automatically by `pydantic-settings` relative to the repo root via `opensearch_client/config.py`, no matter which directory your AI tool launches it from. Environment variables passed in your client config take precedence over `.env`, and `SecretStr` ensures `OS_PASS` is masked in logs and tracebacks.)*

<details>
<summary><strong>Oops — what if someone accidentally committed or pushed <code>.env</code>?</strong></summary>

1. **Rotate the OpenSearch password immediately.** Once a credential is pushed to GitHub (even to a private repo or for 10 seconds), treat it as compromised.
2. Remove `.env` from git tracking **without deleting your local file**:
   ```bash
   git rm --cached .env
   git commit -m "Remove accidentally tracked .env"
   ```
3. If it was pushed to GitHub, also scrub it from git history (e.g. with `git filter-repo --invert-paths --path .env`) and force-push — **after** rotating the password.

</details>

### 4. Verify the server works *before* configuring your AI tool

**With `uv`:**
```bash
uv run pytest                     # Offline unit & MCP stdio protocol tests (~1 second)
uv run python test_mcp.py --live  # Live connection test against the cluster in .env
```

**With `venv` + `requirements.txt`:**
```bash
.venv/bin/pytest                       # Offline unit & MCP stdio protocol tests (~1 second)
.venv/bin/python test_mcp.py --live    # Live connection test against the cluster in .env
# (Windows: .venv\Scripts\pytest  and  .venv\Scripts\python test_mcp.py --live)
# (Conda:   pytest                and  python test_mcp.py --live)
```

If both pass, your MCP server is ready. Now pick your AI tool below!

---

## Step 2: Connect Your AI Client

Click your preferred tool below to expand step-by-step setup instructions. Every section includes **both** the **`uv`** config and the **classic `venv` / `pip` / `conda` (`requirements.txt`)** config — use whichever matches Step 1, and replace `/ABSOLUTE/PATH/TO/...` with the exact paths you printed in Step 1.2.

> **Shortcut:** The `venv` Python command (`/ABSOLUTE/PATH/TO/os_ro_mcp/.venv/bin/python` with `["/ABSOLUTE/PATH/TO/os_ro_mcp/server.py"]`) actually works after **either** `uv sync` or `python3 -m venv .venv && .venv/bin/pip install -r requirements.txt`. For `conda`, simply substitute your conda env's `which python` path.

### Command-Line (CLI) Agents

<details>
<summary><strong>Claude Code (Anthropic CLI)</strong></summary>

#### One-command install (Recommended)

- **If you used `uv`:**
  ```bash
  claude mcp add --transport stdio --scope user opensearch-ro -- uv run --directory /ABSOLUTE/PATH/TO/os_ro_mcp os-ro-mcp
  ```
- **If you used `venv` / `pip` (`requirements.txt`):**
  ```bash
  claude mcp add --transport stdio --scope user opensearch-ro -- /ABSOLUTE/PATH/TO/os_ro_mcp/.venv/bin/python /ABSOLUTE/PATH/TO/os_ro_mcp/server.py
  ```

*(Omit `--scope user` if you only want it enabled in the current project directory.)*

#### Or edit JSON config manually (`.mcp.json` for project, `~/.claude.json` for global)

**With `uv`:**
```json
{
  "mcpServers": {
    "opensearch-ro": {
      "command": "uv",
      "args": ["run", "--directory", "/ABSOLUTE/PATH/TO/os_ro_mcp", "os-ro-mcp"]
    }
  }
}
```

**With `venv` / `pip` / `conda` (`requirements.txt`):**
```json
{
  "mcpServers": {
    "opensearch-ro": {
      "command": "/ABSOLUTE/PATH/TO/os_ro_mcp/.venv/bin/python",
      "args": ["/ABSOLUTE/PATH/TO/os_ro_mcp/server.py"]
    }
  }
}
```

#### Optional: Also load the DUNE OpenSearch skill

```bash
mkdir -p ~/.claude/skills
ln -s /ABSOLUTE/PATH/TO/os_ro_mcp/.agents/skills/opensearch-dune ~/.claude/skills/opensearch-dune
```

#### Verify it works

Start `claude` and run `/mcp` — you should see `opensearch-ro` listed as **connected** with 5 tools.

</details>

<details>
<summary><strong>Codex CLI (OpenAI CLI)</strong></summary>

#### One-command install (Recommended)

- **If you used `uv`:**
  ```bash
  codex mcp add opensearch-ro -- uv run --directory /ABSOLUTE/PATH/TO/os_ro_mcp os-ro-mcp
  ```
- **If you used `venv` / `pip` (`requirements.txt`):**
  ```bash
  codex mcp add opensearch-ro -- /ABSOLUTE/PATH/TO/os_ro_mcp/.venv/bin/python /ABSOLUTE/PATH/TO/os_ro_mcp/server.py
  ```

#### Or edit `~/.codex/config.toml` manually

> **Note:** Codex uses **TOML**, not JSON!

**With `uv`:**
```toml
[mcp_servers.opensearch-ro]
command = "uv"
args = ["run", "--directory", "/ABSOLUTE/PATH/TO/os_ro_mcp", "os-ro-mcp"]
```

**With `venv` / `pip` / `conda` (`requirements.txt`):**
```toml
[mcp_servers.opensearch-ro]
command = "/ABSOLUTE/PATH/TO/os_ro_mcp/.venv/bin/python"
args = ["/ABSOLUTE/PATH/TO/os_ro_mcp/server.py"]

# Optional — only needed if you do NOT want to use the .env file:
# [mcp_servers.opensearch-ro.env]
# OS_CLUSTER = "https://your-opensearch-cluster.example.org"
# OS_USER = "your_readonly_user"
# OS_PASS = "your_password"
```

#### Verify it works

Run `codex mcp list` in your terminal, or start `codex` and type `/mcp`. You should see `opensearch-ro` enabled with 5 tools.

*(Codex automatically reads `.agents/skills/opensearch-dune/SKILL.md` when run inside this repo.)*

</details>

<details>
<summary><strong>Pi (pi.dev CLI)</strong></summary>

#### Option A: Automatic project discovery (zero config!)

Just run `pi` inside the `os_ro_mcp` folder after running either `uv sync` or `python3 -m venv .venv && .venv/bin/pip install -r requirements.txt`. Pi automatically loads:
- `.pi/mcp.json` (starts `.venv/bin/python server.py` over stdio — works for both `uv` and `venv`!)
- `.agents/skills/opensearch-dune/SKILL.md` (guides Pi on which tool to call)

#### Option B: Install globally for Pi in every directory

- **If you used `uv`:**
  ```bash
  pi mcp add opensearch-ro -- uv run --directory /ABSOLUTE/PATH/TO/os_ro_mcp os-ro-mcp
  ```
- **If you used `venv` / `pip` (`requirements.txt`):**
  ```bash
  pi mcp add opensearch-ro -- /ABSOLUTE/PATH/TO/os_ro_mcp/.venv/bin/python /ABSOLUTE/PATH/TO/os_ro_mcp/server.py
  ```

Optional global skill symlink:
```bash
mkdir -p ~/.pi/agent/skills
ln -s /ABSOLUTE/PATH/TO/os_ro_mcp/.agents/skills/opensearch-dune ~/.pi/agent/skills/opensearch-dune
```

#### Verify it works

Start `pi` and ask: *"What OpenSearch MCP tools do you have?"*

</details>

<details>
<summary><strong>Gemini CLI (Google)</strong></summary>

#### One-command install

- **If you used `uv`:**
  ```bash
  gemini mcp add opensearch-ro uv run --directory /ABSOLUTE/PATH/TO/os_ro_mcp os-ro-mcp
  ```
- **If you used `venv` / `pip` (`requirements.txt`):**
  ```bash
  gemini mcp add opensearch-ro /ABSOLUTE/PATH/TO/os_ro_mcp/.venv/bin/python /ABSOLUTE/PATH/TO/os_ro_mcp/server.py
  ```

#### Or edit `~/.gemini/settings.json` manually (or `.gemini/settings.json` for project-only)

**With `uv`:**
```json
{
  "mcpServers": {
    "opensearch-ro": {
      "command": "uv",
      "args": ["run", "--directory", "/ABSOLUTE/PATH/TO/os_ro_mcp", "os-ro-mcp"]
    }
  }
}
```

**With `venv` / `pip` / `conda` (`requirements.txt`):**
```json
{
  "mcpServers": {
    "opensearch-ro": {
      "command": "/ABSOLUTE/PATH/TO/os_ro_mcp/.venv/bin/python",
      "args": ["/ABSOLUTE/PATH/TO/os_ro_mcp/server.py"]
    }
  }
}
```

#### Verify it works

Start `gemini` and run `/mcp`. You should see `opensearch-ro` with 5 tools listed.

</details>

<details>
<summary><strong>Antigravity CLI (<code>agy</code>) / Antigravity App</strong></summary>

Add `opensearch-ro` to `~/.gemini/antigravity/mcp_config.json` (or your workspace `.agents/` config):

**With `uv`:**
```json
{
  "mcpServers": {
    "opensearch-ro": {
      "command": "uv",
      "args": ["run", "--directory", "/ABSOLUTE/PATH/TO/os_ro_mcp", "os-ro-mcp"]
    }
  }
}
```

**With `venv` / `pip` / `conda` (`requirements.txt`):**
```json
{
  "mcpServers": {
    "opensearch-ro": {
      "command": "/ABSOLUTE/PATH/TO/os_ro_mcp/.venv/bin/python",
      "args": ["/ABSOLUTE/PATH/TO/os_ro_mcp/server.py"]
    }
  }
}
```

*(When opened in this workspace, Antigravity also automatically discovers `.agents/skills/opensearch-dune/SKILL.md`.)*

</details>

---

### Desktop Apps & Editors (IDE)

<details>
<summary><strong>Claude Desktop (macOS &amp; Windows)</strong></summary>

> **Important for macOS / Windows desktop users:** Claude Desktop does **not** inherit your terminal's `PATH` or activated `conda`/`venv`. Always use the **full absolute path** to `uv` or to your `.venv` / `conda` `python` binary from Step 1.2.

#### 1. Open the config file

Inside **Claude Desktop**:
1. Go to **Settings** (macOS: `Claude -> Settings...` or `Cmd + ,`; Windows: `File -> Settings`).
2. Click **Developer** -> **Edit Config** (opens or creates `claude_desktop_config.json`).

Direct file paths:
- **macOS:** `~/Library/Application Support/Claude/claude_desktop_config.json`
- **Windows:** `%APPDATA%\Claude\claude_desktop_config.json`

#### 2. Add `opensearch-ro` to `claude_desktop_config.json`

**macOS — with `uv`:**
```json
{
  "mcpServers": {
    "opensearch-ro": {
      "command": "/ABSOLUTE/PATH/TO/uv",
      "args": ["run", "--directory", "/ABSOLUTE/PATH/TO/os_ro_mcp", "os-ro-mcp"]
    }
  }
}
```

**macOS — with `venv` / `pip` / `conda` (`requirements.txt`):**
```json
{
  "mcpServers": {
    "opensearch-ro": {
      "command": "/ABSOLUTE/PATH/TO/os_ro_mcp/.venv/bin/python",
      "args": ["/ABSOLUTE/PATH/TO/os_ro_mcp/server.py"]
    }
  }
}
```

**Windows — with `uv` (note escaped `\\` backslashes):**
```json
{
  "mcpServers": {
    "opensearch-ro": {
      "command": "C:\\Users\\yourname\\.local\\bin\\uv.exe",
      "args": ["run", "--directory", "C:\\Users\\yourname\\os_ro_mcp", "os-ro-mcp"]
    }
  }
}
```

**Windows — with `venv` / `pip` (`requirements.txt`):**
```json
{
  "mcpServers": {
    "opensearch-ro": {
      "command": "C:\\Users\\yourname\\os_ro_mcp\\.venv\\Scripts\\python.exe",
      "args": ["C:\\Users\\yourname\\os_ro_mcp\\server.py"]
    }
  }
}
```

*(If `claude_desktop_config.json` already has other entries under `"mcpServers"`, add `"opensearch-ro"` inside the existing `"mcpServers"` object.)*

#### 3. Completely quit and reopen Claude Desktop

Closing the window is **not** enough on macOS! Press **`Cmd + Q`** (macOS) or right-click the system tray icon -> **Quit** (Windows), then relaunch Claude Desktop.

#### 4. Verify it works

Start a new chat and click the **Search and tools** / sliders icon below the message box — you should see **`opensearch-ro`** enabled with its 5 tools.

</details>

<details>
<summary><strong>VS Code (GitHub Copilot Agent Mode)</strong></summary>

> **Heads up:** Unlike most clients that use `"mcpServers"`, VS Code uses **`"servers"`** as the top-level JSON key.

Add to `.vscode/mcp.json` (workspace) or run **`MCP: Open User Configuration`** from the Command Palette (`Cmd/Ctrl + Shift + P`) for global access:

**With `uv`:**
```json
{
  "servers": {
    "opensearch-ro": {
      "type": "stdio",
      "command": "uv",
      "args": ["run", "--directory", "/ABSOLUTE/PATH/TO/os_ro_mcp", "os-ro-mcp"]
    }
  }
}
```

**With `venv` / `pip` / `conda` (`requirements.txt`):**
```json
{
  "servers": {
    "opensearch-ro": {
      "type": "stdio",
      "command": "/ABSOLUTE/PATH/TO/os_ro_mcp/.venv/bin/python",
      "args": ["/ABSOLUTE/PATH/TO/os_ro_mcp/server.py"]
    }
  }
}
```

#### Verify it works

1. Run **`MCP: List Servers`** from the Command Palette -> confirm `opensearch-ro` is running (click **Start** if stopped).
2. Open Copilot Chat, switch mode to **Agent**, and click the **Tools** (wrench) icon to verify the 5 OpenSearch tools are checked.

</details>

<details>
<summary><strong>Cursor</strong></summary>

Open **Cursor Settings** (`Cmd/Ctrl + Shift + J`) -> **Tools & Integrations** -> **New MCP Server** (or edit `~/.cursor/mcp.json` globally / `.cursor/mcp.json` per project):

**With `uv`:**
```json
{
  "mcpServers": {
    "opensearch-ro": {
      "command": "/ABSOLUTE/PATH/TO/uv",
      "args": ["run", "--directory", "/ABSOLUTE/PATH/TO/os_ro_mcp", "os-ro-mcp"]
    }
  }
}
```

**With `venv` / `pip` / `conda` (`requirements.txt`):**
```json
{
  "mcpServers": {
    "opensearch-ro": {
      "command": "/ABSOLUTE/PATH/TO/os_ro_mcp/.venv/bin/python",
      "args": ["/ABSOLUTE/PATH/TO/os_ro_mcp/server.py"]
    }
  }
}
```

#### Verify it works

Return to **Cursor Settings -> Tools & Integrations** — `opensearch-ro` should show a **green dot** and `5 tools enabled`.

</details>

<details>
<summary><strong>Windsurf</strong></summary>

Open **Windsurf Settings** -> **Cascade** -> **MCP Servers** -> **View raw config** (or edit `~/.codeium/windsurf/mcp_config.json`):

**With `uv`:**
```json
{
  "mcpServers": {
    "opensearch-ro": {
      "command": "/ABSOLUTE/PATH/TO/uv",
      "args": ["run", "--directory", "/ABSOLUTE/PATH/TO/os_ro_mcp", "os-ro-mcp"]
    }
  }
}
```

**With `venv` / `pip` / `conda` (`requirements.txt`):**
```json
{
  "mcpServers": {
    "opensearch-ro": {
      "command": "/ABSOLUTE/PATH/TO/os_ro_mcp/.venv/bin/python",
      "args": ["/ABSOLUTE/PATH/TO/os_ro_mcp/server.py"]
    }
  }
}
```

Click **Refresh** in the MCP panel to load the 5 tools.

</details>

<details>
<summary><strong>Other MCP Clients (LM Studio, Zed, Goose, Cherry Studio, etc.)</strong></summary>

Any client supporting local **stdio** MCP servers uses the same settings:

| Setting | With `uv` | With `venv` / `pip` / `conda` (`requirements.txt`) |
| --- | --- | --- |
| **Transport / Type** | `stdio` | `stdio` |
| **Command** | `/ABSOLUTE/PATH/TO/uv` | `/ABSOLUTE/PATH/TO/os_ro_mcp/.venv/bin/python` |
| **Arguments** | `["run", "--directory", "/ABSOLUTE/PATH/TO/os_ro_mcp", "os-ro-mcp"]` | `["/ABSOLUTE/PATH/TO/os_ro_mcp/server.py"]` |
| **Environment** *(optional)* | `OS_CLUSTER`, `OS_USER`, `OS_PASS` *(only if not using `.env`)* | `OS_CLUSTER`, `OS_USER`, `OS_PASS` *(only if not using `.env`)* |

Inspect/test the MCP server interactively in a browser without any AI client:
```bash
# With uv:
npx @modelcontextprotocol/inspector uv run --directory /ABSOLUTE/PATH/TO/os_ro_mcp os-ro-mcp

# With venv / pip:
npx @modelcontextprotocol/inspector /ABSOLUTE/PATH/TO/os_ro_mcp/.venv/bin/python /ABSOLUTE/PATH/TO/os_ro_mcp/server.py
```

</details>

---

## Step 3: Try Your First Prompts

Once connected, paste any of these into your AI tool to confirm end-to-end access:

- *"Summarize the data in OpenSearch — what index families do I have access to and how large are they?"*
- *"How much data was ingested in the last 24 hours?"*
- *"List all dashboards and visualizations I can access."*
- *"List all OpenSearch Anomaly Detection detectors I can access."*
- *"How much data was ingested into Rucio indices between `2026-12-17T00:00:00Z` and `2026-12-18T00:00:00Z`?"*

---

## Troubleshooting (First-Time MCP Gotchas)

<details>
<summary><strong>Click here if the server doesn't show up or fails to connect</strong></summary>

1. **Always test the server standalone first:**
   ```bash
   cd /ABSOLUTE/PATH/TO/os_ro_mcp
   uv run python test_mcp.py --live       # if using uv
   # OR:
   .venv/bin/python test_mcp.py --live    # if using venv + requirements.txt
   ```
   If this fails, fix `.env` or network/VPN access before debugging your AI app.

2. **Desktop app didn't pick up config changes:**
   Fully **Quit** (`Cmd + Q` on macOS, or Exit from system tray on Windows) and relaunch the app. Closing the window does not restart MCP servers.

3. **`spawn uv ENOENT` or `ModuleNotFoundError: No module named 'mcp'`:**
   - GUI apps don't read your `.zshrc`/`.bash_profile` and don't activate your `venv`/`conda` automatically.
   - If using `uv`: replace `"uv"` with the full path from `which uv`.
   - If using `venv`/`pip`/`conda`: do **not** put `"python3"` as the command — put the **full path to the virtualenv/conda Python** (e.g. `/Users/you/src/os_ro_mcp/.venv/bin/python` or `which python` inside your conda env).

4. **Didn't install dependencies yet:**
   Run `uv sync` **or** `python3 -m venv .venv && .venv/bin/pip install -r requirements.txt` inside `os_ro_mcp` while online.

5. **Config file fails to parse:**
   - **JSON files** (Claude, Cursor, VS Code, Gemini, Pi): check for trailing commas after the last item, missing quotes, or unescaped Windows backslashes (`\\`).
   - **Codex CLI**: remember `~/.codex/config.toml` is **TOML**, not JSON.

6. **Where to find error logs:**
   - **Claude Desktop (macOS):** `~/Library/Logs/Claude/mcp-server-opensearch-ro.log`
   - **Claude Desktop (Windows):** `%APPDATA%\Claude\Logs\mcp-server-opensearch-ro.log`
   - **Claude Code / Codex / Gemini / Pi:** run `/mcp` in the session to see the connection status and stderr output.

</details>

---

## Engineering Walkthrough (For Scientific Programmers & First-Time MCP Builders)

If your background is scientific computing (Fortran, analysis scripts, ROOT/Jupyter notebooks, or shell pipelines), modern production Python can look very different from a standalone script. This repository is structured as a compact, real-world blueprint showing **when to delegate to battle-tested libraries instead of hand-rolling plumbing**.

Expand any lesson below to walk through the architecture, library choices, and hands-on exercises.

<details>
<summary><strong>Lesson 1: What MCP Actually Is (Just Unix <code>stdin</code>/<code>stdout</code> Pipes — No Magic)</strong></summary>

If you understand a Unix pipe (`prog_a | prog_b`), you already understand local MCP.

There is **no HTTP server, no listening TCP port, and no background daemon**. When you ask Claude, Codex, Pi, or VS Code a question, the AI app spawns `server.py` (via `uv` or `.venv/bin/python`) as a child process and exchanges **one JSON object per line** over `stdin` and `stdout` (using [JSON-RPC 2.0](https://www.jsonrpc.org/specification)):

```text
┌──────────────────────────────────────────────────────────┐
│  AI Client (Claude Desktop / Codex / Pi / VS Code / etc.)│
└──────────────┬─────────────────────────────▲─────────────┘
               │ stdin (1 JSON line/msg)     │ stdout (1 JSON line/reply)
               ▼                             │   [stderr = human logs ONLY]
┌──────────────────────────────────────────────────────────┐
│  server.py  (official `mcp` FastMCP + Pydantic schemas)  │
└──────────────┬─────────────────────────────▲─────────────┘
               │ Python method calls         │ orjson JSON text
               ▼                             │
┌──────────────────────────────────────────────────────────┐
│  opensearch_client/  (config, sanitize, models, queries) │
│  (`opensearch-py` + `pydantic-settings` + `orjson`)      │
└──────────────┬─────────────────────────────▲─────────────┘
               │ HTTPS + Basic Auth + 3x retry│ Compact JSON
               ▼                             │
┌──────────────────────────────────────────────────────────┐
│  OpenSearch Cluster (read-only user)                     │
└──────────────────────────────────────────────────────────┘
```

The protocol lifecycle is just **4 message types** (all handled automatically by `FastMCP` in [`server.py`](server.py)):

1. **`initialize`** (client → server): *"What protocol version and capabilities do you speak?"* Server replies with its version, `serverInfo`, `capabilities`, and `instructions`.
2. **`notifications/initialized`** (client → server): One-way notification (no `id` field, so the server does not reply).
3. **`tools/list`** (client → server): *"What functions can I call, and what arguments do they take?"* `FastMCP` auto-generates JSON Schema from our Python type annotations and Pydantic `Field(...)` metadata.
4. **`tools/call`** (client → server): *"Run `summarize_ingestion` with `{"start": "now-24h"}`."* `FastMCP` validates the arguments with Pydantic, calls the Python function, and returns the result.

See [`examples/02_call_from_cli.sh`](examples/02_call_from_cli.sh) to run this exact conversation directly from bash with zero AI involved.

</details>

<details>
<summary><strong>Lesson 2: Why Build an MCP Server Instead of Letting an AI Run <code>curl</code> or Bash?</strong></summary>

A very common first reaction is: *"Why not just give the AI a shell script or tell it to run `curl` with my `.env`?"*

| Concern | Ad-hoc `curl` / Bash Script | This MCP Server (`os-ro-mcp`) |
| --- | --- | --- |
| **Credential safety** | Passwords easily leak into shell history, chat transcripts, or LLM prompts. | The LLM **never sees** `OS_USER` or `OS_PASS`. Credentials stay inside `pydantic-settings` `SecretStr`. |
| **Read-only enforcement** | Relies on politely asking the LLM *"please don't delete anything."* | Enforced **in code**: only read-only endpoints exist, and `sanitize_query_json()` blocks scripts and mutation keys before `opensearch-py` sends anything. |
| **Signal-to-noise (tokens)** | Raw OpenSearch responses can dump megabytes of JSON into the LLM context window. | Server aggregates rolling indices into families and uses `filter_path` so the LLM receives a compact summary. |
| **Reliability** | One transient `503` or syntax typo wastes turns or fails mid-pipeline. | `opensearch-py` automatically pools connections and retries transient `429`/`5xx`/timeout failures. |
| **Portability across tools** | Custom glue per shell/IDE; doesn't work at all in Claude Desktop or Cursor. | Write once, plug into **every** CLI, IDE, and desktop app using the exact same server. |

</details>

<details>
<summary><strong>Lesson 3: Don't Hand-Roll Plumbing — Production Python Habits Shown in This Repo</strong></summary>

A classic trap when moving from scientific scripts to production tools is writing 300 lines of custom HTTP, `.env`, JSON, and protocol code by hand. Here is how each layer in this repository delegates to the right standard library instead:

1. **Delegate OpenSearch transport to `opensearch-py` (don't hand-roll `urllib` + `time.sleep`)**
   In [`opensearch_client/__init__.py`](opensearch_client/__init__.py), `OpenSearch(...)` handles HTTPS/TLS certificate verification, HTTP connection pooling, Basic Auth, URL encoding, and retries (`max_retries=3`, `retry_on_timeout=True`, `retry_on_status=(429, 500, 502, 503, 504)`) while failing immediately on permanent `400`/`401`/`403`/`404` errors. When an OpenSearch plugin endpoint has no typed helper (like Anomaly Detection in [`opensearch_client/plugins.py`](opensearch_client/plugins.py)), `client.transport.perform_request(...)` gives you raw REST access while still reusing that exact same TLS, auth, `orjson`, and retry stack.

2. **Delegate `.env` loading and secret masking to `pydantic-settings` + `SecretStr`**
   In [`opensearch_client/config.py`](opensearch_client/config.py), `OpenSearchSettings(BaseSettings)` validates that `OS_CLUSTER` is a real HTTP/HTTPS URL (`AnyHttpUrl`), reads `.env` relative to the repo root (`Path(__file__).resolve().parent.parent`, so `cwd` never breaks desktop apps), lets OS env vars override `.env`, and wraps `OS_PASS` in `SecretStr` so printing or logging the config displays `**********` instead of leaking your password.

3. **Delegate JSON parsing/validation to `orjson` + Pydantic v2**
   - `OrjsonSerializer` ([`opensearch_client/config.py`](opensearch_client/config.py)) plugs Rust-backed `orjson` directly into `opensearch-py` for fast, strict RFC 8259 JSON parsing/serialization.
   - Typed Pydantic response models in [`opensearch_client/models.py`](opensearch_client/models.py) (`ResolveIndexResponse`, `IndexStatsResponse`, `IngestionSearchResponse`, `SavedObjectsResponse`) replace brittle nested `.get("a", {}).get("b", {}).get("c", 0)` chains while safely ignoring extra OpenSearch fields (`extra="ignore"`).

4. **Delegate MCP protocol framing to the official `mcp` SDK (`FastMCP`)**
   [`server.py`](server.py) is ~140 lines of pure declarative `@mcp.tool(...)` functions. `FastMCP` handles JSON-RPC 2.0 framing, protocol negotiation, argument validation, `ToolAnnotations(readOnlyHint=True)`, and `initialize` instructions automatically — and lets you switch from `stdio` to `streamable-http` in one line if you ever need a remote server.

5. **Still write domain-specific security guards where libraries can't know your policy**
   Libraries handle transport and parsing, *not* your cluster's read-only policy. So we keep two focused, well-tested domain guards in [`opensearch_client/sanitize.py`](opensearch_client/sanitize.py):
   - `sanitize_index_name()` blocks path traversal (`../_cluster`) and query-string injection (`idx?pretty=true`).
   - `sanitize_query_json()` parses with `orjson`, strips control characters, blocks Painless `script`/`delete_by_query`, limits nesting depth, and clamps `size`.

6. **Keep `stdout` sacred and schemas strict across all AI providers**
   - In a stdio MCP server, `stdout` is the JSON-RPC wire — never `print()` debug output to `stdout` (always use `file=sys.stderr`).
   - Tool parameters avoid JSON Schema union types (`anyOf` / `["object", "string"]`) so OpenAI/Codex, Gemini, and Anthropic clients all accept the schemas cleanly.

7. **Pin dependencies (`pyproject.toml` + `uv.lock` + `requirements.txt`) and test offline with `pytest`**
   [`pyproject.toml`](pyproject.toml) + `uv.lock` (for `uv`) and [`requirements.txt`](requirements.txt) (for `venv`/`pip`/`conda`) eliminate "works on my laptop" dependency drift — and CI tests both paths on every push. [`test_mcp.py`](test_mcp.py) runs offline in ~1 second using `pytest` + mocked `opensearch-py` plus a real subprocess stdio handshake test, reserving `--live` for real cluster checks.

</details>

<details>
<summary><strong>Lesson 4: Hands-On Exercises (Learn by Extending It)</strong></summary>

Try these 3 short exercises (~10 minutes total) to solidify how production MCP servers work before building one for another lab service (Grafana, Rucio, SLURM, Postgres, etc.):

1. **Talk to the server without any AI (2 min):**
   Run `bash examples/02_call_from_cli.sh` to see raw JSON-RPC over stdio, then run `uv run python examples/03_call_from_llm_agent.py --demo` (or `.venv/bin/python examples/03_call_from_llm_agent.py --demo`) to watch the 4-step tool-calling loop that Claude/Codex/Pi execute behind the scenes.

2. **Expose another MCP tool in 5 lines of code (5 min):**
   `OpenSearchClient.get_auth_info()` **already exists** in [`opensearch_client/plugins.py`](opensearch_client/plugins.py) (it calls `/_plugins/_security/authinfo` to show your roles and tenants).
   - Add a `@mcp.tool(annotations=READ_ONLY_ANNOTATIONS)` function `get_auth_info() -> str:` in [`server.py`](server.py) that returns `_to_json_text(get_client().get_auth_info())`.
   - Notice you don't have to write any JSON Schema by hand — `FastMCP` + Pydantic generate it for you!
   - Update the expected tool list in [`test_mcp.py`](test_mcp.py) and run `uv run pytest` (or `.venv/bin/pytest`).

3. **See why `stdout` discipline matters (2 min):**
   Temporarily add `print("debug: starting")` inside `main()` in [`server.py`](server.py), then run `uv run pytest` (or `.venv/bin/pytest`). Watch `test_stdio_mcp_handshake_schemas_and_sanitizer` immediately fail on malformed JSON. Change it to `print("debug: starting", file=sys.stderr)` and watch the test pass again (then remove the debug line).

</details>

---

## MCP Tools Exposed

| Tool | Read-Only | Purpose |
| --- | :---: | --- |
| `summarize_indices` | Yes | Lists accessible indices grouped by logical family with doc counts and primary/total sizes. |
| `list_dashboards_and_visualizations` | Yes | Lists IDs, types, titles, and tenants of accessible dashboards and visualizations. |
| `summarize_ingestion` | Yes | Summarizes docs & estimated storage ingested over a time range (`start`, `end`, optional `index_pattern` / `sum_field`). |
| `list_anomaly_detectors` | Yes | Lists Anomaly Detection detectors via `client.transport.perform_request(...)` — a minimal example of calling a plugin REST endpoint not wrapped by `opensearch-py`. |
| `query_opensearch` | Yes | Runs a read-only, JSON-sanitized `_search` query against an accessible index pattern. |

## Three Ways to Call This MCP (Educational Examples)

See the [`examples/`](examples/) directory for three standalone walkthroughs (all work with either `uv` or `.venv/bin/python`):

1. **From normal Python** ([`examples/01_call_from_python.py`](examples/01_call_from_python.py), using [`examples/_mcp_stdio.py`](examples/_mcp_stdio.py)) — connects to `server.py` over stdio (`initialize` → `notifications/initialized` → `tools/list` → `tools/call`) and prints index, dashboard, and 24h ingestion summaries:
   ```bash
   uv run python examples/01_call_from_python.py
   # or: .venv/bin/python examples/01_call_from_python.py
   ```
2. **From the command line** ([`examples/02_call_from_cli.sh`](examples/02_call_from_cli.sh)) — auto-detects `.venv/bin/python` and pipes raw newline-delimited JSON-RPC 2.0 frames through `examples/_mcp_stdio.py` into `server.py` (cleanly waiting for replies with no `sleep` hacks):
   ```bash
   bash examples/02_call_from_cli.sh
   ```
3. **Triggered by an LLM agent** ([`examples/03_call_from_llm_agent.py`](examples/03_call_from_llm_agent.py), using [`examples/_llm_backends.py`](examples/_llm_backends.py)) — shows the exact ~35-line tool-calling loop that agents like Pi/Claude/Codex run under the hood:
   ```bash
   # Demo mode (no LLM API key needed — simulates the LLM while making REAL MCP calls):
   uv run python examples/03_call_from_llm_agent.py --demo
   # or: .venv/bin/python examples/03_call_from_llm_agent.py --demo

   # Live mode with OpenAI (or local Ollama / vLLM via OPENAI_BASE_URL + OPENAI_MODEL):
   OPENAI_API_KEY=sk-... uv run python examples/03_call_from_llm_agent.py \
     "How much data was ingested in the last 24hr for DUNE?"
   ```

## Project Layout

```text
os_ro_mcp/
├── pyproject.toml                          # Dependencies (opensearch-py, mcp, pydantic, orjson) & uv config
├── uv.lock                                 # Reproducible dependency lockfile for `uv sync`
├── requirements.txt                        # Same dependencies for classic `venv` / `conda` + `pip`
├── server.py                               # Official MCP SDK (FastMCP) stdio server
├── opensearch_client/                      # Read-only OpenSearch client split into small modules
│   ├── __init__.py                         # OpenSearchClient facade (TLS, auth, orjson, 3x retries)
│   ├── config.py                           # pydantic-settings (.env + SecretStr) & OrjsonSerializer
│   ├── sanitize.py                         # Query DSL & index-name sanitizers + formatting helpers
│   ├── models.py                           # Pydantic v2 OpenSearch response schemas
│   ├── indices.py                          # Accessible index resolution, stats, and family summaries
│   ├── ingestion.py                        # Time-window ingestion aggregation & sanitized _search
│   └── plugins.py                          # Security authinfo, .kibana* dashboards, Anomaly Detection
├── test_mcp.py                             # pytest unit/stdio suite + optional --live cluster checks
├── examples/
│   ├── _mcp_stdio.py                       # Shared stdio JSON-RPC helper for the Python examples
│   ├── _llm_backends.py                    # OpenAI-compatible HTTP + offline --demo LLM adapters
│   ├── 01_call_from_python.py              # (i)   Call the MCP server from normal Python
│   ├── 02_call_from_cli.sh                 # (ii)  Call the MCP server from the command line
│   └── 03_call_from_llm_agent.py           # (iii) Trigger MCP tools from an LLM agent loop
├── assets/
│   ├── logo.jpg                            # GitHub banner logo
│   └── octopus.svg                         # Standalone reusable vector octopus emblem (transparent)
├── .gitignore                              # Blocks .env, .venv, swap/backup files, and Python caches
├── .githooks/pre-commit                    # Local git hook blocking .env / hardcoded secrets
├── .github/workflows/ci.yml                # GitHub Actions secret check + both `uv` & `pip` CI jobs
├── .pi/mcp.json                            # Project-level Pi MCP auto-discovery config
├── .agents/skills/opensearch-dune/SKILL.md # Optional agent skill for DUNE queries & summaries
├── .env.example                            # Safe template for OS_CLUSTER, OS_USER, OS_PASS (tracked)
└── .env                                    # Your private local credentials (NEVER committed)
```

## Testing

```bash
# Offline unit tests & MCP stdio protocol tests (pick either):
uv run pytest
.venv/bin/pytest

# Secret / .env leak guard across the repository:
python3 .githooks/pre-commit --check-repo

# Live integration checks against the cluster configured in .env:
uv run python test_mcp.py --live
# or: .venv/bin/python test_mcp.py --live
```

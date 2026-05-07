# Zotero MCP Server

A full **Model Context Protocol** server for the [Zotero](https://www.zotero.org/) reference manager.  Lets any MCP-compatible AI assistant (Claude Desktop, Open WebUI, etc.) search, add, organise, and export references from your local Zotero library through natural-language prompts.

## How it works

The server communicates with the **Zotero desktop app** running on the same machine via two local HTTP interfaces:

| Interface | URL | Purpose |
|-----------|-----|---------|
| Zotero local Web API | `http://127.0.0.1:23119/api/` | Full CRUD on library (introduced in Zotero 7) |
| Better BibTeX JSON-RPC | `http://127.0.0.1:23119/better-bibtex/json-rpc` | Rich BibTeX / BibLaTeX export |

No Zotero cloud account is required for local use.  The server also calls the [CrossRef public API](https://api.crossref.org/) for DOI-based metadata lookup.

---

## Prerequisites

### 1. Zotero 7 (required)

Download and install from [zotero.org/download](https://www.zotero.org/download/).  The local Web API is a Zotero 7 feature; earlier versions are not supported.

### 2. Better BibTeX plugin (required for BibTeX export)

Better BibTeX adds citekey management and richer bibliography export.

1. Download the latest `.xpi` file from [https://retorque.re/zotero-better-bibtex/](https://retorque.re/zotero-better-bibtex/).
2. In Zotero: **Tools → Add-ons → Install Add-on From File…** → select the `.xpi`.
3. Restart Zotero.

> **Note:** Tools that do not use `export_bibliography` with BibTeX / BibLaTeX format work without Better BibTeX.

### 3. Local API key (recommended for write access)

Zotero 7 requires a local API key for write operations (adding items, creating collections, etc.).

1. In Zotero: **Edit → Preferences → Advanced → API**.
2. Click **Create new private key**.
3. Copy the key and set it as the `ZOTERO_API_KEY` environment variable (see Configuration below).

> Read-only operations may work without a key on localhost, but a key is recommended for all use.

---

## Installation

```bash
# From the zotero_mcp directory
pip install -e .
```

Or with `uv`:

```bash
uv pip install -e .
```

This installs the `zotero-mcp` console script.

---

## Configuration

All settings are read from environment variables.  Set them in your shell profile or pass them directly to Claude Desktop via the config snippet (see below).

| Variable | Default | Description |
|----------|---------|-------------|
| `ZOTERO_BASE_URL` | `http://127.0.0.1:23119` | Base URL of the Zotero local server. |
| `ZOTERO_API_KEY` | *(empty)* | Local API key for write access. Generate in Zotero → Edit → Preferences → Advanced → API. |
| `ZOTERO_USER_ID` | *(auto-detected)* | Your numeric Zotero user ID.  Auto-detected from `GET /api/` if not set. |

---

## Claude Desktop configuration

Add the following to your `claude_desktop_config.json`:

```json
{
  "mcpServers": {
    "zotero": {
      "command": "zotero-mcp",
      "args": ["--transport", "stdio"],
      "env": {
        "ZOTERO_API_KEY": "your_local_api_key_here",
        "ZOTERO_USER_ID": "123456"
      }
    }
  }
}
```

Config file locations:
- **macOS:** `~/Library/Application Support/Claude/claude_desktop_config.json`
- **Windows:** `%APPDATA%\Claude\claude_desktop_config.json`
- **Linux:** `~/.config/Claude/claude_desktop_config.json`

> Replace `your_local_api_key_here` and `123456` with your actual key and user ID.  You can omit `ZOTERO_USER_ID` and the server will auto-detect it, but providing it avoids one extra API call on startup.

---

## Available Tools

| Tool | Description |
|------|-------------|
| `search_library` | Full-text search across titles, authors, abstracts, and tags. |
| `get_item` | Full metadata for an item by its eight-character key. |
| `add_item_by_doi` | Import a reference by DOI (CrossRef metadata lookup). |
| `add_item_by_url` | Add a webpage item from a URL. |
| `add_pdf` | Link a local PDF file as a standalone attachment. |
| `create_collection` | Create a new collection (folder). |
| `add_to_collection` | Add an item to a collection. |
| `list_collections` | List all collections with item counts. |
| `get_collection_items` | Get all items in a collection. |
| `add_tag` | Tag an item. |
| `get_items_by_tag` | Get all items with a given tag. |
| `export_bibliography` | Export items as BibTeX, BibLaTeX, APA, or Chicago. |
| `get_notes` | Retrieve all notes on an item. |
| `add_note` | Attach a note to an item. |
| `sync` | Check Zotero connectivity and sync status. |
| `batch_import_pdfs` | Import every PDF in a folder into a collection. |

## Available Resources

| URI | Description |
|-----|-------------|
| `zotero://library/collections` | Live snapshot of the full collection tree. |
| `zotero://item/{key}` | Full detail for a single item by key. |
| `zotero://collection/{id}/items` | All items in a specific collection. |

---

## Example prompts

```
Search my Zotero library for papers about transfer learning and structural health monitoring.
```

```
Add the paper with DOI 10.1016/j.ymssp.2022.109416 to my Zotero library and tag it "SHM" and "CNN".
```

```
Create a Zotero collection called "Chapter 2 Sources" and move all items tagged "SHM" into it.
```

```
Export my "Chapter 2 Sources" collection as BibLaTeX.
```

```
Import all PDFs from C:/Users/user/Downloads/papers into a Zotero collection named "To Read".
```

---

## Troubleshooting

**"Cannot connect to Zotero"**
→ Make sure the Zotero desktop app is running.  The local API server starts automatically when Zotero is open.

**Write operations fail with 403 Forbidden**
→ Set `ZOTERO_API_KEY` in your environment.  Generate a key in Zotero → Edit → Preferences → Advanced → API.

**`export_bibliography` with `biblatex` fails**
→ Install the Better BibTeX plugin (see Prerequisites above).

**Auto-detection of user ID fails**
→ Set `ZOTERO_USER_ID` explicitly.  Your numeric user ID is visible at `zotero.org → Account → Settings` or in the URL bar when logged in.

**Items added by DOI are missing some fields**
→ CrossRef coverage varies by publisher.  After import, you can manually complete the record in Zotero.

---

## Running with SSE transport (advanced)

To serve multiple clients over HTTP:

```bash
zotero-mcp --transport sse --host 127.0.0.1 --port 8001
```

Then point your MCP client at `http://127.0.0.1:8001/sse`.

---

## Development

```bash
# Install with dev dependencies
pip install -e ".[dev]"

# Lint
ruff check zotero_mcp/

# Type-check
mypy zotero_mcp/

# Run tests (requires a running Zotero instance or mocked responses)
pytest
```

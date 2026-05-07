"""Zotero MCP Server — Model Context Protocol interface for the Zotero reference manager.

Exposes the full Zotero local API as MCP tools and resources so that any
MCP-compatible AI assistant (Claude Desktop, Open WebUI, etc.) can search,
add, organise, and export references through natural-language prompts.

The server communicates with the **Zotero desktop app** running on the same
machine via:

* The **Zotero local Web API** (``http://127.0.0.1:23119/api/``) introduced
  in Zotero 7 — used for all CRUD operations on the library.
* The **Better BibTeX JSON-RPC endpoint**
  (``http://127.0.0.1:23119/better-bibtex/json-rpc``) — used for rich
  BibTeX / BibLaTeX export (requires the Better BibTeX plugin).

Usage
-----
stdio (default, for Claude Desktop)::

    zotero-mcp

SSE (HTTP, for remote / multi-client deployments)::

    zotero-mcp --transport sse [--host 0.0.0.0] [--port 8001]

Install::

    pip install -e .          # inside zotero_mcp/
"""

__version__ = "0.1.0"
__all__ = ["__version__"]

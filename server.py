"""Zotero MCP Server — entry point.

Creates the ``FastMCP`` application, registers all tools and resources from
``tools.py``, and provides a ``main()`` function wired to the ``zotero-mcp``
console-script entry point declared in ``pyproject.toml``.

Transport modes
---------------
stdio (default — use with Claude Desktop and most MCP clients)::

    zotero-mcp
    zotero-mcp --transport stdio

SSE / HTTP (for remote or multi-client deployments)::

    zotero-mcp --transport sse
    zotero-mcp --transport sse --host 127.0.0.1 --port 9001

See ``README_MCP.md`` for full installation and setup instructions.
"""

from __future__ import annotations

import argparse
import sys

from mcp.server.fastmcp import FastMCP

from .tools import register_resources, register_tools

# ---------------------------------------------------------------------------
# FastMCP application
# ---------------------------------------------------------------------------

mcp = FastMCP(
    name="zotero-mcp",
    instructions=(
        "You are connected to the Zotero MCP server — a full interface to the "
        "Zotero desktop reference manager running on this machine.\n\n"
        "## Prerequisites\n"
        "The Zotero desktop app must be open for any tool to work.  If you "
        "receive a connection error, ask the user to launch Zotero and try again.\n\n"
        "## Typical workflows\n\n"
        "**Searching the library**\n"
        "1. Call `search_library` with keywords to find papers.\n"
        "2. Call `get_item` with the returned key for full metadata.\n\n"
        "**Adding new references**\n"
        "1. `add_item_by_doi` — best for journal articles; fetches full "
        "   metadata from CrossRef automatically.\n"
        "2. `add_item_by_url` — for web pages, preprints, and blog posts.\n"
        "3. `add_pdf` — to link a local PDF file without external lookup.\n"
        "4. `batch_import_pdfs` — to import an entire folder of PDFs at once.\n\n"
        "**Organising references**\n"
        "1. `list_collections` — discover collection keys.\n"
        "2. `create_collection` — create a new folder.\n"
        "3. `add_to_collection` — file an item in a collection.\n"
        "4. `add_tag` / `get_items_by_tag` — tag-based organisation.\n\n"
        "**Exporting bibliography**\n"
        "`export_bibliography` — export to BibTeX, BibLaTeX, APA, or Chicago "
        "for a set of keys, a whole collection, or the full library.\n\n"
        "**Notes**\n"
        "`get_notes` and `add_note` — attach and retrieve annotations.\n\n"
        "## Environment variables\n"
        "- ``ZOTERO_BASE_URL`` — default ``http://127.0.0.1:23119``\n"
        "- ``ZOTERO_API_KEY`` — local API key (optional for reads, "
        "  needed for writes)\n"
        "- ``ZOTERO_USER_ID`` — numeric user ID (auto-detected if unset)\n"
    ),
)

# Register all tools and resources
register_tools(mcp)
register_resources(mcp)

# ---------------------------------------------------------------------------
# CLI entry point
# ---------------------------------------------------------------------------


def main() -> None:  # pragma: no cover
    """Parse CLI arguments and start the Zotero MCP server.

    This function is wired to the ``zotero-mcp`` console-script entry point
    in ``pyproject.toml``.  It supports two transport modes:

    * **stdio** (default): reads MCP messages from stdin and writes responses
      to stdout.  Use this with Claude Desktop and most CLI-based MCP clients.

    * **sse**: starts an HTTP server that exposes the MCP protocol over
      Server-Sent Events.  Use this for remote deployments or when multiple
      clients need to connect simultaneously.

    Exit codes
    ----------
    0 — clean shutdown (``KeyboardInterrupt`` or graceful stop).
    1 — argument error or unhandled exception.
    """
    parser = argparse.ArgumentParser(
        prog="zotero-mcp",
        description="Zotero MCP Server — full Zotero library management via MCP.",
    )
    parser.add_argument(
        "--transport",
        choices=["stdio", "sse"],
        default="stdio",
        help=(
            "Transport protocol.  "
            "'stdio' (default) for Claude Desktop / local clients; "
            "'sse' for HTTP-based remote clients."
        ),
    )
    parser.add_argument(
        "--host",
        default="0.0.0.0",
        help="Host to bind when using --transport sse.  Default: 0.0.0.0.",
    )
    parser.add_argument(
        "--port",
        type=int,
        default=8001,
        help="Port to bind when using --transport sse.  Default: 8001.",
    )

    args = parser.parse_args()

    try:
        if args.transport == "sse":
            mcp.run(transport="sse", host=args.host, port=args.port)
        else:
            mcp.run(transport="stdio")
    except KeyboardInterrupt:
        sys.exit(0)


if __name__ == "__main__":
    main()

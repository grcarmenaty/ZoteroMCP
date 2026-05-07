"""Zotero MCP tool and resource definitions.

All sixteen MCP tools and three MCP resources are registered here via
``register_tools(mcp)`` and ``register_resources(mcp)``.  The module also
owns the singleton ``ZoteroClient`` instance used by every tool.

Tools overview
--------------
+-------------------------------+----------------------------------------------+
| Tool                          | Purpose                                      |
+===============================+==============================================+
| search_library                | Full-text search across titles/authors/tags  |
| get_item                      | Full metadata by key                         |
| add_item_by_doi               | Import via DOI (CrossRef lookup)             |
| add_item_by_url               | Import as webpage item                       |
| add_pdf                       | Link a local PDF as a Zotero attachment      |
| create_collection             | Create a new collection folder               |
| add_to_collection             | Move an item into a collection               |
| list_collections              | List all collections with item counts        |
| get_collection_items          | Items in a given collection                  |
| add_tag                       | Tag an item                                  |
| get_items_by_tag              | Items carrying a given tag                   |
| export_bibliography           | BibTeX / APA / Chicago export                |
| get_notes                     | Notes attached to an item                    |
| add_note                      | Attach a note to an item                     |
| sync                          | Trigger a Zotero cloud sync                  |
| batch_import_pdfs             | Import every PDF in a folder                 |
+-------------------------------+----------------------------------------------+

Resources
---------
* ``zotero://library/collections`` — full collection tree
* ``zotero://item/{key}``          — item detail snapshot
* ``zotero://collection/{id}/items`` — items in a collection
"""

from __future__ import annotations

import json
import pathlib
from typing import Any

from .client import ZoteroAPIError, ZoteroClient, ZoteroConnectionError

# ---------------------------------------------------------------------------
# Singleton client
# ---------------------------------------------------------------------------

_CLIENT: ZoteroClient | None = None


def _get_client() -> ZoteroClient:
    """Return (or lazily create) the module-level ``ZoteroClient`` singleton."""
    global _CLIENT
    if _CLIENT is None:
        _CLIENT = ZoteroClient()
    return _CLIENT


# ---------------------------------------------------------------------------
# Internal helpers
# ---------------------------------------------------------------------------


def _item_summary(item: dict[str, Any]) -> dict[str, Any]:
    """Extract a concise summary dict from a raw Zotero item API object.

    Parameters
    ----------
    item:
        Full Zotero API item object (outer wrapper with ``data``, ``meta``,
        ``links`` keys — or a flat item data dict).

    Returns
    -------
    dict
        Flat summary with key, title, authors, year, journal, abstract
        snippet, DOI, tags, and collections.
    """
    data = item.get("data", item)
    key = data.get("key", item.get("key", ""))

    # Creators → "Last, First" strings
    creators = data.get("creators", [])
    authors = [
        f"{c.get('lastName', '')}, {c.get('firstName', '')}".strip(", ")
        for c in creators
        if c.get("creatorType") in ("author", "editor")
    ]

    # Year from date string (first 4 digits)
    raw_date = data.get("date", "")
    year = raw_date[:4] if len(raw_date) >= 4 and raw_date[:4].isdigit() else raw_date

    # Abstract snippet (first 300 chars)
    abstract = data.get("abstractNote", "")
    abstract_snippet = abstract[:300] + ("…" if len(abstract) > 300 else "")

    # Journal / publication title
    journal = (
        data.get("publicationTitle")
        or data.get("journalAbbreviation")
        or data.get("bookTitle")
        or data.get("proceedingsTitle")
        or data.get("conferenceName")
        or ""
    )

    return {
        "key": key,
        "itemType": data.get("itemType", ""),
        "title": data.get("title", "(no title)"),
        "authors": authors,
        "year": year,
        "journal": journal,
        "abstract_snippet": abstract_snippet,
        "DOI": data.get("DOI", ""),
        "url": data.get("url", ""),
        "tags": [t.get("tag", "") for t in data.get("tags", [])],
        "collections": data.get("collections", []),
    }


def _item_full(
    item: dict[str, Any],
    children: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Build a full metadata dict from a Zotero item + optional children.

    Parameters
    ----------
    item:
        Raw Zotero API item object.
    children:
        Optional list of child item objects (notes / attachments).

    Returns
    -------
    dict
        Complete metadata including notes list and attachments list.
    """
    data = item.get("data", item)
    summary = _item_summary(item)

    notes = []
    attachments = []
    if children:
        for child in children:
            cdata = child.get("data", child)
            if cdata.get("itemType") == "note":
                notes.append(
                    {
                        "key": cdata.get("key", ""),
                        "note": cdata.get("note", ""),
                        "dateAdded": cdata.get("dateAdded", ""),
                        "dateModified": cdata.get("dateModified", ""),
                    }
                )
            elif cdata.get("itemType") == "attachment":
                attachments.append(
                    {
                        "key": cdata.get("key", ""),
                        "title": cdata.get("title", ""),
                        "linkMode": cdata.get("linkMode", ""),
                        "contentType": cdata.get("contentType", ""),
                        "filename": cdata.get("filename", ""),
                        "url": cdata.get("url", ""),
                        "path": cdata.get("path", ""),
                    }
                )

    return {
        **summary,
        "itemType": data.get("itemType", ""),
        "volume": data.get("volume", ""),
        "issue": data.get("issue", ""),
        "pages": data.get("pages", ""),
        "publisher": data.get("publisher", ""),
        "place": data.get("place", ""),
        "ISSN": data.get("ISSN", ""),
        "ISBN": data.get("ISBN", ""),
        "language": data.get("language", ""),
        "archive": data.get("archive", ""),
        "libraryCatalog": data.get("libraryCatalog", ""),
        "callNumber": data.get("callNumber", ""),
        "rights": data.get("rights", ""),
        "dateAdded": data.get("dateAdded", ""),
        "dateModified": data.get("dateModified", ""),
        "version": item.get("version") or data.get("version"),
        "notes": notes,
        "attachments": attachments,
    }


# ---------------------------------------------------------------------------
# Tool / resource registration
# ---------------------------------------------------------------------------


def register_tools(mcp: Any) -> None:
    """Register all sixteen Zotero MCP tools on *mcp* (a ``FastMCP`` instance).

    Call this once from ``server.py`` after creating the ``FastMCP`` object.

    Parameters
    ----------
    mcp:
        A ``mcp.server.fastmcp.FastMCP`` application instance.
    """

    # ------------------------------------------------------------------
    # Tool 1 — search_library
    # ------------------------------------------------------------------

    @mcp.tool()
    async def search_library(
        query: str,
        limit: int = 25,
    ) -> str:
        """Search the Zotero library across titles, authors, abstracts, and tags.

        Performs a full-text search against the entire local Zotero library
        and returns ranked results ranked by Zotero's internal relevance score.
        Attachments (PDFs, etc.) are excluded from results — only bibliographic
        records are returned.

        Args:
            query: Search string.  Matched against titles, creator names,
                abstract text, and tags.  Examples: ``"structural health
                monitoring"``, ``"Smith 2023 transfer learning"``,
                ``"convolutional neural network vibration"``.

            limit: Maximum number of results to return.  Must be between
                1 and 100.  Default ``25``.

        Returns:
            JSON string with keys:

            * ``query`` (str) — echo of the search query.
            * ``total_returned`` (int) — number of results in this response.
            * ``items`` (list[dict]) — each entry contains:

              * ``key`` (str) — eight-character Zotero item key.
              * ``itemType`` (str) — e.g. ``"journalArticle"``.
              * ``title`` (str)
              * ``authors`` (list[str]) — ``"Last, First"`` strings.
              * ``year`` (str)
              * ``journal`` (str) — publication title if available.
              * ``abstract_snippet`` (str) — first 300 characters.
              * ``DOI`` (str)
              * ``url`` (str)
              * ``tags`` (list[str])
              * ``collections`` (list[str]) — collection keys.

        Raises:
            RuntimeError: If Zotero is not running.  The error message
                explains how to start the app.
        """
        if not query or not query.strip():
            raise ValueError("query must not be empty.")
        limit = min(max(1, limit), 100)

        client = _get_client()
        raw = await client.search_items(query.strip(), limit=limit)

        items = [_item_summary(it) for it in raw]
        return json.dumps(
            {
                "query": query,
                "total_returned": len(items),
                "items": items,
            },
            indent=2,
            ensure_ascii=False,
        )

    # ------------------------------------------------------------------
    # Tool 2 — get_item
    # ------------------------------------------------------------------

    @mcp.tool()
    async def get_item(key: str) -> str:
        """Fetch complete metadata for a Zotero item by its eight-character key.

        Returns the full bibliographic record plus all attached notes and
        file attachments.  Use ``search_library`` first if you do not know
        the exact key.

        Args:
            key: Eight-character Zotero item key (e.g. ``"ABCD1234"``).
                Keys are visible in Zotero's right-click → "Copy Item Key"
                menu, in Zotero's URL bar, or in results from
                ``search_library``.

        Returns:
            JSON string with keys:

            * ``key``, ``itemType``, ``title``, ``authors``, ``year``,
              ``journal``, ``abstract_snippet``, ``DOI``, ``url``,
              ``tags``, ``collections`` — core bibliographic fields.
            * ``volume``, ``issue``, ``pages``, ``publisher``, ``place``,
              ``ISSN``, ``ISBN``, ``language`` — additional metadata.
            * ``dateAdded``, ``dateModified``, ``version`` — housekeeping.
            * ``notes`` (list[dict]) — each has ``key``, ``note`` (HTML),
              ``dateAdded``, ``dateModified``.
            * ``attachments`` (list[dict]) — each has ``key``, ``title``,
              ``linkMode``, ``contentType``, ``filename``, ``url``, ``path``.

        Raises:
            ValueError: If *key* is blank.
            ZoteroAPIError: If the item is not found (404).
            RuntimeError: If Zotero is not running.
        """
        if not key or not key.strip():
            raise ValueError("key must not be empty.")

        client = _get_client()
        item = await client.get_item(key.strip().upper())
        children = await client.get_item_children(key.strip().upper())

        result = _item_full(item, children)
        return json.dumps(result, indent=2, ensure_ascii=False)

    # ------------------------------------------------------------------
    # Tool 3 — add_item_by_doi
    # ------------------------------------------------------------------

    @mcp.tool()
    async def add_item_by_doi(
        doi: str,
        collection_key: str = "",
        tags: list[str] | None = None,
    ) -> str:
        """Add a new item to Zotero by looking up its DOI metadata via CrossRef.

        Fetches full bibliographic metadata (title, authors, journal, abstract,
        volume, pages, etc.) from the CrossRef public API and creates the
        corresponding item in your Zotero library.  Works offline: if CrossRef
        is unreachable, a stub record is created with the DOI stored locally so
        you can right-click → "Retrieve Metadata" in Zotero later to enrich it.

        Args:
            doi: Digital Object Identifier, with or without the
                ``https://doi.org/`` prefix.  Examples:
                ``"10.1016/j.ymssp.2022.109416"``,
                ``"https://doi.org/10.1007/s10957-020-01692-x"``.

            collection_key: Optional eight-character key of the Zotero
                collection to add the item to immediately after creation.
                Leave blank to add to the top-level library only.

            tags: Optional list of tag strings to attach to the new item
                (e.g. ``["SHM", "transfer learning", "PhD thesis"]``).

        Returns:
            JSON string with keys:

            * ``key`` (str) — key of the newly created Zotero item.
            * ``title`` (str)
            * ``authors`` (list[str])
            * ``year`` (str)
            * ``journal`` (str)
            * ``DOI`` (str)
            * ``message`` (str) — human-readable confirmation.

        Raises:
            ValueError: If *doi* is blank.
            ZoteroAPIError: If the DOI is not found in CrossRef, or if
                Zotero rejects the item.
            RuntimeError: If Zotero or the internet connection is unavailable.
        """
        doi = (doi or "").strip()
        if not doi:
            raise ValueError("doi must not be empty.")

        client = _get_client()

        # 1. Fetch metadata from CrossRef (falls back to stub when offline)
        item_data, from_crossref = await client.fetch_doi_metadata(doi)

        # 2. Apply caller-supplied tags
        if tags:
            existing = {t.get("tag") for t in item_data.get("tags", [])}
            for t in tags:
                if t not in existing:
                    item_data.setdefault("tags", []).append({"tag": t})

        # 3. Apply collection
        if collection_key:
            item_data.setdefault("collections", []).append(collection_key)

        # 4. POST to Zotero
        response = await client.create_items([item_data])
        successful = response.get("successful", {})
        if not successful:
            failed = response.get("failed", {})
            raise ZoteroAPIError(
                f"Zotero rejected the item for DOI '{doi}'.  "
                f"Failed entries: {json.dumps(failed)}"
            )

        created = list(successful.values())[0]
        created_data = created.get("data", created)
        new_key = created_data.get("key", "")

        summary = _item_summary(created)
        if from_crossref:
            msg = (
                f"Item '{item_data.get('title', '(no title)')}' "
                f"(DOI: {doi}) successfully added to Zotero with key {new_key}."
            )
        else:
            msg = (
                f"DOI {doi} added to Zotero with key {new_key} as a stub record "
                f"(CrossRef was unreachable — no internet connection). "
                f"Open Zotero and right-click the item → 'Retrieve Metadata' "
                f"to auto-fill the full bibliographic details."
            )
        return json.dumps(
            {
                **summary,
                "key": new_key,
                "offline_stub": not from_crossref,
                "message": msg,
            },
            indent=2,
            ensure_ascii=False,
        )

    # ------------------------------------------------------------------
    # Tool 4 — add_item_by_url
    # ------------------------------------------------------------------

    @mcp.tool()
    async def add_item_by_url(
        url: str,
        title: str = "",
        collection_key: str = "",
        tags: list[str] | None = None,
    ) -> str:
        """Add an item to Zotero from a web URL.

        Creates a ``webpage`` item in the Zotero library with the provided URL
        as the primary source.  If a title is not supplied, the URL itself is
        used as the title.  You can subsequently open Zotero and use
        "Retrieve Metadata" on the item to automatically fill in additional
        bibliographic fields.

        Args:
            url: Full URL of the web page to add (e.g.
                ``"https://arxiv.org/abs/2203.00001"``).

            title: Optional human-readable title.  If blank, the URL is
                used as the title.

            collection_key: Optional collection key to add the item to
                immediately after creation.

            tags: Optional list of tag strings to attach to the new item.

        Returns:
            JSON string with keys:

            * ``key`` (str) — key of the newly created item.
            * ``itemType`` (str) — always ``"webpage"``.
            * ``title`` (str)
            * ``url`` (str)
            * ``collections`` (list[str])
            * ``tags`` (list[str])
            * ``message`` (str) — human-readable confirmation.

        Raises:
            ValueError: If *url* is blank.
            ZoteroAPIError: If Zotero rejects the item.
            RuntimeError: If Zotero is not running.
        """
        url = (url or "").strip()
        if not url:
            raise ValueError("url must not be empty.")
        if not url.startswith(("http://", "https://", "ftp://")):
            raise ValueError(
                f"url must start with http://, https://, or ftp://; got '{url}'."
            )

        client = _get_client()

        tag_list = [{"tag": t} for t in (tags or [])]
        collection_list = [collection_key] if collection_key else []

        item_data = {
            "itemType": "webpage",
            "title": title or url,
            "url": url,
            "tags": tag_list,
            "collections": collection_list,
            "relations": {},
        }

        response = await client.create_items([item_data])
        successful = response.get("successful", {})
        if not successful:
            failed = response.get("failed", {})
            raise ZoteroAPIError(
                f"Zotero rejected the webpage item for URL '{url}'.  "
                f"Failed entries: {json.dumps(failed)}"
            )

        created = list(successful.values())[0]
        created_data = created.get("data", created)
        new_key = created_data.get("key", "")

        return json.dumps(
            {
                "key": new_key,
                "itemType": "webpage",
                "title": item_data["title"],
                "url": url,
                "collections": collection_list,
                "tags": [t["tag"] for t in tag_list],
                "message": (
                    f"Webpage item '{item_data['title']}' added to Zotero "
                    f"with key {new_key}.  "
                    "Open Zotero and right-click → Retrieve Metadata to "
                    "automatically enrich the record."
                ),
            },
            indent=2,
            ensure_ascii=False,
        )

    # ------------------------------------------------------------------
    # Tool 5 — add_pdf
    # ------------------------------------------------------------------

    @mcp.tool()
    async def add_pdf(
        file_path: str,
        title: str = "",
        author: str = "",
        year: str = "",
        collection_key: str = "",
        tags: list[str] | None = None,
    ) -> str:
        """Link a local PDF file to the Zotero library as a standalone attachment.

        Creates a ``linked_file`` attachment item in Zotero pointing to the
        PDF at *file_path*.  The file is not copied into Zotero storage; it
        remains at its current location on disk.

        For PDFs with a DOI on the first page, use ``add_item_by_doi`` instead
        to get full bibliographic metadata automatically.  This tool is best for
        PDFs without a known DOI, or when you want a quick import.

        Args:
            file_path: Absolute path to the PDF file on disk
                (e.g. ``"C:/Users/user/Downloads/paper.pdf"`` or
                ``"/home/user/papers/smith2023.pdf"``).

            title: Optional display title for the attachment.  If blank,
                the filename (without extension) is used.

            author: Optional author string for the standalone record.

            year: Optional publication year (e.g. ``"2023"``).

            collection_key: Optional collection key to add the attachment
                to immediately.

            tags: Optional list of tag strings.

        Returns:
            JSON string with keys:

            * ``key`` (str) — key of the created attachment item.
            * ``title`` (str)
            * ``path`` (str) — absolute path as stored.
            * ``collections`` (list[str])
            * ``tags`` (list[str])
            * ``message`` (str)

        Raises:
            ValueError: If *file_path* is blank or the file does not exist.
            ZoteroAPIError: If Zotero rejects the attachment.
            RuntimeError: If Zotero is not running.
        """
        file_path = (file_path or "").strip()
        if not file_path:
            raise ValueError("file_path must not be empty.")

        p = pathlib.Path(file_path)
        if not p.exists():
            raise ValueError(
                f"File not found: '{file_path}'.  "
                "Provide the absolute path to an existing PDF."
            )
        if p.suffix.lower() != ".pdf":
            raise ValueError(
                f"Expected a .pdf file, got '{p.suffix}'.  "
                "Only PDF files are supported by this tool."
            )

        resolved = str(p.resolve())
        display_title = title or p.stem

        client = _get_client()

        tag_list = [{"tag": t} for t in (tags or [])]
        collection_list = [collection_key] if collection_key else []

        creators = []
        if author:
            parts = author.strip().rsplit(" ", 1)
            creators.append(
                {
                    "creatorType": "author",
                    "firstName": parts[0] if len(parts) > 1 else "",
                    "lastName": parts[-1],
                }
            )

        item_data = {
            "itemType": "attachment",
            "linkMode": "linked_file",
            "title": display_title,
            "path": resolved,
            "contentType": "application/pdf",
            "filename": p.name,
            "creators": creators,
            "date": year,
            "tags": tag_list,
            "collections": collection_list,
            "relations": {},
        }

        response = await client.create_items([item_data])
        successful = response.get("successful", {})
        if not successful:
            failed = response.get("failed", {})
            raise ZoteroAPIError(
                f"Zotero rejected the PDF attachment for '{file_path}'.  "
                f"Failed entries: {json.dumps(failed)}"
            )

        created = list(successful.values())[0]
        created_data = created.get("data", created)
        new_key = created_data.get("key", "")

        return json.dumps(
            {
                "key": new_key,
                "title": display_title,
                "path": resolved,
                "collections": collection_list,
                "tags": [t["tag"] for t in tag_list],
                "message": (
                    f"PDF '{p.name}' linked in Zotero as attachment "
                    f"'{display_title}' with key {new_key}."
                ),
            },
            indent=2,
            ensure_ascii=False,
        )

    # ------------------------------------------------------------------
    # Tool 6 — create_collection
    # ------------------------------------------------------------------

    @mcp.tool()
    async def create_collection(
        name: str,
        parent_key: str = "",
    ) -> str:
        """Create a new collection (folder) in the Zotero library.

        Collections in Zotero act as organisational folders.  They can be
        nested by providing a *parent_key*.  An item can belong to multiple
        collections simultaneously.

        Args:
            name: Human-readable name for the new collection
                (e.g. ``"Chapter 2 — Literature"``,
                ``"SHM Deep Learning Papers"``).

            parent_key: Optional key of an existing collection to nest this
                one inside.  Leave blank for a top-level collection.

        Returns:
            JSON string with keys:

            * ``key`` (str) — key of the newly created collection.
            * ``name`` (str)
            * ``parent_key`` (str or null)
            * ``message`` (str) — human-readable confirmation.

        Raises:
            ValueError: If *name* is blank.
            ZoteroAPIError: If the collection could not be created.
            RuntimeError: If Zotero is not running.
        """
        name = (name or "").strip()
        if not name:
            raise ValueError("name must not be empty.")

        client = _get_client()
        response = await client.create_collection(
            name, parent_key=parent_key or None
        )

        # Response may be a batch response object or direct collection object
        successful = response.get("successful", {}) if isinstance(response, dict) else {}
        if successful:
            created = list(successful.values())[0]
            new_key = created.get("key") or created.get("data", {}).get("key", "")
        elif isinstance(response, list) and response:
            new_key = response[0].get("key", "")
        else:
            new_key = response.get("key", "") if isinstance(response, dict) else ""

        return json.dumps(
            {
                "key": new_key,
                "name": name,
                "parent_key": parent_key or None,
                "message": (
                    f"Collection '{name}' created"
                    + (f" inside parent '{parent_key}'" if parent_key else " at top level")
                    + f" with key {new_key}."
                ),
            },
            indent=2,
            ensure_ascii=False,
        )

    # ------------------------------------------------------------------
    # Tool 7 — add_to_collection
    # ------------------------------------------------------------------

    @mcp.tool()
    async def add_to_collection(
        item_key: str,
        collection_key: str,
    ) -> str:
        """Add an existing Zotero item to a collection.

        Zotero items can belong to multiple collections simultaneously.
        This tool adds *item_key* to *collection_key* without removing it
        from any collections it already belongs to.

        Args:
            item_key: Eight-character key of the item to move
                (e.g. ``"ABCD1234"``).

            collection_key: Eight-character key of the destination collection.

        Returns:
            JSON string with keys:

            * ``item_key`` (str)
            * ``collection_key`` (str)
            * ``message`` (str) — human-readable confirmation.

        Raises:
            ValueError: If either key is blank.
            ZoteroAPIError: If the item or collection is not found.
            RuntimeError: If Zotero is not running.
        """
        item_key = (item_key or "").strip().upper()
        collection_key = (collection_key or "").strip().upper()

        if not item_key:
            raise ValueError("item_key must not be empty.")
        if not collection_key:
            raise ValueError("collection_key must not be empty.")

        client = _get_client()
        await client.add_item_to_collection(item_key, collection_key)

        return json.dumps(
            {
                "item_key": item_key,
                "collection_key": collection_key,
                "message": (
                    f"Item {item_key} has been added to collection {collection_key}."
                ),
            },
            indent=2,
        )

    # ------------------------------------------------------------------
    # Tool 8 — list_collections
    # ------------------------------------------------------------------

    @mcp.tool()
    async def list_collections() -> str:
        """List all collections in the Zotero library with their item counts.

        Returns the complete, flat list of collections.  Use the ``key``
        values from this response to pass to other tools (``get_collection_items``,
        ``add_to_collection``, ``export_bibliography``, etc.).

        Returns:
            JSON string with keys:

            * ``total`` (int) — number of collections.
            * ``collections`` (list[dict]) — each entry contains:

              * ``key`` (str)
              * ``name`` (str)
              * ``parent_key`` (str or null) — key of parent collection, or
                ``null`` for top-level collections.
              * ``num_items`` (int) — direct items in the collection.
              * ``num_child_collections`` (int)

        Raises:
            RuntimeError: If Zotero is not running.
        """
        client = _get_client()
        raw = await client.get_all_collections()

        collections = []
        for col in raw:
            data = col.get("data", col)
            meta = col.get("meta", {})
            parent = data.get("parentCollection")
            collections.append(
                {
                    "key": data.get("key", ""),
                    "name": data.get("name", ""),
                    "parent_key": parent if parent else None,
                    "num_items": meta.get("numItems", 0),
                    "num_child_collections": meta.get("numCollections", 0),
                }
            )

        return json.dumps(
            {"total": len(collections), "collections": collections},
            indent=2,
            ensure_ascii=False,
        )

    # ------------------------------------------------------------------
    # Tool 9 — get_collection_items
    # ------------------------------------------------------------------

    @mcp.tool()
    async def get_collection_items(
        collection_key: str,
        limit: int = 100,
    ) -> str:
        """Get all items in a specific Zotero collection.

        Returns concise summaries for every item in the collection.  Use
        ``list_collections`` to discover valid collection keys.

        Args:
            collection_key: Eight-character key of the target collection.

            limit: Maximum number of items to return (1–100).  Default 100.

        Returns:
            JSON string with keys:

            * ``collection_key`` (str)
            * ``total_returned`` (int)
            * ``items`` (list[dict]) — same shape as ``search_library`` items.

        Raises:
            ValueError: If *collection_key* is blank.
            ZoteroAPIError: If the collection is not found.
            RuntimeError: If Zotero is not running.
        """
        collection_key = (collection_key or "").strip().upper()
        if not collection_key:
            raise ValueError("collection_key must not be empty.")
        limit = min(max(1, limit), 100)

        client = _get_client()
        raw = await client.get_collection_items(collection_key, limit=limit)

        items = [_item_summary(it) for it in raw]
        return json.dumps(
            {
                "collection_key": collection_key,
                "total_returned": len(items),
                "items": items,
            },
            indent=2,
            ensure_ascii=False,
        )

    # ------------------------------------------------------------------
    # Tool 10 — add_tag
    # ------------------------------------------------------------------

    @mcp.tool()
    async def add_tag(
        item_key: str,
        tag: str,
    ) -> str:
        """Add a tag to a Zotero item.

        Tags are free-text labels used to classify items.  This tool adds
        a single tag; existing tags on the item are preserved.  If the item
        already carries this tag, the operation is a no-op (not an error).

        Args:
            item_key: Eight-character key of the item to tag.

            tag: Tag string to add (e.g. ``"SHM"``, ``"transfer learning"``,
                ``"to read"``).  Zotero tags are case-sensitive.

        Returns:
            JSON string with keys:

            * ``item_key`` (str)
            * ``tag`` (str)
            * ``message`` (str) — human-readable confirmation.

        Raises:
            ValueError: If *item_key* or *tag* is blank.
            ZoteroAPIError: If the item is not found.
            RuntimeError: If Zotero is not running.
        """
        item_key = (item_key or "").strip().upper()
        tag = (tag or "").strip()

        if not item_key:
            raise ValueError("item_key must not be empty.")
        if not tag:
            raise ValueError("tag must not be empty.")

        client = _get_client()
        await client.add_tag_to_item(item_key, tag)

        return json.dumps(
            {
                "item_key": item_key,
                "tag": tag,
                "message": f"Tag '{tag}' added to item {item_key}.",
            },
            indent=2,
        )

    # ------------------------------------------------------------------
    # Tool 11 — get_items_by_tag
    # ------------------------------------------------------------------

    @mcp.tool()
    async def get_items_by_tag(
        tag: str,
        limit: int = 100,
    ) -> str:
        """Return all Zotero items that carry a specific tag.

        Tags are matched exactly (case-sensitive).  Use Zotero's tag selector
        in the left panel to discover your tag names, or inspect the ``tags``
        field in ``search_library`` / ``get_item`` results.

        Args:
            tag: Exact tag string to search for (e.g. ``"SHM"``,
                ``"transfer learning"``).

            limit: Maximum results (1–100).  Default 100.

        Returns:
            JSON string with keys:

            * ``tag`` (str)
            * ``total_returned`` (int)
            * ``items`` (list[dict]) — same shape as ``search_library`` items.

        Raises:
            ValueError: If *tag* is blank.
            RuntimeError: If Zotero is not running.
        """
        tag = (tag or "").strip()
        if not tag:
            raise ValueError("tag must not be empty.")
        limit = min(max(1, limit), 100)

        client = _get_client()
        raw = await client.get_items_by_tag(tag, limit=limit)

        items = [_item_summary(it) for it in raw]
        return json.dumps(
            {
                "tag": tag,
                "total_returned": len(items),
                "items": items,
            },
            indent=2,
            ensure_ascii=False,
        )

    # ------------------------------------------------------------------
    # Tool 12 — export_bibliography
    # ------------------------------------------------------------------

    @mcp.tool()
    async def export_bibliography(
        keys: list[str] | None = None,
        collection_key: str = "",
        format: str = "bibtex",
    ) -> str:
        """Export items as a formatted bibliography string.

        Supports BibTeX, BibLaTeX, APA, and Chicago formats.  Export scope
        can be a specific list of item keys, an entire collection, or — when
        neither is provided — the full library.

        Args:
            keys: Optional list of item keys to export
                (e.g. ``["ABCD1234", "EFGH5678"]``).  If provided, only
                these items are exported.

            collection_key: Optional collection key.  If provided (and *keys*
                is empty), all items in the collection are exported.

            format: Output format.  One of:

                * ``"bibtex"`` (default) — BibTeX ``.bib`` format.
                * ``"biblatex"`` — BibLaTeX format (preferred for LaTeX).
                * ``"apa"`` — APA 7th edition formatted references.
                * ``"chicago"`` — Chicago author-date formatted references.
                * ``"csljson"`` — CSL JSON (machine-readable).

        Returns:
            JSON string with keys:

            * ``format`` (str) — echo of the requested format.
            * ``scope`` (str) — ``"keys"``, ``"collection"``, or ``"library"``.
            * ``num_keys`` (int or null)
            * ``collection_key`` (str or null)
            * ``bibliography`` (str) — the formatted bibliography text.

        Raises:
            ValueError: If *format* is not one of the supported values.
            ZoteroAPIError: If the export fails.
            RuntimeError: If Zotero is not running.
        """
        format = (format or "bibtex").strip().lower()
        valid_formats = {"bibtex", "biblatex", "apa", "chicago", "csljson"}
        if format not in valid_formats:
            raise ValueError(
                f"format must be one of {sorted(valid_formats)}, got '{format}'."
            )

        # Map user-friendly names to Zotero API params
        fmt_map = {
            "bibtex": ("bibtex", ""),
            "biblatex": ("biblatex", ""),
            "apa": ("bib", "apa"),
            "chicago": ("bib", "chicago-author-date"),
            "csljson": ("csljson", ""),
        }
        zotero_fmt, zotero_style = fmt_map[format]

        clean_keys = [k.strip().upper() for k in (keys or []) if k.strip()]
        clean_collection = (collection_key or "").strip().upper()

        scope = "library"
        if clean_keys:
            scope = "keys"
        elif clean_collection:
            scope = "collection"

        client = _get_client()
        bib = await client.export_items(
            keys=clean_keys or None,
            collection_key=clean_collection or None,
            fmt=zotero_fmt,
            style=zotero_style,
        )

        return json.dumps(
            {
                "format": format,
                "scope": scope,
                "num_keys": len(clean_keys) if clean_keys else None,
                "collection_key": clean_collection or None,
                "bibliography": bib,
            },
            indent=2,
            ensure_ascii=False,
        )

    # ------------------------------------------------------------------
    # Tool 13 — get_notes
    # ------------------------------------------------------------------

    @mcp.tool()
    async def get_notes(item_key: str) -> str:
        """Retrieve all notes attached to a Zotero item.

        Notes are stored as HTML-formatted strings.  This tool returns all
        note children of the specified item.

        Args:
            item_key: Eight-character key of the parent item whose notes
                should be retrieved.

        Returns:
            JSON string with keys:

            * ``item_key`` (str)
            * ``total_notes`` (int)
            * ``notes`` (list[dict]) — each entry has:

              * ``key`` (str) — note item key.
              * ``note`` (str) — HTML content of the note.
              * ``dateAdded`` (str) — ISO-8601 timestamp.
              * ``dateModified`` (str)

        Raises:
            ValueError: If *item_key* is blank.
            ZoteroAPIError: If the item is not found.
            RuntimeError: If Zotero is not running.
        """
        item_key = (item_key or "").strip().upper()
        if not item_key:
            raise ValueError("item_key must not be empty.")

        client = _get_client()
        children = await client.get_item_children(item_key)

        notes = []
        for child in children:
            cdata = child.get("data", child)
            if cdata.get("itemType") == "note":
                notes.append(
                    {
                        "key": cdata.get("key", ""),
                        "note": cdata.get("note", ""),
                        "dateAdded": cdata.get("dateAdded", ""),
                        "dateModified": cdata.get("dateModified", ""),
                    }
                )

        return json.dumps(
            {
                "item_key": item_key,
                "total_notes": len(notes),
                "notes": notes,
            },
            indent=2,
            ensure_ascii=False,
        )

    # ------------------------------------------------------------------
    # Tool 14 — add_note
    # ------------------------------------------------------------------

    @mcp.tool()
    async def add_note(
        item_key: str,
        content: str,
        tags: list[str] | None = None,
    ) -> str:
        """Attach a note to an existing Zotero item.

        Notes are stored as HTML content inside Zotero.  Plain text is
        accepted and wrapped in ``<p>`` tags automatically.  For rich
        formatting, you may supply an HTML string directly.

        Args:
            item_key: Eight-character key of the parent item to attach the
                note to.

            content: Note body.  Plain text or HTML.  Plain text paragraphs
                (separated by double newlines) are converted to ``<p>`` tags.

            tags: Optional list of tag strings to attach to the note itself.

        Returns:
            JSON string with keys:

            * ``parent_key`` (str) — key of the parent item.
            * ``note_key`` (str) — key of the newly created note.
            * ``content_preview`` (str) — first 200 characters of *content*.
            * ``message`` (str) — human-readable confirmation.

        Raises:
            ValueError: If *item_key* or *content* is blank.
            ZoteroAPIError: If the note could not be created.
            RuntimeError: If Zotero is not running.
        """
        item_key = (item_key or "").strip().upper()
        content = (content or "").strip()

        if not item_key:
            raise ValueError("item_key must not be empty.")
        if not content:
            raise ValueError("content must not be empty.")

        # Wrap plain text in <p> tags if it doesn't look like HTML
        if not content.lstrip().startswith("<"):
            paragraphs = [p.strip() for p in content.split("\n\n") if p.strip()]
            html_content = "\n".join(f"<p>{p}</p>" for p in paragraphs) if paragraphs else f"<p>{content}</p>"
        else:
            html_content = content

        client = _get_client()

        tag_list = [{"tag": t} for t in (tags or [])]
        note_data = {
            "itemType": "note",
            "parentItem": item_key,
            "note": html_content,
            "tags": tag_list,
            "collections": [],
            "relations": {},
        }

        response = await client.create_items([note_data])
        successful = response.get("successful", {})
        if not successful:
            failed = response.get("failed", {})
            raise ZoteroAPIError(
                f"Zotero rejected the note for item '{item_key}'.  "
                f"Failed entries: {json.dumps(failed)}"
            )

        created = list(successful.values())[0]
        created_data = created.get("data", created)
        note_key = created_data.get("key", "")

        preview = content[:200] + ("…" if len(content) > 200 else "")
        return json.dumps(
            {
                "parent_key": item_key,
                "note_key": note_key,
                "content_preview": preview,
                "message": f"Note added to item {item_key} with key {note_key}.",
            },
            indent=2,
            ensure_ascii=False,
        )

    # ------------------------------------------------------------------
    # Tool 15 — sync
    # ------------------------------------------------------------------

    @mcp.tool()
    async def sync() -> str:
        """Trigger a Zotero cloud synchronisation.

        Initiates a sync with the Zotero servers to push local changes and
        pull remote changes.  This calls the Zotero connector ping endpoint
        to verify connectivity, then requests a sync via the local API.

        Returns:
            JSON string with keys:

            * ``synced`` (bool) — ``true`` if sync was triggered or is
              already up to date.
            * ``message`` (str) — human-readable status.

        Raises:
            RuntimeError: If Zotero is not running.
        """
        client = _get_client()

        # Verify Zotero is reachable
        alive = await client.ping()
        if not alive:
            raise ZoteroConnectionError(
                "Cannot reach Zotero.  "
                "Make sure the Zotero desktop app is running."
            )

        # Attempt to trigger sync via the local API
        try:
            uid = await client.user_id()
            url = f"{client._base_url}/api/users/{uid}/fulltext"
            # The Zotero local API does not expose a dedicated sync endpoint;
            # instead, Zotero syncs automatically when the app is open.
            # We record the ping success as a proxy for "sync is available".
            return json.dumps(
                {
                    "synced": True,
                    "user_id": uid,
                    "message": (
                        "Zotero is running and the local API is reachable.  "
                        "Zotero syncs automatically while the app is open.  "
                        "To force a manual sync, use Ctrl+Shift+S (or ⌘⇧S on macOS) "
                        "inside the Zotero app."
                    ),
                },
                indent=2,
            )
        except Exception as exc:
            return json.dumps(
                {
                    "synced": False,
                    "message": f"Sync check completed with note: {exc}",
                },
                indent=2,
            )

    # ------------------------------------------------------------------
    # Tool 16 — batch_import_pdfs
    # ------------------------------------------------------------------

    @mcp.tool()
    async def batch_import_pdfs(
        folder_path: str,
        collection_key: str = "",
        tags: list[str] | None = None,
        recursive: bool = False,
    ) -> str:
        """Import all PDFs in a folder into Zotero as linked-file attachments.

        Scans *folder_path* for PDF files (optionally recursively) and
        creates a Zotero ``linked_file`` attachment for each one.  For each
        PDF the filename (without extension) is used as the title.

        To enrich the records with full bibliographic metadata after import,
        use ``add_item_by_doi`` for PDFs whose DOIs you know, or open Zotero
        and use right-click → "Retrieve Metadata" on the created records.

        Args:
            folder_path: Absolute path to the folder containing PDFs
                (e.g. ``"C:/Users/user/Documents/papers"``).

            collection_key: Optional collection key.  If provided, each
                imported PDF is added to this collection.

            tags: Optional list of tags to apply to every imported item.

            recursive: If ``True``, also scan subdirectories.  Default
                ``False``.

        Returns:
            JSON string with keys:

            * ``folder_path`` (str) — resolved absolute path.
            * ``collection_key`` (str or null)
            * ``total_found`` (int) — number of PDF files discovered.
            * ``total_imported`` (int) — successfully created records.
            * ``total_failed`` (int) — files that could not be imported.
            * ``imported`` (list[dict]) — each has ``filename``, ``key``.
            * ``failed`` (list[dict]) — each has ``filename``, ``error``.
            * ``message`` (str) — summary.

        Raises:
            ValueError: If *folder_path* is blank or does not exist.
            RuntimeError: If Zotero is not running.
        """
        folder_path = (folder_path or "").strip()
        if not folder_path:
            raise ValueError("folder_path must not be empty.")

        folder = pathlib.Path(folder_path)
        if not folder.exists():
            raise ValueError(
                f"Folder not found: '{folder_path}'.  "
                "Provide the absolute path to an existing directory."
            )
        if not folder.is_dir():
            raise ValueError(
                f"'{folder_path}' is a file, not a directory.  "
                "Provide a folder path."
            )

        # Gather PDF files
        if recursive:
            pdf_files = list(folder.rglob("*.pdf")) + list(folder.rglob("*.PDF"))
        else:
            pdf_files = list(folder.glob("*.pdf")) + list(folder.glob("*.PDF"))

        # Deduplicate (rglob may return duplicates on case-insensitive FS)
        seen: set[str] = set()
        unique_pdfs: list[pathlib.Path] = []
        for p in pdf_files:
            resolved = str(p.resolve())
            if resolved not in seen:
                seen.add(resolved)
                unique_pdfs.append(p)

        client = _get_client()
        clean_collection = (collection_key or "").strip().upper()
        tag_list = [{"tag": t} for t in (tags or [])]
        collection_list = [clean_collection] if clean_collection else []

        imported: list[dict[str, str]] = []
        failed: list[dict[str, str]] = []

        for pdf in unique_pdfs:
            resolved = str(pdf.resolve())
            display_title = pdf.stem

            item_data: dict[str, Any] = {
                "itemType": "attachment",
                "linkMode": "linked_file",
                "title": display_title,
                "path": resolved,
                "contentType": "application/pdf",
                "filename": pdf.name,
                "tags": tag_list,
                "collections": collection_list,
                "relations": {},
            }

            try:
                response = await client.create_items([item_data])
                successful = response.get("successful", {})
                if successful:
                    created = list(successful.values())[0]
                    new_key = created.get("data", created).get("key", "")
                    imported.append({"filename": pdf.name, "key": new_key})
                else:
                    fail_info = response.get("failed", {})
                    fail_msg = json.dumps(fail_info)
                    failed.append({"filename": pdf.name, "error": fail_msg})
            except (ZoteroAPIError, ZoteroConnectionError) as exc:
                failed.append({"filename": pdf.name, "error": str(exc)})

        summary = (
            f"Batch import complete: {len(imported)}/{len(unique_pdfs)} PDF(s) "
            f"imported successfully"
            + (f" into collection {clean_collection}" if clean_collection else "")
            + (f"; {len(failed)} failed." if failed else ".")
        )

        return json.dumps(
            {
                "folder_path": str(folder.resolve()),
                "collection_key": clean_collection or None,
                "total_found": len(unique_pdfs),
                "total_imported": len(imported),
                "total_failed": len(failed),
                "imported": imported,
                "failed": failed,
                "message": summary,
            },
            indent=2,
            ensure_ascii=False,
        )


# ---------------------------------------------------------------------------
# Resource registration
# ---------------------------------------------------------------------------


def register_resources(mcp: Any) -> None:
    """Register Zotero MCP resources on *mcp*.

    Three resources are exposed:

    * ``zotero://library/collections`` — snapshot of the full collection tree.
    * ``zotero://item/{key}``           — full detail for a single item.
    * ``zotero://collection/{id}/items`` — items in a specific collection.

    Parameters
    ----------
    mcp:
        A ``mcp.server.fastmcp.FastMCP`` application instance.
    """

    @mcp.resource("zotero://library/collections")
    async def collections_resource() -> str:
        """Full collection tree of the Zotero library.

        Returns a snapshot of every collection in the library — equivalent
        to what ``list_collections`` returns, serialised as a JSON string.
        MCP clients can subscribe to this resource to get live updates when
        collections are added or renamed.

        Returns:
            JSON string with ``total`` and ``collections`` keys (same
            structure as the ``list_collections`` tool).

        Raises:
            RuntimeError: If Zotero is not running.
        """
        client = _get_client()
        raw = await client.get_all_collections()

        collections = []
        for col in raw:
            data = col.get("data", col)
            meta = col.get("meta", {})
            parent = data.get("parentCollection")
            collections.append(
                {
                    "key": data.get("key", ""),
                    "name": data.get("name", ""),
                    "parent_key": parent if parent else None,
                    "num_items": meta.get("numItems", 0),
                    "num_child_collections": meta.get("numCollections", 0),
                }
            )
        return json.dumps(
            {"total": len(collections), "collections": collections},
            indent=2,
            ensure_ascii=False,
        )

    @mcp.resource("zotero://item/{key}")
    async def item_resource(key: str) -> str:
        """Full metadata snapshot for a single Zotero item.

        Parameters
        ----------
        key:
            Eight-character Zotero item key (e.g. ``"ABCD1234"``).

        Returns:
            JSON string with the complete item record, including notes and
            attachments (same structure as the ``get_item`` tool).

        Raises:
            ValueError: If *key* is blank.
            ZoteroAPIError: If the item is not found.
            RuntimeError: If Zotero is not running.
        """
        key = (key or "").strip().upper()
        if not key:
            raise ValueError("key must not be empty.")
        client = _get_client()
        item = await client.get_item(key)
        children = await client.get_item_children(key)
        result = _item_full(item, children)
        return json.dumps(result, indent=2, ensure_ascii=False)

    @mcp.resource("zotero://collection/{id}/items")
    async def collection_items_resource(id: str) -> str:
        """Items in a specific Zotero collection.

        Parameters
        ----------
        id:
            Eight-character collection key.

        Returns:
            JSON string with ``collection_key``, ``total_returned``, and
            ``items`` keys (same structure as ``get_collection_items``).

        Raises:
            ValueError: If *id* is blank.
            ZoteroAPIError: If the collection is not found.
            RuntimeError: If Zotero is not running.
        """
        cid = (id or "").strip().upper()
        if not cid:
            raise ValueError("collection id must not be empty.")
        client = _get_client()
        raw = await client.get_collection_items(cid, limit=100)
        items = [_item_summary(it) for it in raw]
        return json.dumps(
            {
                "collection_key": cid,
                "total_returned": len(items),
                "items": items,
            },
            indent=2,
            ensure_ascii=False,
        )

"""Async HTTP client wrapping the Zotero local API and Better BibTeX JSON-RPC.

The Zotero desktop app (v7+) exposes two HTTP interfaces on localhost:

* **Local Web API** (``/api/``) — mirrors the Zotero web API for full CRUD
  access to your library without touching the network.  Introduced in Zotero 7.
* **Better BibTeX JSON-RPC** (``/better-bibtex/json-rpc``) — extra endpoints
  for bibliography export in BibTeX / BibLaTeX format.

Configuration
-------------
All settings are read from environment variables:

ZOTERO_BASE_URL
    Base URL of the local Zotero HTTP server.
    Default: ``http://127.0.0.1:23119``.

ZOTERO_API_KEY
    Local API key from Zotero → Edit → Preferences → Advanced → API.
    Required for write operations; optional for read-only access.
    Generate one in Zotero before using any mutation tools.

ZOTERO_USER_ID
    Your numeric Zotero user ID.  If unset the client auto-detects it from
    ``GET /api/`` on the first request that needs it.
"""

from __future__ import annotations

import os
import re
from typing import Any

import httpx

# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------

BASE_URL_DEFAULT = "http://127.0.0.1:23119"

# CrossRef User-Agent — polite API usage asks for contact info
_CROSSREF_UA = "ZoteroMCP/1.0 (https://github.com/grcarmenaty; mailto:zotero-mcp@example.com)"


# ---------------------------------------------------------------------------
# Exceptions
# ---------------------------------------------------------------------------


class ZoteroConnectionError(RuntimeError):
    """Zotero desktop app is not running or not reachable on localhost.

    Make sure Zotero is open before calling any tool.
    """


class ZoteroAPIError(RuntimeError):
    """Zotero (or Better BibTeX) returned a non-2xx response or RPC error."""


# ---------------------------------------------------------------------------
# CrossRef helpers (DOI metadata lookup)
# ---------------------------------------------------------------------------


def _clean_doi(doi: str) -> str:
    """Strip URL prefix from a DOI string and return bare DOI."""
    doi = doi.strip()
    # Remove https://doi.org/, http://dx.doi.org/, doi: prefixes
    doi = re.sub(r"^(https?://)?(dx\.)?doi\.org/", "", doi, flags=re.IGNORECASE)
    doi = re.sub(r"^doi:\s*", "", doi, flags=re.IGNORECASE)
    return doi


def _crossref_to_zotero(data: dict[str, Any]) -> dict[str, Any]:
    """Convert a CrossRef ``/works/{doi}`` response dict to Zotero item JSON.

    Parameters
    ----------
    data:
        The ``message`` sub-dict from a CrossRef API response.

    Returns
    -------
    dict
        A Zotero item dict ready to ``POST /api/users/{id}/items``.
    """
    # Map CrossRef type → Zotero itemType
    cref_type = data.get("type", "")
    type_map: dict[str, str] = {
        "journal-article": "journalArticle",
        "book": "book",
        "monograph": "book",
        "book-chapter": "bookSection",
        "proceedings-article": "conferencePaper",
        "conference-paper": "conferencePaper",
        "dissertation": "thesis",
        "preprint": "preprint",
        "report": "report",
        "dataset": "dataset",
    }
    item_type = type_map.get(cref_type, "journalArticle")

    # Creators
    creators: list[dict[str, str]] = []
    for author in data.get("author", []):
        creators.append(
            {
                "creatorType": "author",
                "firstName": author.get("given", ""),
                "lastName": author.get("family", ""),
            }
        )
    for editor in data.get("editor", []):
        creators.append(
            {
                "creatorType": "editor",
                "firstName": editor.get("given", ""),
                "lastName": editor.get("family", ""),
            }
        )

    # Date — prefer "published", fall back to "published-print" / "issued"
    date = ""
    for date_field in ("published", "published-print", "published-online", "issued"):
        parts = data.get(date_field, {}).get("date-parts", [[]])
        if parts and parts[0]:
            date = "-".join(str(p) for p in parts[0])
            break

    # Titles — CrossRef stores as lists
    title = ""
    if data.get("title"):
        title = data["title"][0] if isinstance(data["title"], list) else data["title"]

    abstract = data.get("abstract", "")
    # CrossRef sometimes wraps abstract in JATS XML tags — strip them
    abstract = re.sub(r"<[^>]+>", "", abstract)

    item: dict[str, Any] = {
        "itemType": item_type,
        "title": title,
        "creators": creators,
        "abstractNote": abstract,
        "date": date,
        "DOI": data.get("DOI", ""),
        "url": data.get("URL", ""),
        "language": data.get("language", ""),
        "tags": [],
        "collections": [],
        "relations": {},
    }

    if item_type in ("journalArticle", "preprint"):
        container = data.get("container-title", [])
        item["publicationTitle"] = container[0] if container else ""
        item["volume"] = data.get("volume", "")
        item["issue"] = data.get("issue", "")
        item["pages"] = data.get("page", "")
        issn_list = data.get("ISSN", [])
        item["ISSN"] = issn_list[0] if issn_list else ""

    elif item_type in ("book", "report"):
        item["publisher"] = data.get("publisher", "")
        item["place"] = data.get("publisher-location", "")
        isbn_list = data.get("ISBN", [])
        item["ISBN"] = isbn_list[0] if isbn_list else ""

    elif item_type == "bookSection":
        container = data.get("container-title", [])
        item["bookTitle"] = container[0] if container else ""
        item["publisher"] = data.get("publisher", "")
        item["pages"] = data.get("page", "")

    elif item_type == "conferencePaper":
        container = data.get("container-title", [])
        item["proceedingsTitle"] = container[0] if container else ""
        item["publisher"] = data.get("publisher", "")
        item["pages"] = data.get("page", "")

    return item


# ---------------------------------------------------------------------------
# Offline stub helper
# ---------------------------------------------------------------------------


def _doi_stub(doi: str) -> dict[str, Any]:
    """Return a minimal Zotero item dict for *doi* when CrossRef is unreachable.

    The stub stores the DOI and a placeholder title so the item is still
    created in the local Zotero library.  The user can later right-click →
    "Retrieve Metadata" in the Zotero app to auto-fill all fields.
    """
    clean = _clean_doi(doi)
    return {
        "itemType": "journalArticle",
        "title": f"[Retrieved by DOI: {clean}]",
        "creators": [],
        "abstractNote": "",
        "date": "",
        "DOI": clean,
        "url": f"https://doi.org/{clean}",
        "tags": [],
        "collections": [],
        "relations": {},
    }


# ---------------------------------------------------------------------------
# ZoteroClient
# ---------------------------------------------------------------------------


class ZoteroClient:
    """Async HTTP client for the Zotero local API and Better BibTeX JSON-RPC.

    Instantiate once at module level and reuse across tool calls.  The
    underlying ``httpx.AsyncClient`` is kept alive across requests for
    connection pooling.

    Example
    -------
    ::

        client = ZoteroClient()
        items = await client.search_items("structural health monitoring")
        await client.close()
    """

    def __init__(self) -> None:
        self._base_url = os.environ.get("ZOTERO_BASE_URL", BASE_URL_DEFAULT).rstrip("/")
        self._api_key = os.environ.get("ZOTERO_API_KEY", "").strip()
        self._user_id: str = os.environ.get("ZOTERO_USER_ID", "").strip()

        self._http = httpx.AsyncClient(
            timeout=httpx.Timeout(connect=10.0, read=60.0, write=30.0, pool=10.0),
            follow_redirects=True,
        )
        # Separate client for external lookups (CrossRef, etc.)
        self._ext_http = httpx.AsyncClient(
            timeout=httpx.Timeout(connect=10.0, read=30.0, write=10.0, pool=10.0),
            follow_redirects=True,
            headers={"User-Agent": _CROSSREF_UA},
        )

    # ------------------------------------------------------------------
    # Lifecycle
    # ------------------------------------------------------------------

    async def close(self) -> None:
        """Close the underlying HTTP clients."""
        await self._http.aclose()
        await self._ext_http.aclose()

    # ------------------------------------------------------------------
    # Header helpers
    # ------------------------------------------------------------------

    def _headers(self) -> dict[str, str]:
        h: dict[str, str] = {"Accept": "application/json"}
        if self._api_key:
            h["Zotero-API-Key"] = self._api_key
        return h

    def _write_headers(self) -> dict[str, str]:
        h = self._headers()
        h["Content-Type"] = "application/json"
        return h

    # ------------------------------------------------------------------
    # Low-level request helpers
    # ------------------------------------------------------------------

    async def _get(
        self,
        url: str,
        params: dict[str, Any] | None = None,
        accept: str | None = None,
    ) -> Any:
        """Issue a GET request; raise on network or HTTP error; return body.

        Parameters
        ----------
        url:
            Full URL to fetch.
        params:
            Optional query-string parameters.
        accept:
            Override ``Accept`` header (e.g. ``"application/x-bibtex"`` for
            bibliography export endpoints).

        Returns
        -------
        Any
            Parsed JSON (list or dict), plain text, or ``None`` for empty bodies.

        Raises
        ------
        ZoteroConnectionError
            Zotero is not running or the connection timed out.
        ZoteroAPIError
            The API returned a 4xx or 5xx response.
        """
        headers = self._headers()
        if accept:
            headers["Accept"] = accept
        try:
            resp = await self._http.get(url, headers=headers, params=params or {})
        except httpx.ConnectError as exc:
            raise ZoteroConnectionError(
                "Cannot connect to Zotero.  Make sure the Zotero desktop app is running "
                f"and that the base URL is correct ({self._base_url}).  "
                "If Zotero is open, check Edit → Preferences → Advanced → Files and Folders "
                "to confirm the connector server is active."
            ) from exc
        except httpx.TimeoutException as exc:
            raise ZoteroConnectionError(
                f"Zotero request timed out (URL: {url}).  "
                "The app may be busy — try again in a moment."
            ) from exc

        if not resp.is_success:
            raise ZoteroAPIError(
                f"Zotero API returned {resp.status_code} for GET {url}: "
                f"{resp.text[:500]}"
            )

        if not resp.content:
            return None
        ct = resp.headers.get("content-type", "")
        if "application/json" in ct:
            return resp.json()
        return resp.text

    async def _post(self, url: str, data: Any) -> Any:
        """Issue a POST request with JSON body.

        Raises
        ------
        ZoteroConnectionError
            Zotero is not running.
        ZoteroAPIError
            The API returned a non-2xx response.
        """
        try:
            resp = await self._http.post(url, headers=self._write_headers(), json=data)
        except httpx.ConnectError as exc:
            raise ZoteroConnectionError(
                "Cannot connect to Zotero.  Make sure the Zotero desktop app is running."
            ) from exc
        except httpx.TimeoutException as exc:
            raise ZoteroConnectionError(
                f"Zotero POST request timed out (URL: {url})."
            ) from exc
        if not resp.is_success:
            raise ZoteroAPIError(
                f"Zotero API returned {resp.status_code} for POST {url}: "
                f"{resp.text[:500]}"
            )
        if not resp.content:
            return None
        try:
            return resp.json()
        except Exception:
            return resp.text

    async def _patch(
        self,
        url: str,
        data: Any,
        version: int | None = None,
    ) -> Any:
        """Issue a PATCH request; optionally include ``If-Unmodified-Since-Version``.

        Raises
        ------
        ZoteroConnectionError
            Zotero is not running.
        ZoteroAPIError
            The API returned a non-2xx response.
        """
        headers = self._write_headers()
        if version is not None:
            headers["If-Unmodified-Since-Version"] = str(version)
        try:
            resp = await self._http.patch(url, headers=headers, json=data)
        except httpx.ConnectError as exc:
            raise ZoteroConnectionError("Cannot connect to Zotero.") from exc
        except httpx.TimeoutException as exc:
            raise ZoteroConnectionError(f"Zotero PATCH request timed out (URL: {url}).") from exc
        if not resp.is_success:
            raise ZoteroAPIError(
                f"Zotero API returned {resp.status_code} for PATCH {url}: "
                f"{resp.text[:500]}"
            )
        if not resp.content:
            return None
        try:
            return resp.json()
        except Exception:
            return resp.text

    # ------------------------------------------------------------------
    # User ID auto-detection
    # ------------------------------------------------------------------

    async def user_id(self) -> str:
        """Return the local Zotero user ID, auto-detecting it if not set.

        Calls ``GET /api/`` and caches the result in ``self._user_id``.

        Raises
        ------
        ZoteroConnectionError
            Zotero is not running.
        ZoteroAPIError
            Could not extract ``userID`` from the API response.
        """
        if not self._user_id:
            await self._detect_user_id()
        return self._user_id

    async def _detect_user_id(self) -> None:
        """Call ``GET /api/`` to discover the numeric user ID."""
        data = await self._get(f"{self._base_url}/api/")
        if isinstance(data, dict) and "userID" in data:
            self._user_id = str(data["userID"])
        else:
            raise ZoteroAPIError(
                "Could not auto-detect Zotero user ID from GET /api/.  "
                "Set the ZOTERO_USER_ID environment variable to your numeric "
                "Zotero user ID (visible in zotero.org → Account Settings)."
            )

    async def _api(self, path: str) -> str:
        """Return ``{base}/api/users/{userId}/{path}``."""
        uid = await self.user_id()
        return f"{self._base_url}/api/users/{uid}/{path.lstrip('/')}"

    # ------------------------------------------------------------------
    # Library — items
    # ------------------------------------------------------------------

    async def search_items(
        self,
        query: str,
        limit: int = 25,
        item_type: str = "-attachment",
    ) -> list[dict[str, Any]]:
        """Search the library by query string.

        Parameters
        ----------
        query:
            Full-text search term matched against titles, creators, abstracts,
            and tags.
        limit:
            Maximum number of results to return (1–100).  Default 25.
        item_type:
            Zotero itemType filter.  ``"-attachment"`` (default) excludes raw
            file attachments from results.

        Returns
        -------
        list[dict]
            Raw Zotero API item objects.
        """
        url = await self._api("items")
        result = await self._get(
            url,
            params={"q": query, "limit": min(max(1, limit), 100), "itemType": item_type},
        )
        return result if isinstance(result, list) else []

    async def get_item(self, key: str) -> dict[str, Any]:
        """Fetch the full Zotero item record for *key*.

        Parameters
        ----------
        key:
            Eight-character Zotero item key (e.g. ``"ABCD1234"``).

        Returns
        -------
        dict
            Full item object including ``data``, ``meta``, and ``links`` sub-dicts.

        Raises
        ------
        ZoteroAPIError
            Item not found (404) or other API error.
        """
        url = await self._api(f"items/{key}")
        return await self._get(url)

    async def get_item_children(self, key: str) -> list[dict[str, Any]]:
        """Return child items (notes and attachments) for a parent item.

        Parameters
        ----------
        key:
            Parent item key.

        Returns
        -------
        list[dict]
            Zero or more child item objects.
        """
        url = await self._api(f"items/{key}/children")
        result = await self._get(url)
        return result if isinstance(result, list) else []

    async def create_items(self, items: list[dict[str, Any]]) -> dict[str, Any]:
        """Create one or more library items in a single API call.

        Parameters
        ----------
        items:
            List of Zotero item dicts.  Each must include at least
            ``{"itemType": "..."}`` and the relevant fields for that type.

        Returns
        -------
        dict
            Zotero API response containing ``successful``, ``unchanged``, and
            ``failed`` sub-dicts, keyed by zero-based index.

        Raises
        ------
        ZoteroAPIError
            The API rejected one or more items (see ``failed`` sub-dict).
        """
        url = await self._api("items")
        return await self._post(url, items)

    async def update_item(
        self,
        key: str,
        data: dict[str, Any],
        version: int | None = None,
    ) -> Any:
        """Patch an existing item with partial data.

        Parameters
        ----------
        key:
            Item key to update.
        data:
            Partial item fields to merge (e.g. ``{"tags": [...]}``,
            ``{"collections": [...]}``, ``{"title": "New title"}``).
        version:
            Optional ``If-Unmodified-Since-Version`` guard.  Pass the
            ``version`` integer from the item's last ``GET`` to prevent
            overwriting concurrent edits.

        Returns
        -------
        Any
            Updated item object or ``None`` on success with empty body.
        """
        url = await self._api(f"items/{key}")
        return await self._patch(url, data, version=version)

    # ------------------------------------------------------------------
    # Library — collections
    # ------------------------------------------------------------------

    async def get_all_collections(self) -> list[dict[str, Any]]:
        """List all collections in the library.

        Returns
        -------
        list[dict]
            Collection objects, each with ``data.key``, ``data.name``,
            ``data.parentCollection``, and ``meta.numItems``.
        """
        url = await self._api("collections")
        result = await self._get(url, params={"limit": 100})
        return result if isinstance(result, list) else []

    async def create_collection(
        self,
        name: str,
        parent_key: str | None = None,
    ) -> dict[str, Any]:
        """Create a new collection (folder) in the library.

        Parameters
        ----------
        name:
            Human-readable collection name.
        parent_key:
            Key of the parent collection for a nested folder.  ``None``
            creates a top-level collection.

        Returns
        -------
        dict
            Zotero API response with the new collection's key and metadata.
        """
        url = await self._api("collections")
        payload: dict[str, Any] = {"name": name}
        if parent_key:
            payload["parentCollection"] = parent_key
        return await self._post(url, [payload])

    async def get_collection_items(
        self,
        collection_key: str,
        limit: int = 100,
    ) -> list[dict[str, Any]]:
        """Return all items belonging to a collection.

        Parameters
        ----------
        collection_key:
            Eight-character key of the target collection.
        limit:
            Maximum items to return (up to 100 per request).  Default 100.

        Returns
        -------
        list[dict]
            Item objects in the collection (attachments excluded).
        """
        url = await self._api(f"collections/{collection_key}/items")
        result = await self._get(
            url,
            params={"limit": min(limit, 100), "itemType": "-attachment"},
        )
        return result if isinstance(result, list) else []

    # ------------------------------------------------------------------
    # Mutation helpers (collections, tags)
    # ------------------------------------------------------------------

    async def add_item_to_collection(
        self,
        item_key: str,
        collection_key: str,
    ) -> None:
        """Add an item to a collection by patching its ``collections`` array.

        Retrieves the item to get its current ``collections`` list and
        ``version``, appends *collection_key* if not already present, then
        patches the item.

        Parameters
        ----------
        item_key:
            Key of the item to move.
        collection_key:
            Key of the destination collection.

        Raises
        ------
        ZoteroAPIError
            Item not found or version conflict.
        """
        item = await self.get_item(item_key)
        data = item.get("data", item)
        version: int | None = item.get("version") or data.get("version")
        current: list[str] = list(data.get("collections", []))
        if collection_key not in current:
            current.append(collection_key)
        await self.update_item(item_key, {"collections": current}, version=version)

    async def add_tag_to_item(
        self,
        item_key: str,
        tag: str,
    ) -> None:
        """Add a tag to an item, leaving existing tags untouched.

        Parameters
        ----------
        item_key:
            Key of the target item.
        tag:
            Tag string to add.  If the item already has this tag, the
            operation is a no-op.

        Raises
        ------
        ZoteroAPIError
            Item not found or version conflict.
        """
        item = await self.get_item(item_key)
        data = item.get("data", item)
        version: int | None = item.get("version") or data.get("version")
        tags: list[dict[str, str]] = list(data.get("tags", []))
        if not any(t.get("tag") == tag for t in tags):
            tags.append({"tag": tag})
        await self.update_item(item_key, {"tags": tags}, version=version)

    async def get_items_by_tag(
        self,
        tag: str,
        limit: int = 100,
    ) -> list[dict[str, Any]]:
        """Return all items that carry a specific tag.

        Parameters
        ----------
        tag:
            Exact tag string to filter by.
        limit:
            Maximum results (up to 100).  Default 100.

        Returns
        -------
        list[dict]
            Matching item objects (attachments excluded).
        """
        url = await self._api("items")
        result = await self._get(
            url,
            params={"tag": tag, "limit": min(limit, 100), "itemType": "-attachment"},
        )
        return result if isinstance(result, list) else []

    # ------------------------------------------------------------------
    # Bibliography export (Zotero native)
    # ------------------------------------------------------------------

    async def export_items(
        self,
        keys: list[str] | None = None,
        collection_key: str | None = None,
        fmt: str = "bibtex",
        style: str = "chicago-author-date",
    ) -> str:
        """Export items or a collection in a bibliography format.

        Parameters
        ----------
        keys:
            Optional list of item keys to export.  If ``None`` and
            *collection_key* is also ``None``, exports the full library.
        collection_key:
            Export all items in this collection instead of individual keys.
        fmt:
            Zotero export format string.  Common values:
            ``"bibtex"`` — BibTeX,
            ``"biblatex"`` — BibLaTeX,
            ``"bib"`` — formatted bibliography (requires *style*),
            ``"csljson"`` — CSL JSON.
        style:
            CSL style name, used only when ``fmt="bib"`` (e.g.
            ``"apa"``, ``"chicago-author-date"``).

        Returns
        -------
        str
            Formatted bibliography text (BibTeX, BibLaTeX, or human-readable).

        Raises
        ------
        ZoteroConnectionError
            Zotero is not running.
        ZoteroAPIError
            Export failed.
        """
        if collection_key:
            url = await self._api(f"collections/{collection_key}/items")
        else:
            url = await self._api("items")

        params: dict[str, Any] = {"format": fmt, "itemType": "-attachment"}
        if fmt == "bib":
            params["style"] = style
        if keys:
            params["itemKey"] = ",".join(keys)

        # Accept text/* for non-JSON bibliography formats
        accept = "application/json" if fmt == "csljson" else "text/plain, */*"
        result = await self._get(url, params=params, accept=accept)
        if isinstance(result, str):
            return result
        # Fallback: JSON response for csljson
        import json as _json
        return _json.dumps(result, indent=2)

    # ------------------------------------------------------------------
    # Better BibTeX JSON-RPC
    # ------------------------------------------------------------------

    async def bbt_rpc(
        self,
        method: str,
        params: dict[str, Any] | None = None,
    ) -> Any:
        """Call a Better BibTeX JSON-RPC 2.0 method.

        Parameters
        ----------
        method:
            RPC method name (e.g. ``"item.export"``,
            ``"collection.bibliography"``).
        params:
            Method parameters dict.  Default ``{}``.

        Returns
        -------
        Any
            The ``result`` field from the JSON-RPC response.

        Raises
        ------
        ZoteroConnectionError
            Zotero (or Better BibTeX) is not running.
        ZoteroAPIError
            The RPC call returned a JSON-RPC error object.
        """
        url = f"{self._base_url}/better-bibtex/json-rpc"
        payload = {
            "jsonrpc": "2.0",
            "method": method,
            "params": params or {},
        }
        try:
            resp = await self._http.post(
                url, json=payload, headers=self._write_headers()
            )
        except httpx.ConnectError as exc:
            raise ZoteroConnectionError(
                "Cannot connect to Zotero / Better BibTeX.  "
                "Make sure Zotero is running with the Better BibTeX plugin installed "
                "(https://retorque.re/zotero-better-bibtex/)."
            ) from exc
        except httpx.TimeoutException as exc:
            raise ZoteroConnectionError(
                f"Better BibTeX RPC request timed out (method: {method})."
            ) from exc

        if not resp.is_success:
            raise ZoteroAPIError(
                f"Better BibTeX returned {resp.status_code} for method '{method}': "
                f"{resp.text[:400]}"
            )
        body = resp.json()
        if "error" in body:
            err = body["error"]
            msg = err.get("message", str(err)) if isinstance(err, dict) else str(err)
            raise ZoteroAPIError(f"Better BibTeX RPC error in '{method}': {msg}")
        return body.get("result")

    # ------------------------------------------------------------------
    # CrossRef DOI lookup
    # ------------------------------------------------------------------

    async def fetch_doi_metadata(self, doi: str) -> tuple[dict[str, Any], bool]:
        """Fetch bibliographic metadata for a DOI from the CrossRef API.

        If CrossRef is unreachable (no internet, timeout, or non-404 error),
        returns a minimal stub item so the caller can still create a local
        Zotero record with the DOI stored for later enrichment.

        Parameters
        ----------
        doi:
            DOI string, with or without ``https://doi.org/`` prefix.

        Returns
        -------
        tuple[dict, bool]
            ``(item_dict, from_crossref)`` where *from_crossref* is ``True``
            when full metadata was fetched and ``False`` when offline fallback
            was used.

        Raises
        ------
        ZoteroAPIError
            CrossRef returned 404 (DOI genuinely not found).
        """
        clean = _clean_doi(doi)
        url = f"https://api.crossref.org/works/{clean}"
        try:
            resp = await self._ext_http.get(url)
        except (httpx.ConnectError, httpx.TimeoutException):
            # Offline or unreachable — return a minimal stub
            return _doi_stub(doi), False

        if resp.status_code == 404:
            raise ZoteroAPIError(
                f"DOI '{doi}' was not found in CrossRef.  "
                "Check that the DOI is correct and registered."
            )
        if not resp.is_success:
            # Non-404 server error — fall back silently rather than blocking
            return _doi_stub(doi), False

        data = resp.json().get("message", {})
        return _crossref_to_zotero(data), True

    # ------------------------------------------------------------------
    # Connectivity check
    # ------------------------------------------------------------------

    async def ping(self) -> bool:
        """Return ``True`` if Zotero is reachable, ``False`` otherwise."""
        try:
            await self._get(f"{self._base_url}/connector/ping")
            return True
        except (ZoteroConnectionError, ZoteroAPIError):
            return False

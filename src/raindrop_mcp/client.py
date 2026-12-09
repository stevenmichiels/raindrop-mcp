"""Async client for the official Raindrop.io REST API."""

from __future__ import annotations

import os
from types import TracebackType
from typing import Any
from urllib.parse import quote

import httpx
from mcp.server.mcpserver.exceptions import ToolError

API_BASE_URL = "https://api.raindrop.io/rest/v1/"
ACCESS_TOKEN_ENV = "RAINDROP_ACCESS_TOKEN"
MAX_BULK_BOOKMARKS = 100
# A removal takes a read and a write per bookmark: 50 stay within Raindrop.io's 120
# requests a minute, and match a full page of search results.
MAX_TAG_REMOVALS = 50


# The MCP SDK passes the text of a ToolError to the client; of any other exception the
# client sees only "Error executing tool <name>".
class RaindropAPIError(ToolError):
    """An error safe to return without leaking credentials or response data.

    rejected is True when Raindrop.io refused the request, with a 4xx status or result
    false, so it changed nothing; after a timeout or a 5xx a write may have gone
    through.
    """

    def __init__(self, message: str, *, rejected: bool = False) -> None:
        super().__init__(message)
        self.rejected = rejected


class InvalidArgumentError(ToolError, ValueError):
    """An invalid tool argument, with a message the client may see."""


class RaindropClient:
    """Small, credential-safe wrapper around the Raindrop.io REST API."""

    def __init__(
        self,
        access_token: str,
        *,
        transport: httpx.AsyncBaseTransport | None = None,
        timeout: float = 20.0,
    ) -> None:
        token = access_token.strip()
        if not token:
            raise ValueError("Raindrop access token must not be empty.")

        self._client = httpx.AsyncClient(
            base_url=API_BASE_URL,
            headers={
                "Authorization": f"Bearer {token}",
                "Accept": "application/json",
            },
            timeout=timeout,
            transport=transport,
        )

    @classmethod
    def from_environment(cls) -> RaindropClient:
        """Create a client from the required process environment variable."""
        token = os.environ.get(ACCESS_TOKEN_ENV)
        if not token or not token.strip():
            raise RuntimeError(
                f"{ACCESS_TOKEN_ENV} is required to use the Raindrop MCP server."
            )
        return cls(token)

    async def __aenter__(self) -> RaindropClient:
        return self

    async def __aexit__(
        self,
        exc_type: type[BaseException] | None,
        exc_value: BaseException | None,
        traceback: TracebackType | None,
    ) -> None:
        await self.aclose()

    async def aclose(self) -> None:
        await self._client.aclose()

    async def _request(
        self,
        method: str,
        path: str,
        *,
        params: dict[str, Any] | None = None,
        json: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        try:
            response = await self._client.request(
                method,
                path,
                params=params,
                json=json,
            )
        except httpx.RequestError:
            raise RaindropAPIError("Unable to reach the Raindrop.io API.") from None

        if response.is_error:
            raise RaindropAPIError(
                f"Raindrop.io API request failed with status {response.status_code}.",
                rejected=response.is_client_error,
            ) from None

        try:
            payload = response.json()
        except ValueError:
            raise RaindropAPIError(
                "Raindrop.io API returned an invalid JSON response."
            ) from None

        if not isinstance(payload, dict):
            raise RaindropAPIError(
                "Raindrop.io API returned an unexpected response."
            )
        if payload.get("result") is False:
            raise RaindropAPIError(
                "Raindrop.io API rejected the request.", rejected=True
            )

        return payload

    async def list_collections(
        self,
        *,
        include_children: bool = True,
    ) -> dict[str, Any]:
        """Return root collections and, optionally, nested collections."""
        root_payload = await self._request("GET", "collections")
        items = self._items_from(root_payload)

        if include_children:
            child_payload = await self._request("GET", "collections/childrens")
            # This endpoint also returns the root collections; keep each one once.
            root_ids = {item.get("_id") for item in items}
            items.extend(
                item
                for item in self._items_from(child_payload)
                if item.get("_id") not in root_ids
            )

        return {"result": True, "items": items, "count": len(items)}

    async def list_tags(self, collection_id: int = 0) -> dict[str, Any]:
        """Return tag names and bookmark counts, optionally by collection."""
        path = "tags" if collection_id == 0 else f"tags/{collection_id}"
        return await self._request("GET", path)

    async def search_bookmarks(
        self,
        query: str | None = None,
        *,
        collection_id: int = 0,
        page: int = 0,
        per_page: int = 20,
        sort: str | None = None,
        nested: bool = True,
    ) -> dict[str, Any]:
        """List bookmarks or search with Raindrop.io's native syntax."""
        if page < 0:
            raise InvalidArgumentError("Page must be zero or greater.")
        if not 1 <= per_page <= 50:
            raise InvalidArgumentError("per_page must be between 1 and 50.")

        normalized_query = query.strip() if query is not None else ""
        effective_sort = sort or ("score" if normalized_query else "-created")
        params: dict[str, Any] = {
            "page": page,
            "perpage": per_page,
            "sort": effective_sort,
            "nested": nested,
        }
        if normalized_query:
            params["search"] = normalized_query

        return await self._request(
            "GET",
            f"raindrops/{collection_id}",
            params=params,
        )

    async def search_collection_icons(self, query: str) -> dict[str, Any]:
        """Search Raindrop.io's icon library for collection covers."""
        text = query.strip()
        # HTTPX resolves . and .. as path segments, which would call another endpoint.
        if text in ("", ".", ".."):
            raise InvalidArgumentError(
                'Icon search text must not be empty, "." or "..".'
            )
        return await self._request("GET", f"collections/covers/{quote(text, safe='')}")

    async def get_bookmark(self, bookmark_id: int) -> dict[str, Any]:
        """Return one bookmark by its Raindrop.io ID."""
        self._validate_bookmark_id(bookmark_id)
        return await self._request("GET", f"raindrop/{bookmark_id}")

    async def create_bookmark(
        self,
        link: str,
        *,
        title: str | None = None,
        collection_id: int | None = None,
        tags: list[str] | None = None,
        excerpt: str | None = None,
        note: str | None = None,
        important: bool | None = None,
        cover: str | None = None,
        parse_metadata: bool = True,
    ) -> dict[str, Any]:
        """Create one bookmark and return the API response."""
        if not link.strip():
            raise InvalidArgumentError("Bookmark link must not be empty.")

        payload = self._bookmark_payload(
            link=link,
            title=title,
            collection_id=collection_id,
            tags=tags,
            excerpt=excerpt,
            note=note,
            important=important,
            cover=cover,
        )
        if parse_metadata:
            payload["pleaseParse"] = {}
        if collection_id is not None:
            await self._require_private_owned_chain(collection_id)

        return await self._request("POST", "raindrop", json=payload)

    async def update_bookmark(
        self,
        bookmark_id: int,
        *,
        link: str | None = None,
        title: str | None = None,
        collection_id: int | None = None,
        tags: list[str] | None = None,
        excerpt: str | None = None,
        note: str | None = None,
        important: bool | None = None,
        cover: str | None = None,
        reparse_metadata: bool = False,
    ) -> dict[str, Any]:
        """Update selected fields on one bookmark."""
        self._validate_bookmark_id(bookmark_id)
        if link is not None and not link.strip():
            raise InvalidArgumentError("Bookmark link must not be empty.")

        payload = self._bookmark_payload(
            link=link,
            title=title,
            collection_id=collection_id,
            tags=tags,
            excerpt=excerpt,
            note=note,
            important=important,
            cover=cover,
        )
        if reparse_metadata:
            payload["pleaseParse"] = {}
        if not payload:
            raise InvalidArgumentError("At least one bookmark field must be provided.")
        if collection_id is not None:
            await self._require_private_owned_chain(collection_id)

        return await self._request(
            "PUT",
            f"raindrop/{bookmark_id}",
            json=payload,
        )

    async def add_tags(
        self,
        collection_id: int,
        bookmark_ids: list[int],
        tags: list[str],
    ) -> dict[str, Any]:
        """Append tags to some bookmarks of one collection, keeping their other tags,
        with one bulk update."""
        # An empty tags list would remove every tag, and a missing ids list would
        # change every bookmark in the collection.
        if not bookmark_ids or not tags:
            raise InvalidArgumentError("bookmark_ids and tags must not be empty.")
        return await self._request(
            "PUT",
            f"raindrops/{collection_id}",
            json={"ids": bookmark_ids, "tags": tags},
        )

    async def move_bookmarks(
        self,
        collection_id: int,
        bookmark_ids: list[int],
        to_collection_id: int,
    ) -> dict[str, Any]:
        """Move some bookmarks of one collection to another with one bulk update."""
        _validate_bulk_collection_id(collection_id, "collection_id")
        _validate_bulk_collection_id(to_collection_id, "to_collection_id")
        if to_collection_id == collection_id:
            raise InvalidArgumentError("to_collection_id must differ from collection_id.")
        # A missing ids list would move every bookmark in the collection.
        if not 1 <= len(bookmark_ids) <= MAX_BULK_BOOKMARKS:
            raise InvalidArgumentError(
                f"bookmark_ids must hold between 1 and {MAX_BULK_BOOKMARKS} items."
            )
        for bookmark_id in bookmark_ids:
            self._validate_bookmark_id(bookmark_id)
        await self._require_private_owned_chain(to_collection_id)
        return await self._request(
            "PUT",
            f"raindrops/{collection_id}",
            json={"ids": bookmark_ids, "collection": {"$id": to_collection_id}},
        )

    async def create_collection(
        self,
        title: str,
        *,
        parent_id: int | None = None,
        cover: str | None = None,
    ) -> dict[str, Any]:
        """Create a private collection at the root or under a parent."""
        payload = self._collection_payload(
            title=title, cover=cover, parent_id=parent_id
        )
        # The docs state no default for public, so the request sets it.
        payload["public"] = False
        if parent_id is not None:
            await self._require_private_owned_chain(parent_id)
        return await self._request("POST", "collection", json=payload)

    async def update_collection(
        self,
        collection_id: int,
        *,
        title: str | None = None,
        cover: str | None = None,
        parent_id: int | None = None,
    ) -> dict[str, Any]:
        """Update selected fields on one collection."""
        if collection_id <= 0:
            raise InvalidArgumentError("collection_id must be a positive integer.")
        payload = self._collection_payload(
            title=title, cover=cover, parent_id=parent_id
        )
        if not payload:
            raise InvalidArgumentError(
                "At least one collection field must be provided."
            )
        if parent_id is not None:
            await self._require_private_owned_chain(parent_id)

        return await self._request(
            "PUT",
            f"collection/{collection_id}",
            json=payload,
        )

    async def _require_private_owned_chain(self, collection_id: int) -> None:
        """Refuse unless the collection and every collection above it are private and
        owned by this account: Raindrop.io includes nested collections in public pages
        and sharing."""
        # Unsorted (-1) and Trash (-99) are the account's own system collections.
        if collection_id in (-1, -99):
            return
        seen: set[int] = set()
        current: int | None = collection_id
        while current is not None:
            if current in seen:
                raise RaindropAPIError(
                    "Raindrop.io API returned a cycle of parent collections."
                )
            seen.add(current)
            item = (await self._request("GET", f"collection/{current}")).get("item")
            access = item.get("access") if isinstance(item, dict) else None
            level = access.get("level") if isinstance(access, dict) else None
            if (
                not isinstance(item, dict)
                or not isinstance(item.get("public"), bool)
                or type(level) is not int
            ):
                raise RaindropAPIError(
                    "Raindrop.io API returned an unexpected collection response."
                )
            # The API documents collaborators as present only on a shared collection,
            # and access level 4 as the owner; 1 to 3 are public or member access.
            if item["public"] or "collaborators" in item or level != 4:
                raise InvalidArgumentError(
                    f"Refused: collection {current} is public, shared or not yours, "
                    "so this change would expose bookmarks to others. Make it in "
                    "the Raindrop.io app instead."
                )
            parent = item.get("parent")
            if parent is None:
                current = None
            elif isinstance(parent, dict) and type(parent.get("$id")) is int:
                current = parent["$id"]
            else:
                raise RaindropAPIError(
                    "Raindrop.io API returned an unexpected collection response."
                )

    @staticmethod
    def _items_from(payload: dict[str, Any]) -> list[dict[str, Any]]:
        items = payload.get("items")
        if not isinstance(items, list) or not all(
            isinstance(item, dict) for item in items
        ):
            raise RaindropAPIError(
                "Raindrop.io API returned an unexpected collections response."
            )
        return list(items)

    @staticmethod
    def _collection_payload(
        *,
        title: str | None,
        cover: str | None,
        parent_id: int | None,
    ) -> dict[str, Any]:
        if parent_id is not None and parent_id <= 0:
            raise InvalidArgumentError("parent_id must be a positive integer.")
        if title is not None and not title.strip():
            raise InvalidArgumentError("Collection title must not be empty.")
        if cover is not None and not cover.strip():
            raise InvalidArgumentError("Collection cover must not be empty.")

        payload: dict[str, Any] = {}
        if title is not None:
            payload["title"] = title
        if cover is not None:
            # Raindrop.io keeps a collection's cover as a list with one URL.
            payload["cover"] = [cover]
        if parent_id is not None:
            payload["parent"] = {"$id": parent_id}
        return payload

    @staticmethod
    def _validate_bookmark_id(bookmark_id: int) -> None:
        if bookmark_id <= 0:
            raise InvalidArgumentError("bookmark_id must be a positive integer.")

    @staticmethod
    def _bookmark_payload(
        *,
        link: str | None,
        title: str | None,
        collection_id: int | None,
        tags: list[str] | None,
        excerpt: str | None,
        note: str | None,
        important: bool | None,
        cover: str | None,
    ) -> dict[str, Any]:
        payload: dict[str, Any] = {}
        fields: dict[str, Any] = {
            "link": link,
            "title": title,
            "tags": tags,
            "excerpt": excerpt,
            "note": note,
            "important": important,
            "cover": cover,
        }
        payload.update({key: value for key, value in fields.items() if value is not None})
        if collection_id is not None:
            payload["collection"] = {"$id": collection_id}
        return payload


def _validate_bulk_collection_id(collection_id: int, name: str) -> None:
    # The bulk update does not support 0 (all bookmarks); Trash (-99) is left out.
    if collection_id <= 0 and collection_id != -1:
        raise InvalidArgumentError(f"{name} must be a positive integer or -1 (Unsorted).")


def group_tag_additions(
    updates: list[tuple[int, int, list[str]]],
) -> list[tuple[int, list[str], list[int]]]:
    """Check (bookmark_id, collection_id, tags) additions and group them by collection
    and tag set, in the order first seen: each group is one bulk update."""
    if not 1 <= len(updates) <= MAX_BULK_BOOKMARKS:
        raise InvalidArgumentError(
            f"updates must hold between 1 and {MAX_BULK_BOOKMARKS} items."
        )
    groups: dict[tuple[int, tuple[str, ...]], list[int]] = {}
    for bookmark_id, collection_id, tags in updates:
        if bookmark_id <= 0:
            raise InvalidArgumentError("bookmark_id must be a positive integer.")
        _validate_bulk_collection_id(collection_id, "collection_id")
        if not tags or any(not tag.strip() for tag in tags):
            raise InvalidArgumentError("Each update needs one or more non-empty tags.")
        bookmark_ids = groups.setdefault((collection_id, tuple(sorted(set(tags)))), [])
        if bookmark_id not in bookmark_ids:
            bookmark_ids.append(bookmark_id)
    return [
        (collection_id, list(tags), bookmark_ids)
        for (collection_id, tags), bookmark_ids in groups.items()
    ]


def merge_tag_removals(
    removals: list[tuple[int, list[str]]],
) -> list[tuple[int, list[str]]]:
    """Check (bookmark_id, tags) removals and merge those of one bookmark, in the order
    first seen: each bookmark is read and updated once."""
    if not 1 <= len(removals) <= MAX_TAG_REMOVALS:
        raise InvalidArgumentError(
            f"updates must hold between 1 and {MAX_TAG_REMOVALS} items."
        )
    merged: dict[int, list[str]] = {}
    for bookmark_id, tags in removals:
        if bookmark_id <= 0:
            raise InvalidArgumentError("bookmark_id must be a positive integer.")
        if not tags or any(not tag.strip() for tag in tags):
            raise InvalidArgumentError("Each update needs one or more non-empty tags.")
        merged[bookmark_id] = list(
            dict.fromkeys([*merged.get(bookmark_id, []), *tags])
        )
    return list(merged.items())

"""MCP tool definitions and stdio entry point."""

from __future__ import annotations

import asyncio
import contextlib
from collections.abc import AsyncIterator, Callable, Iterable
from typing import Any, Literal

from mcp.server import MCPServer
from mcp_types import ToolAnnotations
from typing_extensions import TypedDict

from raindrop_mcp.client import (
    RaindropAPIError,
    RaindropClient,
    group_tag_additions,
    merge_tag_removals,
)

ClientFactory = Callable[[], RaindropClient]
BookmarkSort = Literal[
    "-created",
    "created",
    "score",
    "-sort",
    "title",
    "-title",
    "domain",
    "-domain",
]

# Raindrop.io allows 10,000 characters; a page of 50 results stays small.
SEARCH_EXCERPT_LENGTH = 300
# An icon search returns icons from several sources; the first ones suffice.
MAX_ICONS = 20

READ_TOOL_ANNOTATIONS = ToolAnnotations(
    read_only_hint=True,
    open_world_hint=True,
)
CREATE_TOOL_ANNOTATIONS = ToolAnnotations(
    read_only_hint=False,
    destructive_hint=False,
    idempotent_hint=False,
    open_world_hint=True,
)
UPDATE_TOOL_ANNOTATIONS = ToolAnnotations(
    read_only_hint=False,
    destructive_hint=True,
    idempotent_hint=False,
    open_world_hint=True,
)


class CollectionSummary(TypedDict):
    """Compact collection data exposed to MCP clients."""

    id: int
    title: str
    count: int
    parent_id: int | None


class CollectionListResult(TypedDict):
    """Collection list returned by the MCP tool."""

    items: list[CollectionSummary]
    count: int


class CollectionIcon(TypedDict):
    """An icon's PNG URL and the library it comes from."""

    source: str
    url: str


class CollectionIconSearchResult(TypedDict):
    """Icons found and the number returned."""

    items: list[CollectionIcon]
    count: int


class TagSummary(TypedDict):
    """A tag name and its bookmark count."""

    tag: str
    count: int


class TagListResult(TypedDict):
    """Tag summaries and the number of tags returned."""

    items: list[TagSummary]
    count: int


class BookmarkSummary(TypedDict):
    """Compact bookmark data suitable for search result lists."""

    id: int
    title: str
    link: str
    tags: list[str]
    collection_id: int
    important: bool


class BookmarkSearchItem(BookmarkSummary, total=False):
    """A search result, with the description when asked for."""

    excerpt: str


class BookmarkDetail(BookmarkSummary, total=False):
    """Useful single-bookmark fields, omitting heavy API metadata."""

    excerpt: str
    note: str
    created: str
    last_update: str
    cover: str
    domain: str
    type: str


class BookmarkItemResult(TypedDict):
    """Single normalized bookmark result."""

    item: BookmarkDetail


class BookmarkSearchResult(TypedDict):
    """Normalized, paginated bookmark summaries."""

    items: list[BookmarkSearchItem]
    count: int
    total: int | None
    has_more: bool
    page: int
    per_page: int


class BookmarkUpdateResult(TypedDict):
    """Compact confirmation for a successful bookmark update."""

    id: int
    updated: bool
    updated_fields: list[str]


class CollectionUpdateResult(TypedDict):
    """Compact confirmation for a successful collection update."""

    id: int
    updated: bool
    updated_fields: list[str]


class BookmarkMoveResult(TypedDict):
    """The bookmarks sent to another collection and what Raindrop.io reports."""

    collection_id: int
    to_collection_id: int
    bookmark_ids: list[int]
    modified: int | None
    confirmed: bool


class CollectionCreateResult(TypedDict):
    """Compact confirmation for a created collection."""

    id: int
    title: str
    parent_id: int | None


class TagAddition(TypedDict):
    """Tags to add to one bookmark, in the collection it is in."""

    bookmark_id: int
    collection_id: int
    tags: list[str]


class TagAdditionGroup(TypedDict):
    """Bookmarks of one collection that get the same tags in one bulk update."""

    collection_id: int
    tags: list[str]
    bookmark_ids: list[int]


class SentTagAdditionGroup(TagAdditionGroup):
    """A group sent to Raindrop.io, with the modified count it reports, if any."""

    modified: int | None


class TagAdditionResult(TypedDict):
    """Groups applied, groups whose outcome is unconfirmed, groups not applied, and
    the error that stopped the run."""

    applied: list[SentTagAdditionGroup]
    unconfirmed: list[SentTagAdditionGroup]
    not_applied: list[TagAdditionGroup]
    error: str | None


class TagRemoval(TypedDict):
    """Tags to remove from one bookmark."""

    bookmark_id: int
    tags: list[str]


class TagRemovalResult(TypedDict):
    """Bookmarks that lost the tags, had none of them or may have lost them, removals
    not applied, and the error that stopped the run."""

    removed: list[int]
    unchanged: list[int]
    unconfirmed: list[int]
    not_applied: list[TagRemoval]
    error: str | None


def _response_items(
    payload: dict[str, Any],
    *,
    resource: str,
) -> list[dict[str, Any]]:
    items = payload.get("items")
    if not isinstance(items, list) or not all(
        isinstance(item, dict) for item in items
    ):
        raise RaindropAPIError(
            f"Raindrop.io API returned an unexpected {resource} response."
        )
    return items


def _response_item(
    payload: dict[str, Any],
    *,
    resource: str,
) -> dict[str, Any]:
    item = payload.get("item")
    if not isinstance(item, dict):
        raise RaindropAPIError(
            f"Raindrop.io API returned an unexpected {resource} response."
        )
    return item


def _collection_summary(item: dict[str, Any]) -> CollectionSummary:
    collection_id = item.get("_id")
    title = item.get("title")
    count = item.get("count")
    parent = item.get("parent")

    if type(collection_id) is not int or not isinstance(title, str):
        raise RaindropAPIError(
            "Raindrop.io API returned an unexpected collections response."
        )
    if type(count) is not int:
        raise RaindropAPIError(
            "Raindrop.io API returned an unexpected collections response."
        )
    if parent is None:
        parent_id = None
    elif isinstance(parent, dict) and type(parent.get("$id")) is int:
        parent_id = parent["$id"]
    else:
        raise RaindropAPIError(
            "Raindrop.io API returned an unexpected collections response."
        )

    return {
        "id": collection_id,
        "title": title,
        "count": count,
        "parent_id": parent_id,
    }


def _tag_summary(item: dict[str, Any]) -> TagSummary:
    tag = item.get("_id")
    count = item.get("count")

    if not isinstance(tag, str) or type(count) is not int or count < 0:
        raise RaindropAPIError(
            "Raindrop.io API returned an unexpected tags response."
        )

    return {"tag": tag, "count": count}


def _bookmark_summary(item: dict[str, Any]) -> BookmarkSummary:
    bookmark_id = item.get("_id")
    title = item.get("title")
    link = item.get("link")
    tags = item.get("tags")
    collection = item.get("collection")
    important = item.get("important", False)

    if type(bookmark_id) is not int or not isinstance(title, str):
        raise RaindropAPIError(
            "Raindrop.io API returned an unexpected bookmark response."
        )
    if not isinstance(link, str):
        raise RaindropAPIError(
            "Raindrop.io API returned an unexpected bookmark response."
        )
    if not isinstance(tags, list) or not all(isinstance(tag, str) for tag in tags):
        raise RaindropAPIError(
            "Raindrop.io API returned an unexpected bookmark response."
        )
    if not isinstance(collection, dict) or type(collection.get("$id")) is not int:
        raise RaindropAPIError(
            "Raindrop.io API returned an unexpected bookmark response."
        )
    if not isinstance(important, bool):
        raise RaindropAPIError(
            "Raindrop.io API returned an unexpected bookmark response."
        )

    return {
        "id": bookmark_id,
        "title": title,
        "link": link,
        "tags": list(tags),
        "collection_id": collection["$id"],
        "important": important,
    }


def _bookmark_detail(item: dict[str, Any]) -> BookmarkDetail:
    detail: BookmarkDetail = {**_bookmark_summary(item)}
    optional_fields = {
        "excerpt": "excerpt",
        "note": "note",
        "created": "created",
        "lastUpdate": "last_update",
        "cover": "cover",
        "domain": "domain",
        "type": "type",
    }
    for api_name, output_name in optional_fields.items():
        value = item.get(api_name)
        if isinstance(value, str) and value:
            detail[output_name] = value
    return detail


def create_server(client_factory: ClientFactory | None = None) -> MCPServer:
    """Build the server, allowing an injected client factory for tests."""
    factory = client_factory or RaindropClient.from_environment
    server = MCPServer(
        "Raindrop.io",
        instructions=(
            "Search and manage Raindrop.io bookmarks through the official REST API."
        ),
    )

    # remove_tags_from_bookmarks reads a bookmark's tags and writes back the list, so
    # another tag write to that bookmark in between would be lost. The tools that
    # write tags hold a lock per bookmark ID; the server is one stdio process. Locks
    # are taken in ID order, so calls that need several cannot deadlock. The dict
    # keeps one lock per bookmark ever written, a few thousand.
    tag_locks: dict[int, asyncio.Lock] = {}

    @contextlib.asynccontextmanager
    async def locked_tags(bookmark_ids: Iterable[int]) -> AsyncIterator[None]:
        async with contextlib.AsyncExitStack() as stack:
            for bookmark_id in sorted(set(bookmark_ids)):
                await stack.enter_async_context(
                    tag_locks.setdefault(bookmark_id, asyncio.Lock())
                )
            yield

    @server.tool(annotations=READ_TOOL_ANNOTATIONS)
    async def list_collections(
        include_children: bool = True,
    ) -> CollectionListResult:
        """List Raindrop.io collections, including nested collections by default."""
        async with factory() as client:
            payload = await client.list_collections(include_children=include_children)
        items = [
            _collection_summary(item)
            for item in _response_items(payload, resource="collections")
        ]
        return {"items": items, "count": len(items)}

    @server.tool(annotations=READ_TOOL_ANNOTATIONS)
    async def search_collection_icons(query: str) -> CollectionIconSearchResult:
        """Search Raindrop.io's icon library for collection covers, such as "plant".

        Returns at most 20 icons as PNG URLs; pass one to update_collection as cover.
        """
        async with factory() as client:
            payload = await client.search_collection_icons(query)
        icons: list[CollectionIcon] = []
        for source in _response_items(payload, resource="icons"):
            title = source.get("title")
            source_icons = source.get("icons")
            if not isinstance(title, str) or not isinstance(source_icons, list):
                raise RaindropAPIError(
                    "Raindrop.io API returned an unexpected icons response."
                )
            # Some icons may come as SVG only; a cover needs the PNG.
            icons.extend(
                {"source": title, "url": icon["png"]}
                for icon in source_icons
                if isinstance(icon, dict) and isinstance(icon.get("png"), str)
            )
        icons = icons[:MAX_ICONS]
        return {"items": icons, "count": len(icons)}

    @server.tool(annotations=READ_TOOL_ANNOTATIONS)
    async def list_tags(collection_id: int = 0) -> TagListResult:
        """List tags with bookmark counts; collection_id 0 lists all tags.

        A nonzero ID scopes the request to that collection. No child
        collections are fetched separately. The top-level count is the
        number of tags, not the number of bookmarks.
        """
        async with factory() as client:
            payload = await client.list_tags(collection_id)
        items = [
            _tag_summary(item)
            for item in _response_items(payload, resource="tags")
        ]
        return {"items": items, "count": len(items)}

    @server.tool(annotations=READ_TOOL_ANNOTATIONS)
    async def search_bookmarks(
        query: str | None = None,
        collection_id: int = 0,
        page: int = 0,
        per_page: int = 20,
        sort: BookmarkSort | None = None,
        nested: bool = True,
        include_excerpt: bool = False,
    ) -> BookmarkSearchResult:
        """List bookmarks or search with native Raindrop.io syntax.

        collection_id 0 searches all bookmarks; page numbering starts at zero.
        Results default to relevance for searches and newest first for listings.
        count is the number of items on this page; total is the number of matches
        Raindrop.io reports, or null, and has_more says whether a next page has more.
        include_excerpt adds the first 300 characters of each bookmark's description;
        get_bookmark returns all of it.

        Query operators, all required unless match:OR is added: word, "exact
        phrase", -word, #tag, #"multi word tag", -#tag (without that tag),
        notag:true, type:article (or image, video, audio, document), title:word,
        excerpt:word, note:word, link:word, created:2024-01, lastUpdate:2024-07-15
        (< or > for before or after), file:true, ❤ (favorites).
        """
        async with factory() as client:
            payload = await client.search_bookmarks(
                query,
                collection_id=collection_id,
                page=page,
                per_page=per_page,
                sort=sort,
                nested=nested,
            )
        items: list[BookmarkSearchItem] = []
        for item in _response_items(payload, resource="bookmarks"):
            summary: BookmarkSearchItem = {**_bookmark_summary(item)}
            excerpt = item.get("excerpt")
            if include_excerpt and isinstance(excerpt, str) and excerpt:
                summary["excerpt"] = excerpt[:SEARCH_EXCERPT_LENGTH]
            items.append(summary)
        # The docs describe no total in this response; a "count" is read as one when
        # present, and has_more falls back to a full page without it.
        total = payload.get("count")
        if type(total) is not int or total < 0:
            total = None
        return {
            "items": items,
            "count": len(items),
            "total": total,
            "has_more": (
                (page + 1) * per_page < total
                if total is not None
                else len(items) == per_page
            ),
            "page": page,
            "per_page": per_page,
        }

    @server.tool(annotations=READ_TOOL_ANNOTATIONS)
    async def get_bookmark(bookmark_id: int) -> BookmarkItemResult:
        """Get one bookmark by its positive Raindrop.io ID."""
        async with factory() as client:
            payload = await client.get_bookmark(bookmark_id)
        return {
            "item": _bookmark_detail(
                _response_item(payload, resource="bookmark")
            )
        }

    @server.tool(annotations=CREATE_TOOL_ANNOTATIONS)
    async def create_bookmark(
        link: str,
        title: str | None = None,
        collection_id: int | None = None,
        tags: list[str] | None = None,
        excerpt: str | None = None,
        note: str | None = None,
        important: bool | None = None,
        cover: str | None = None,
        parse_metadata: bool = True,
    ) -> BookmarkItemResult:
        """Create a bookmark; link is required and metadata parsing is enabled.

        A collection_id that is public, shared or not yours, or lies under such a
        collection, is refused.
        """
        async with factory() as client:
            payload = await client.create_bookmark(
                link,
                title=title,
                collection_id=collection_id,
                tags=tags,
                excerpt=excerpt,
                note=note,
                important=important,
                cover=cover,
                parse_metadata=parse_metadata,
            )
        return {
            "item": _bookmark_detail(
                _response_item(payload, resource="bookmark")
            )
        }

    @server.tool(annotations=UPDATE_TOOL_ANNOTATIONS)
    async def update_bookmark(
        bookmark_id: int,
        link: str | None = None,
        title: str | None = None,
        collection_id: int | None = None,
        tags: list[str] | None = None,
        excerpt: str | None = None,
        note: str | None = None,
        important: bool | None = None,
        cover: str | None = None,
        reparse_metadata: bool = False,
    ) -> BookmarkUpdateResult:
        """Update only the supplied fields on one bookmark.

        A collection_id that is public, shared or not yours, or lies under such a
        collection, is refused.
        """
        async with factory() as client, locked_tags(
            [bookmark_id] if tags is not None else []
        ):
            await client.update_bookmark(
                bookmark_id,
                link=link,
                title=title,
                collection_id=collection_id,
                tags=tags,
                excerpt=excerpt,
                note=note,
                important=important,
                cover=cover,
                reparse_metadata=reparse_metadata,
            )
        updated_values = {
            "link": link,
            "title": title,
            "collection_id": collection_id,
            "tags": tags,
            "excerpt": excerpt,
            "note": note,
            "important": important,
            "cover": cover,
        }
        updated_fields = [
            name for name, value in updated_values.items() if value is not None
        ]
        if reparse_metadata:
            updated_fields.append("reparse_metadata")
        return {
            "id": bookmark_id,
            "updated": True,
            "updated_fields": updated_fields,
        }

    # Adding tags removes nothing, as with a create.
    @server.tool(annotations=CREATE_TOOL_ANNOTATIONS)
    async def add_tags_to_bookmarks(updates: list[TagAddition]) -> TagAdditionResult:
        """Add tags to up to 100 bookmarks; their other tags stay.

        Each update names a bookmark, the collection it is in (collection_id from
        search_bookmarks) and the tags to add, so bookmarks can get different tags.
        The server sends one Raindrop.io bulk update per collection and tag set, in
        turn, and stops at the first failure. applied: Raindrop.io reports as many
        modified bookmarks as were sent; it counts a bookmark that already had the
        tags too. unconfirmed: it reports fewer or no count, as for a bookmark that
        is not in that collection, which keeps its tags, or the request failed after
        it may have gone through, as with a timeout; check those bookmarks with
        get_bookmark, which shows their current tags and collection, before sending
        them again. not_applied: refused or never sent; send them again. If the
        first update is refused, nothing changed and the tool returns the error.
        """
        groups: list[TagAdditionGroup] = [
            {"collection_id": collection_id, "tags": tags, "bookmark_ids": ids}
            for collection_id, tags, ids in group_tag_additions(
                [
                    (update["bookmark_id"], update["collection_id"], update["tags"])
                    for update in updates
                ]
            )
        ]
        applied: list[SentTagAdditionGroup] = []
        unconfirmed: list[SentTagAdditionGroup] = []
        async with factory() as client:
            for index, group in enumerate(groups):
                try:
                    async with locked_tags(group["bookmark_ids"]):
                        payload = await client.add_tags(
                            group["collection_id"],
                            group["bookmark_ids"],
                            group["tags"],
                        )
                except RaindropAPIError as error:
                    if error.rejected and index == 0:
                        raise
                    if not error.rejected:
                        # It may have gone through, as after a timeout.
                        unconfirmed.append({**group, "modified": None})
                    return {
                        "applied": applied,
                        "unconfirmed": unconfirmed,
                        "not_applied": groups[index if error.rejected else index + 1 :],
                        "error": str(error),
                    }
                modified = payload.get("modified")
                if type(modified) is not int:
                    modified = None
                sent: SentTagAdditionGroup = {**group, "modified": modified}
                if modified == len(group["bookmark_ids"]):
                    applied.append(sent)
                else:
                    unconfirmed.append(sent)
        return {
            "applied": applied,
            "unconfirmed": unconfirmed,
            "not_applied": [],
            "error": None,
        }

    @server.tool(annotations=UPDATE_TOOL_ANNOTATIONS)
    async def remove_tags_from_bookmarks(
        updates: list[TagRemoval],
    ) -> TagRemovalResult:
        """Remove tags from up to 50 bookmarks; their other tags stay.

        Each update names a bookmark and the tags to take off it, spelled as
        search_bookmarks shows them. Raindrop.io has no bulk update that removes
        tags, so the server reads and rewrites one bookmark at a time, two requests
        each, and stops at the first failure. removed: Raindrop.io's answer shows
        those tags gone and the others kept. unchanged: the bookmark had none of
        them, so nothing was sent. unconfirmed: the answer does not show that, or
        the update failed after it may have gone through, as with a timeout.
        not_applied: refused or never sent. Sending unconfirmed and not_applied
        bookmarks again is safe, as the tool reads each bookmark first; wait a
        minute if the error has status 429, as Raindrop.io allows 120 requests a
        minute. If the first bookmark fails before anything may have changed, the
        tool returns the error. Bookmarks found by searching for a tag drop out of
        that search once it is removed: search page 0 again for the next ones.
        """
        removals = merge_tag_removals(
            [(update["bookmark_id"], update["tags"]) for update in updates]
        )
        removed: list[int] = []
        unchanged: list[int] = []
        unconfirmed: list[int] = []
        async with factory() as client:
            for index, (bookmark_id, tags) in enumerate(removals):
                sent = False
                try:
                    async with locked_tags([bookmark_id]):
                        payload = await client.get_bookmark(bookmark_id)
                        current = _bookmark_summary(
                            _response_item(payload, resource="bookmark")
                        )["tags"]
                        kept = [tag for tag in current if tag not in tags]
                        if len(kept) == len(current):
                            unchanged.append(bookmark_id)
                            continue
                        sent = True
                        answer = await client.update_bookmark(bookmark_id, tags=kept)
                except RaindropAPIError as error:
                    # After a timeout or a 5xx the update may have gone through.
                    maybe_applied = sent and not error.rejected
                    if index == 0 and not maybe_applied:
                        raise
                    if maybe_applied:
                        unconfirmed.append(bookmark_id)
                    rest = removals[index + 1 if maybe_applied else index :]
                    return {
                        "removed": removed,
                        "unchanged": unchanged,
                        "unconfirmed": unconfirmed,
                        "not_applied": [
                            {"bookmark_id": rest_id, "tags": rest_tags}
                            for rest_id, rest_tags in rest
                        ],
                        "error": str(error),
                    }
                # The answer holds the updated bookmark; trust it, not the status.
                item = answer.get("item")
                tags_after = item.get("tags") if isinstance(item, dict) else None
                if (
                    isinstance(tags_after, list)
                    and all(tag in tags_after for tag in kept)
                    and not any(tag in tags_after for tag in tags)
                ):
                    removed.append(bookmark_id)
                else:
                    unconfirmed.append(bookmark_id)
        return {
            "removed": removed,
            "unchanged": unchanged,
            "unconfirmed": unconfirmed,
            "not_applied": [],
            "error": None,
        }

    @server.tool(annotations=UPDATE_TOOL_ANNOTATIONS)
    async def move_bookmarks(
        collection_id: int,
        bookmark_ids: list[int],
        to_collection_id: int,
    ) -> BookmarkMoveResult:
        """Move up to 100 bookmarks of one collection to another in one request.

        collection_id is the collection they are in now (from search_bookmarks);
        -1 is Unsorted, for either side, and Trash is not offered; the two must
        differ. A to_collection_id that is public, shared or not yours, or lies
        under such a collection, is refused. confirmed is false when Raindrop.io
        reports fewer modified bookmarks than sent, or no count: check those with
        get_bookmark. A repeated move leaves bookmarks already moved where they are.
        """
        unique_ids = list(dict.fromkeys(bookmark_ids))
        async with factory() as client:
            payload = await client.move_bookmarks(
                collection_id, unique_ids, to_collection_id
            )
        modified = payload.get("modified")
        if type(modified) is not int:
            modified = None
        return {
            "collection_id": collection_id,
            "to_collection_id": to_collection_id,
            "bookmark_ids": unique_ids,
            "modified": modified,
            "confirmed": modified == len(unique_ids),
        }

    @server.tool(annotations=CREATE_TOOL_ANNOTATIONS)
    async def create_collection(
        title: str,
        parent_id: int | None = None,
        cover: str | None = None,
    ) -> CollectionCreateResult:
        """Create a private collection at the root or under parent_id, optionally
        with a cover image URL.

        A parent_id that is public, shared or not yours, or lies under such a
        collection, is refused.
        """
        async with factory() as client:
            payload = await client.create_collection(
                title, parent_id=parent_id, cover=cover
            )
        collection_id = _response_item(payload, resource="collection").get("_id")
        if type(collection_id) is not int:
            raise RaindropAPIError(
                "Raindrop.io API returned an unexpected collection response."
            )
        return {"id": collection_id, "title": title, "parent_id": parent_id}

    @server.tool(annotations=UPDATE_TOOL_ANNOTATIONS)
    async def update_collection(
        collection_id: int,
        title: str | None = None,
        cover: str | None = None,
        parent_id: int | None = None,
    ) -> CollectionUpdateResult:
        """Rename a collection, set its cover image URL, or move it under another
        collection.

        Only the supplied fields change. parent_id moves the collection into that
        collection; moving it back to the root is not supported. A move under a
        collection that is public, shared or not yours is refused, because
        Raindrop.io includes nested collections in public pages and sharing.
        """
        async with factory() as client:
            await client.update_collection(
                collection_id,
                title=title,
                cover=cover,
                parent_id=parent_id,
            )
        updated_values = {"title": title, "cover": cover, "parent_id": parent_id}
        return {
            "id": collection_id,
            "updated": True,
            "updated_fields": [
                name for name, value in updated_values.items() if value is not None
            ],
        }

    return server


mcp = create_server()


def main() -> None:
    """Run the local server over the MCP SDK's default stdio transport."""
    mcp.run()


if __name__ == "__main__":
    main()

from __future__ import annotations

import asyncio
import json
import sys

import httpx
import pytest
from mcp import Client, StdioServerParameters
from mcp_types import CallToolResult

from raindrop_mcp.client import RaindropClient
from raindrop_mcp.server import create_server


@pytest.mark.asyncio
async def test_server_exposes_required_tools() -> None:
    transport = httpx.MockTransport(
        lambda request: httpx.Response(200, json={"result": True, "items": []})
    )
    server = create_server(lambda: RaindropClient("test-token", transport=transport))

    async with Client(server) as client:
        tools = await client.list_tools()

    tools_by_name = {tool.name: tool for tool in tools.tools}

    assert set(tools_by_name) == {
        "list_collections",
        "list_tags",
        "search_collection_icons",
        "search_bookmarks",
        "get_bookmark",
        "create_bookmark",
        "update_bookmark",
        "add_tags_to_bookmarks",
        "remove_tags_from_bookmarks",
        "move_bookmarks",
        "create_collection",
        "update_collection",
    }
    assert {
        name: tool.annotations.model_dump(by_alias=True, exclude_none=True)
        for name, tool in tools_by_name.items()
    } == {
        "list_collections": {"readOnlyHint": True, "openWorldHint": True},
        "list_tags": {"readOnlyHint": True, "openWorldHint": True},
        "search_collection_icons": {"readOnlyHint": True, "openWorldHint": True},
        "search_bookmarks": {"readOnlyHint": True, "openWorldHint": True},
        "get_bookmark": {"readOnlyHint": True, "openWorldHint": True},
        "create_bookmark": {
            "readOnlyHint": False,
            "destructiveHint": False,
            "idempotentHint": False,
            "openWorldHint": True,
        },
        "update_bookmark": {
            "readOnlyHint": False,
            "destructiveHint": True,
            "idempotentHint": False,
            "openWorldHint": True,
        },
        "add_tags_to_bookmarks": {
            "readOnlyHint": False,
            "destructiveHint": False,
            "idempotentHint": False,
            "openWorldHint": True,
        },
        "remove_tags_from_bookmarks": {
            "readOnlyHint": False,
            "destructiveHint": True,
            "idempotentHint": False,
            "openWorldHint": True,
        },
        "move_bookmarks": {
            "readOnlyHint": False,
            "destructiveHint": True,
            "idempotentHint": False,
            "openWorldHint": True,
        },
        "create_collection": {
            "readOnlyHint": False,
            "destructiveHint": False,
            "idempotentHint": False,
            "openWorldHint": True,
        },
        "update_collection": {
            "readOnlyHint": False,
            "destructiveHint": True,
            "idempotentHint": False,
            "openWorldHint": True,
        },
    }
    assert set(tools_by_name["search_bookmarks"].output_schema["properties"]) == {
        "items",
        "count",
        "total",
        "has_more",
        "page",
        "per_page",
    }
    assert set(tools_by_name["get_bookmark"].output_schema["properties"]) == {
        "item"
    }
    assert set(tools_by_name["list_tags"].output_schema["properties"]) == {
        "items",
        "count",
    }


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "important_field", [{}, {"important": False}, {"important": True}]
)
async def test_server_calls_tool_through_in_process_transport(
    important_field: dict[str, bool],
) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/rest/v1/raindrop/42"
        return httpx.Response(
            200,
            json={
                "result": True,
                "item": {
                    "_id": 42,
                    "title": "Example",
                    "link": "https://example.com",
                    "tags": ["reference"],
                    "collection": {"$id": 123},
                    **important_field,
                    "excerpt": "Useful description",
                    "note": "Remember this",
                    "created": "2026-08-30T10:00:00.000Z",
                    "lastUpdate": "2026-08-30T11:00:00.000Z",
                    "cover": "https://example.com/cover.jpg",
                    "domain": "example.com",
                    "type": "article",
                    "media": [{"link": "https://example.com/heavy.jpg"}],
                    "cache": {"status": "ready", "size": 100000},
                    "highlights": [{"text": "Large highlight"}],
                },
            },
        )

    transport = httpx.MockTransport(handler)
    server = create_server(lambda: RaindropClient("test-token", transport=transport))

    async with Client(server) as client:
        result = await client.call_tool("get_bookmark", {"bookmark_id": 42})

    assert result.structured_content == {
        "item": {
            "id": 42,
            "title": "Example",
            "link": "https://example.com",
            "tags": ["reference"],
            "collection_id": 123,
            "important": important_field.get("important", False),
            "excerpt": "Useful description",
            "note": "Remember this",
            "created": "2026-08-30T10:00:00.000Z",
            "last_update": "2026-08-30T11:00:00.000Z",
            "cover": "https://example.com/cover.jpg",
            "domain": "example.com",
            "type": "article",
        },
    }


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "important_field", [{}, {"important": False}, {"important": True}]
)
async def test_server_compacts_search_results_and_supports_listing(
    important_field: dict[str, bool],
) -> None:
    seen_request: httpx.Request | None = None

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal seen_request
        seen_request = request
        return httpx.Response(
            200,
            json={
                "result": True,
                "items": [
                    {
                        "_id": 42,
                        "title": "Example",
                        "link": "https://example.com",
                        "tags": ["reference"],
                        "collection": {"$id": 123},
                        **important_field,
                        "excerpt": "Excluded from summaries",
                        "media": [{"link": "https://example.com/heavy.jpg"}],
                        "cache": {"status": "ready"},
                    }
                ],
            },
        )

    transport = httpx.MockTransport(handler)
    server = create_server(lambda: RaindropClient("test-token", transport=transport))

    async with Client(server) as client:
        result = await client.call_tool("search_bookmarks", {})

    assert result.structured_content == {
        "items": [
            {
                "id": 42,
                "title": "Example",
                "link": "https://example.com",
                "tags": ["reference"],
                "collection_id": 123,
                "important": important_field.get("important", False),
            }
        ],
        "count": 1,
        "total": None,
        "has_more": False,
        "page": 0,
        "per_page": 20,
    }
    assert seen_request is not None
    assert dict(seen_request.url.params) == {
        "page": "0",
        "perpage": "20",
        "sort": "-created",
        "nested": "true",
    }


def search_item(bookmark_id: int, excerpt: str) -> dict[str, object]:
    return {
        "_id": bookmark_id,
        "title": "Naamloos",
        "link": f"https://example.com/{bookmark_id}",
        "tags": [],
        "collection": {"$id": 123},
        "excerpt": excerpt,
    }


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("api_count", "page", "per_page", "expected_total", "expected_has_more"),
    [
        (45, 1, 2, 45, True),
        (4, 1, 2, 4, False),
        # Without a total, a full page is taken to mean that more may follow.
        (None, 0, 2, None, True),
        (None, 0, 3, None, False),
        ("45", 0, 2, None, True),
        (-1, 0, 3, None, False),
    ],
)
async def test_server_reports_search_totals_and_whether_more_follow(
    api_count: object,
    page: int,
    per_page: int,
    expected_total: int | None,
    expected_has_more: bool,
) -> None:
    count_field = {} if api_count is None else {"count": api_count}
    transport = httpx.MockTransport(
        lambda request: httpx.Response(
            200,
            json={
                "result": True,
                "items": [search_item(1, "a"), search_item(2, "b")],
                **count_field,
            },
        )
    )
    server = create_server(lambda: RaindropClient("test-token", transport=transport))

    async with Client(server) as client:
        result = await client.call_tool(
            "search_bookmarks", {"page": page, "per_page": per_page}
        )

    assert result.structured_content is not None
    assert result.structured_content["total"] == expected_total
    assert result.structured_content["has_more"] is expected_has_more


@pytest.mark.asyncio
async def test_server_adds_excerpts_to_search_results_only_when_asked() -> None:
    transport = httpx.MockTransport(
        lambda request: httpx.Response(
            200,
            json={
                "result": True,
                "items": [
                    search_item(1, "Hydroponie voor kamerplanten"),
                    search_item(2, ""),
                    search_item(3, "x" * 400),
                ],
            },
        )
    )
    server = create_server(lambda: RaindropClient("test-token", transport=transport))

    async with Client(server) as client:
        with_excerpt = await client.call_tool(
            "search_bookmarks", {"include_excerpt": True}
        )
        without_excerpt = await client.call_tool("search_bookmarks", {})

    assert with_excerpt.structured_content is not None
    assert [item.get("excerpt") for item in with_excerpt.structured_content["items"]] == [
        "Hydroponie voor kamerplanten",
        None,
        "x" * 300,
    ]
    assert without_excerpt.structured_content is not None
    assert all(
        "excerpt" not in item for item in without_excerpt.structured_content["items"]
    )


@pytest.mark.asyncio
@pytest.mark.parametrize("important", [None, 0, "false"])
async def test_server_rejects_non_boolean_favorite_flags(important: object) -> None:
    transport = httpx.MockTransport(
        lambda request: httpx.Response(
            200,
            json={
                "result": True,
                "items": [
                    {
                        "_id": 42,
                        "title": "Example",
                        "link": "https://example.com",
                        "tags": [],
                        "collection": {"$id": 123},
                        "important": important,
                    }
                ],
            },
        )
    )
    server = create_server(lambda: RaindropClient("test-token", transport=transport))

    async with Client(server) as client:
        result = await client.call_tool("search_bookmarks", {})

    assert result.is_error


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("api_items", "expected"),
    [
        ([], {"items": [], "count": 0}),
        (
            [
                {"_id": "S & S", "count": 100, "extra": "omitted"},
                {"_id": "tuin", "count": 2},
            ],
            {
                "items": [
                    {"tag": "S & S", "count": 100},
                    {"tag": "tuin", "count": 2},
                ],
                "count": 2,
            },
        ),
    ],
)
async def test_server_lists_compact_tags(
    api_items: list[dict[str, object]],
    expected: dict[str, object],
) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/rest/v1/tags/123"
        return httpx.Response(200, json={"result": True, "items": api_items})

    transport = httpx.MockTransport(handler)
    server = create_server(lambda: RaindropClient("test-token", transport=transport))

    async with Client(server) as client:
        result = await client.call_tool("list_tags", {"collection_id": 123})

    assert not result.is_error
    assert result.structured_content == expected


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "items",
    [
        None,
        ["invalid-item"],
        [{"_id": 42, "count": 1}],
        [{"_id": "private-tag", "count": "1"}],
        [{"_id": "private-tag", "count": True}],
        [{"_id": "private-tag", "count": -1}],
        [{"_id": "private-tag"}],
    ],
)
async def test_server_rejects_invalid_tag_responses(items: object) -> None:
    transport = httpx.MockTransport(
        lambda request: httpx.Response(200, json={"result": True, "items": items})
    )
    server = create_server(lambda: RaindropClient("test-token", transport=transport))

    async with Client(server) as client:
        result = await client.call_tool("list_tags", {})

    assert result.is_error
    assert "private-tag" not in result.model_dump_json()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("status", "arguments", "message"),
    [
        (401, {"query": "MCP"}, "Raindrop.io API request failed with status 401."),
        (200, {"per_page": 51}, "per_page must be between 1 and 50."),
    ],
)
async def test_server_returns_the_text_of_anticipated_errors(
    status: int,
    arguments: dict[str, object],
    message: str,
) -> None:
    transport = httpx.MockTransport(
        lambda request: httpx.Response(status, json={"errorMessage": "private-detail"})
    )
    server = create_server(lambda: RaindropClient("test-token", transport=transport))

    async with Client(server) as client:
        result = await client.call_tool("search_bookmarks", arguments)

    assert result.is_error
    assert [block.text for block in result.content] == [
        f"Error executing tool search_bookmarks: {message}"
    ]
    assert "private-detail" not in result.model_dump_json()


@pytest.mark.asyncio
async def test_server_compacts_collections() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        item = (
            {
                "_id": 1,
                "title": "Root",
                "count": 3,
                "cover": ["https://example.com/root.jpg"],
                "user": {"$id": 99},
            }
            if request.url.path.endswith("/collections")
            else {
                "_id": 2,
                "title": "Child",
                "count": 1,
                "parent": {"$id": 1},
                "access": {"level": 4},
            }
        )
        return httpx.Response(200, json={"result": True, "items": [item]})

    transport = httpx.MockTransport(handler)
    server = create_server(lambda: RaindropClient("test-token", transport=transport))

    async with Client(server) as client:
        result = await client.call_tool("list_collections", {})

    assert result.structured_content == {
        "items": [
            {"id": 1, "title": "Root", "count": 3, "parent_id": None},
            {"id": 2, "title": "Child", "count": 1, "parent_id": 1},
        ],
        "count": 2,
    }


@pytest.mark.asyncio
async def test_server_returns_compact_create_and_update_results() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.method == "GET":
            assert request.url.path == "/rest/v1/collection/123"
            return httpx.Response(
                200,
                json={
                    "result": True,
                    "item": {"_id": 123, "public": False, "access": {"level": 4}},
                },
            )
        if request.method == "POST":
            return httpx.Response(
                200,
                json={
                    "result": True,
                    "item": {
                        "_id": 42,
                        "title": "Example",
                        "link": "https://example.com",
                        "tags": [],
                        "collection": {"$id": 123},
                        "media": [{"link": "https://example.com/heavy.jpg"}],
                    },
                },
            )
        return httpx.Response(200, json={"result": True})

    transport = httpx.MockTransport(handler)
    server = create_server(lambda: RaindropClient("test-token", transport=transport))

    async with Client(server) as client:
        created = await client.call_tool(
            "create_bookmark",
            {"link": "https://example.com", "collection_id": 123},
        )
        updated = await client.call_tool(
            "update_bookmark",
            {
                "bookmark_id": 42,
                "tags": [],
                "note": "",
                "important": False,
                "reparse_metadata": True,
            },
        )

    assert created.structured_content == {
        "item": {
            "id": 42,
            "title": "Example",
            "link": "https://example.com",
            "tags": [],
            "collection_id": 123,
            "important": False,
        }
    }
    assert updated.structured_content == {
        "id": 42,
        "updated": True,
        "updated_fields": ["tags", "note", "important", "reparse_metadata"],
    }


@pytest.mark.asyncio
async def test_server_returns_compact_collection_update_result() -> None:
    seen_request: httpx.Request | None = None

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal seen_request
        seen_request = request
        return httpx.Response(200, json={"result": True, "item": {"_id": 7}})

    transport = httpx.MockTransport(handler)
    server = create_server(lambda: RaindropClient("test-token", transport=transport))

    async with Client(server) as client:
        result = await client.call_tool(
            "update_collection",
            {"collection_id": 7, "cover": "https://example.com/icon.png"},
        )

    assert result.structured_content == {
        "id": 7,
        "updated": True,
        "updated_fields": ["cover"],
    }
    assert seen_request is not None
    assert seen_request.method == "PUT"
    assert seen_request.url.path == "/rest/v1/collection/7"


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("answer", "modified", "confirmed"),
    [
        ({"result": True, "modified": 2}, 2, True),
        ({"result": True, "modified": 1}, 1, False),
        ({"result": True}, None, False),
    ],
)
async def test_server_reports_whether_a_move_is_confirmed(
    answer: dict[str, object],
    modified: int | None,
    confirmed: bool,
) -> None:
    transport = httpx.MockTransport(lambda request: httpx.Response(200, json=answer))
    server = create_server(lambda: RaindropClient("test-token", transport=transport))

    async with Client(server) as client:
        result = await client.call_tool(
            "move_bookmarks",
            {"collection_id": 10, "bookmark_ids": [5, 6, 5], "to_collection_id": -1},
        )

    assert result.structured_content == {
        "collection_id": 10,
        "to_collection_id": -1,
        "bookmark_ids": [5, 6],
        "modified": modified,
        "confirmed": confirmed,
    }


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("item", "expected"),
    [
        (
            {"_id": 9, "title": "Recepten", "count": 0, "public": False},
            {"id": 9, "title": "Recepten", "parent_id": None},
        ),
        ({"title": "Recepten"}, None),
        ({"_id": "9"}, None),
    ],
)
async def test_server_returns_a_compact_create_collection_result(
    item: dict[str, object],
    expected: dict[str, object] | None,
) -> None:
    transport = httpx.MockTransport(
        lambda request: httpx.Response(200, json={"result": True, "item": item})
    )
    server = create_server(lambda: RaindropClient("test-token", transport=transport))

    async with Client(server) as client:
        result = await client.call_tool("create_collection", {"title": "Recepten"})

    if expected is None:
        assert result.is_error
    else:
        assert result.structured_content == expected


@pytest.mark.asyncio
async def test_server_returns_at_most_twenty_icon_png_urls() -> None:
    icons8 = [{"png": f"https://icons.example/{n}.png"} for n in range(15)]
    iconfinder = [
        {"svg": "https://icons.example/svg-only.svg"},
        *(
            {"png": f"https://finder.example/{n}.png", "svg": "https://x.svg"}
            for n in range(10)
        ),
    ]
    transport = httpx.MockTransport(
        lambda request: httpx.Response(
            200,
            json={
                "result": True,
                "items": [
                    {"title": "Icons8", "icons": icons8},
                    {"title": "Iconfinder", "icons": iconfinder},
                ],
            },
        )
    )
    server = create_server(lambda: RaindropClient("test-token", transport=transport))

    async with Client(server) as client:
        result = await client.call_tool("search_collection_icons", {"query": "plant"})

    assert result.structured_content is not None
    assert result.structured_content["count"] == 20
    items = result.structured_content["items"]
    assert items[0] == {"source": "Icons8", "url": "https://icons.example/0.png"}
    assert items[15] == {"source": "Iconfinder", "url": "https://finder.example/0.png"}
    assert len(items) == 20


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "items",
    [None, [{"title": "Icons8"}], [{"title": 8, "icons": []}], ["Icons8"]],
)
async def test_server_rejects_invalid_icon_responses(items: object) -> None:
    transport = httpx.MockTransport(
        lambda request: httpx.Response(200, json={"result": True, "items": items})
    )
    server = create_server(lambda: RaindropClient("test-token", transport=transport))

    async with Client(server) as client:
        result = await client.call_tool("search_collection_icons", {"query": "plant"})

    assert result.is_error


TAG_UPDATES: list[dict[str, object]] = [
    {"bookmark_id": 1, "collection_id": 10, "tags": ["b", "a"]},
    {"bookmark_id": 2, "collection_id": 20, "tags": ["a"]},
    {"bookmark_id": 3, "collection_id": 10, "tags": ["a", "b"]},
    {"bookmark_id": 4, "collection_id": -1, "tags": ["c"]},
]
G10: dict[str, object] = {"collection_id": 10, "tags": ["a", "b"], "bookmark_ids": [1, 3]}
G20: dict[str, object] = {"collection_id": 20, "tags": ["a"], "bookmark_ids": [2]}
GU: dict[str, object] = {"collection_id": -1, "tags": ["c"], "bookmark_ids": [4]}


async def add_tags_answered_by(
    answers: list[object],
    requests: list[tuple[str, str, object]] | None = None,
) -> CallToolResult:
    """Call add_tags_to_bookmarks with TAG_UPDATES and answer request n with
    answers[n]: a JSON body, an error status, or an httpx exception class."""

    def handler(request: httpx.Request) -> httpx.Response:
        if requests is not None:
            requests.append(
                (request.method, request.url.path, json.loads(request.content))
            )
        answer = answers.pop(0)
        if isinstance(answer, type):
            raise answer("private-detail", request=request)
        if isinstance(answer, int):
            return httpx.Response(answer, json={"errorMessage": "private-detail"})
        return httpx.Response(200, json=answer)

    transport = httpx.MockTransport(handler)
    server = create_server(lambda: RaindropClient("test-token", transport=transport))
    async with Client(server) as client:
        return await client.call_tool("add_tags_to_bookmarks", {"updates": TAG_UPDATES})


@pytest.mark.asyncio
async def test_server_adds_tags_with_one_bulk_update_per_group() -> None:
    requests: list[tuple[str, str, object]] = []

    result = await add_tags_answered_by(
        [{"result": True, "modified": 2}, {"modified": 1}, {"modified": 1}], requests
    )

    assert requests == [
        ("PUT", "/rest/v1/raindrops/10", {"ids": [1, 3], "tags": ["a", "b"]}),
        ("PUT", "/rest/v1/raindrops/20", {"ids": [2], "tags": ["a"]}),
        ("PUT", "/rest/v1/raindrops/-1", {"ids": [4], "tags": ["c"]}),
    ]
    assert result.structured_content == {
        "applied": [
            {**G10, "modified": 2},
            {**G20, "modified": 1},
            {**GU, "modified": 1},
        ],
        "unconfirmed": [],
        "not_applied": [],
        "error": None,
    }


@pytest.mark.asyncio
async def test_server_leaves_a_group_unconfirmed_without_a_full_modified_count() -> None:
    result = await add_tags_answered_by(
        [{"result": True, "modified": 1}, {"result": True}, {"modified": 1}]
    )

    assert result.structured_content == {
        "applied": [{**GU, "modified": 1}],
        "unconfirmed": [{**G10, "modified": 1}, {**G20, "modified": None}],
        "not_applied": [],
        "error": None,
    }


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("failure", "unconfirmed", "not_applied", "error"),
    [
        # Refused: the failed group is certainly not applied.
        (429, [], [G20, GU], "Raindrop.io API request failed with status 429."),
        ({"result": False}, [], [G20, GU], "Raindrop.io API rejected the request."),
        # It may have gone through before the error.
        (
            503,
            [{**G20, "modified": None}],
            [GU],
            "Raindrop.io API request failed with status 503.",
        ),
        (
            httpx.ReadTimeout,
            [{**G20, "modified": None}],
            [GU],
            "Unable to reach the Raindrop.io API.",
        ),
    ],
)
async def test_server_stops_at_a_failed_tag_group(
    failure: object,
    unconfirmed: list[dict[str, object]],
    not_applied: list[dict[str, object]],
    error: str,
) -> None:
    result = await add_tags_answered_by([{"modified": 2}, failure])

    assert result.structured_content == {
        "applied": [{**G10, "modified": 2}],
        "unconfirmed": unconfirmed,
        "not_applied": not_applied,
        "error": error,
    }
    assert "private-detail" not in result.model_dump_json()


@pytest.mark.asyncio
async def test_server_reports_a_first_tag_group_that_may_have_gone_through() -> None:
    result = await add_tags_answered_by([httpx.ReadTimeout])

    assert not result.is_error
    assert result.structured_content == {
        "applied": [],
        "unconfirmed": [{**G10, "modified": None}],
        "not_applied": [G20, GU],
        "error": "Unable to reach the Raindrop.io API.",
    }


@pytest.mark.asyncio
async def test_server_returns_an_error_when_the_first_tag_group_is_refused() -> None:
    result = await add_tags_answered_by([401])

    assert result.is_error
    assert [block.text for block in result.content] == [
        "Error executing tool add_tags_to_bookmarks: "
        "Raindrop.io API request failed with status 401."
    ]



TAG_REMOVALS: list[dict[str, object]] = [
    {"bookmark_id": 1, "tags": ["a"]},
    {"bookmark_id": 2, "tags": ["a"]},
    {"bookmark_id": 3, "tags": ["a"]},
]
def bookmark_with_tags(bookmark_id: int, tags: list[str]) -> dict[str, object]:
    return {
        "result": True,
        "item": {
            "_id": bookmark_id,
            "title": f"Bookmark {bookmark_id}",
            "link": f"https://example.com/{bookmark_id}",
            "tags": tags,
            "collection": {"$id": 10},
        },
    }


async def remove_tags_answered_by(
    answers: list[object],
    updates: list[dict[str, object]] = TAG_REMOVALS,
    requests: list[tuple[str, str, object]] | None = None,
) -> CallToolResult:
    """Call remove_tags_from_bookmarks and answer request n with answers[n]: a JSON
    body, an error status, or an httpx exception class."""

    def handler(request: httpx.Request) -> httpx.Response:
        if requests is not None:
            requests.append(
                (
                    request.method,
                    request.url.path,
                    json.loads(request.content) if request.content else None,
                )
            )
        answer = answers.pop(0)
        if isinstance(answer, type):
            raise answer("private-detail", request=request)
        if isinstance(answer, int):
            return httpx.Response(answer, json={"errorMessage": "private-detail"})
        return httpx.Response(200, json=answer)

    transport = httpx.MockTransport(handler)
    server = create_server(lambda: RaindropClient("test-token", transport=transport))
    async with Client(server) as client:
        return await client.call_tool(
            "remove_tags_from_bookmarks", {"updates": updates}
        )


@pytest.mark.asyncio
async def test_server_removes_tags_one_bookmark_at_a_time_and_keeps_the_others() -> None:
    requests: list[tuple[str, str, object]] = []

    result = await remove_tags_answered_by(
        [
            bookmark_with_tags(1, ["a", "keep", "b"]),
            bookmark_with_tags(1, ["keep"]),
            bookmark_with_tags(2, ["keep"]),
            bookmark_with_tags(3, ["a"]),
            bookmark_with_tags(3, []),
        ],
        [
            {"bookmark_id": 1, "tags": ["a"]},
            {"bookmark_id": 2, "tags": ["x"]},
            {"bookmark_id": 1, "tags": ["b"]},
            {"bookmark_id": 3, "tags": ["a"]},
        ],
        requests,
    )

    assert requests == [
        ("GET", "/rest/v1/raindrop/1", None),
        ("PUT", "/rest/v1/raindrop/1", {"tags": ["keep"]}),
        ("GET", "/rest/v1/raindrop/2", None),
        ("GET", "/rest/v1/raindrop/3", None),
        ("PUT", "/rest/v1/raindrop/3", {"tags": []}),
    ]
    assert result.structured_content == {
        "removed": [1, 3],
        "unchanged": [2],
        "unconfirmed": [],
        "not_applied": [],
        "error": None,
    }


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "answer",
    [
        # Still holds the removed tag.
        bookmark_with_tags(1, ["a", "keep"]),
        # Lost the tag that stays.
        bookmark_with_tags(1, []),
        {"result": True},
        {"result": True, "item": {"tags": None}},
    ],
)
async def test_server_leaves_a_removal_unconfirmed_unless_the_answer_shows_it(
    answer: dict[str, object],
) -> None:
    result = await remove_tags_answered_by(
        [
            bookmark_with_tags(1, ["a", "keep"]),
            answer,
            bookmark_with_tags(2, ["a"]),
            bookmark_with_tags(2, []),
            bookmark_with_tags(3, ["b"]),
        ]
    )

    assert result.structured_content == {
        "removed": [2],
        "unchanged": [3],
        "unconfirmed": [1],
        "not_applied": [],
        "error": None,
    }


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("tool", "arguments", "final_tags"),
    [
        (
            "remove_tags_from_bookmarks",
            {"updates": [{"bookmark_id": 1, "tags": ["b"]}]},
            ["keep"],
        ),
        (
            "add_tags_to_bookmarks",
            {"updates": [{"bookmark_id": 1, "collection_id": 10, "tags": ["new"]}]},
            ["b", "keep", "new"],
        ),
        ("update_bookmark", {"bookmark_id": 1, "tags": ["x"]}, ["x"]),
    ],
)
async def test_server_serializes_tag_writes_on_one_bookmark_with_a_removal(
    tool: str,
    arguments: dict[str, object],
    final_tags: list[str],
) -> None:
    """Remove a from [a, b, keep] while another call writes tags of that bookmark:
    in either order, both changes must last."""
    tags = ["a", "b", "keep"]

    async def handler(request: httpx.Request) -> httpx.Response:
        nonlocal tags
        if request.method == "GET":
            read = list(tags)
            # Without serializing, the other call writes meanwhile.
            await asyncio.sleep(0.01)
            return httpx.Response(200, json=bookmark_with_tags(1, read))
        body = json.loads(request.content)
        if request.url.path == "/rest/v1/raindrops/10":
            tags = [*tags, *(tag for tag in body["tags"] if tag not in tags)]
            return httpx.Response(200, json={"result": True, "modified": 1})
        tags = body["tags"]
        return httpx.Response(200, json=bookmark_with_tags(1, tags))

    transport = httpx.MockTransport(handler)
    server = create_server(lambda: RaindropClient("test-token", transport=transport))
    async with Client(server) as client:
        removal, other = await asyncio.gather(
            client.call_tool(
                "remove_tags_from_bookmarks",
                {"updates": [{"bookmark_id": 1, "tags": ["a"]}]},
            ),
            client.call_tool(tool, arguments),
        )

    assert tags == final_tags
    assert not removal.is_error and not other.is_error


REST_2_3 = [{"bookmark_id": 2, "tags": ["a"]}, {"bookmark_id": 3, "tags": ["a"]}]
REST_3 = [{"bookmark_id": 3, "tags": ["a"]}]
B2 = bookmark_with_tags(2, ["a"])


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("failure", "unconfirmed", "not_applied", "error"),
    [
        # The read failed, so nothing was sent for bookmark 2.
        ([429], [], REST_2_3, "Raindrop.io API request failed with status 429."),
        ([httpx.ReadTimeout], [], REST_2_3, "Unable to reach the Raindrop.io API."),
        # The update was refused.
        ([B2, 429], [], REST_2_3, "Raindrop.io API request failed with status 429."),
        ([B2, {"result": False}], [], REST_2_3, "Raindrop.io API rejected the request."),
        # The update may have gone through before the error.
        ([B2, 503], [2], REST_3, "Raindrop.io API request failed with status 503."),
        ([B2, httpx.ReadTimeout], [2], REST_3, "Unable to reach the Raindrop.io API."),
    ],
)
async def test_server_stops_at_a_failed_tag_removal(
    failure: list[object],
    unconfirmed: list[int],
    not_applied: list[dict[str, object]],
    error: str,
) -> None:
    result = await remove_tags_answered_by(
        [bookmark_with_tags(1, ["a"]), bookmark_with_tags(1, []), *failure]
    )

    assert result.structured_content == {
        "removed": [1],
        "unchanged": [],
        "unconfirmed": unconfirmed,
        "not_applied": not_applied,
        "error": error,
    }
    assert "private-detail" not in result.model_dump_json()


@pytest.mark.asyncio
async def test_server_reports_a_first_tag_removal_that_may_have_gone_through() -> None:
    result = await remove_tags_answered_by(
        [bookmark_with_tags(1, ["a"]), httpx.ReadTimeout]
    )

    assert not result.is_error
    assert result.structured_content == {
        "removed": [],
        "unchanged": [],
        "unconfirmed": [1],
        "not_applied": REST_2_3,
        "error": "Unable to reach the Raindrop.io API.",
    }


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "answers", [[401], [httpx.ReadTimeout], [bookmark_with_tags(1, ["a"]), 401]]
)
async def test_server_returns_an_error_when_the_first_tag_removal_changed_nothing(
    answers: list[object],
) -> None:
    result = await remove_tags_answered_by(answers)

    assert result.is_error
    assert result.content[0].text.startswith(
        "Error executing tool remove_tags_from_bookmarks: "
    )
    assert "private-detail" not in result.model_dump_json()


@pytest.mark.asyncio
async def test_module_entry_point_serves_tools_over_stdio() -> None:
    parameters = StdioServerParameters(
        command=sys.executable,
        args=["-m", "raindrop_mcp"],
        env={"RAINDROP_ACCESS_TOKEN": "fake-test-token"},
    )

    async with Client(parameters) as client:
        tools = await client.list_tools()

    assert {tool.name for tool in tools.tools} == {
        "list_collections",
        "list_tags",
        "search_collection_icons",
        "search_bookmarks",
        "get_bookmark",
        "create_bookmark",
        "update_bookmark",
        "add_tags_to_bookmarks",
        "remove_tags_from_bookmarks",
        "move_bookmarks",
        "create_collection",
        "update_collection",
    }

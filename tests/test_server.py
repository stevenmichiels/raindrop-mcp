from __future__ import annotations

import sys

import httpx
import pytest
from mcp import Client, StdioServerParameters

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
        "search_bookmarks",
        "get_bookmark",
        "create_bookmark",
        "update_bookmark",
        "update_collection",
    }
    assert {
        name: tool.annotations.model_dump(by_alias=True, exclude_none=True)
        for name, tool in tools_by_name.items()
    } == {
        "list_collections": {"readOnlyHint": True, "openWorldHint": True},
        "list_tags": {"readOnlyHint": True, "openWorldHint": True},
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
        "search_bookmarks",
        "get_bookmark",
        "create_bookmark",
        "update_bookmark",
        "update_collection",
    }

from __future__ import annotations

import json

import httpx
import pytest

from raindrop_mcp.client import (
    ACCESS_TOKEN_ENV,
    MAX_BULK_BOOKMARKS,
    RaindropAPIError,
    MAX_TAG_REMOVALS,
    RaindropClient,
    group_tag_additions,
    merge_tag_removals,
)

TEST_TOKEN = "test-token-that-must-stay-private"


def make_client(handler: httpx.MockTransport) -> RaindropClient:
    return RaindropClient(TEST_TOKEN, transport=handler)


def test_from_environment_requires_access_token(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv(ACCESS_TOKEN_ENV, raising=False)

    with pytest.raises(RuntimeError, match=ACCESS_TOKEN_ENV):
        RaindropClient.from_environment()


@pytest.mark.asyncio
async def test_list_collections_combines_root_and_children() -> None:
    requests: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        root = {"_id": 1, "title": "Root"}
        # Raindrop.io's /collections/childrens also returns the root collections.
        items = (
            [root]
            if request.url.path.endswith("/collections")
            else [{"_id": 2, "title": "Child", "parent": {"$id": 1}}, root]
        )
        return httpx.Response(200, json={"result": True, "items": items})

    async with make_client(httpx.MockTransport(handler)) as client:
        result = await client.list_collections()

    assert result["count"] == 2
    assert [item["_id"] for item in result["items"]] == [1, 2]
    assert [request.url.path for request in requests] == [
        "/rest/v1/collections",
        "/rest/v1/collections/childrens",
    ]
    assert all(
        request.headers["Authorization"] == f"Bearer {TEST_TOKEN}"
        for request in requests
    )


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("kwargs", "expected_path"),
    [
        ({}, "/rest/v1/tags"),
        ({"collection_id": 0}, "/rest/v1/tags"),
        ({"collection_id": 123}, "/rest/v1/tags/123"),
        ({"collection_id": -1}, "/rest/v1/tags/-1"),
    ],
)
async def test_list_tags_uses_optional_collection_endpoint(
    kwargs: dict[str, int],
    expected_path: str,
) -> None:
    requests: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        assert request.method == "GET"
        assert request.url.path == expected_path
        assert not request.url.params
        return httpx.Response(
            200, json={"result": True, "items": [{"_id": "api", "count": 100}]}
        )

    async with make_client(httpx.MockTransport(handler)) as client:
        result = await client.list_tags(**kwargs)

    assert result["items"] == [{"_id": "api", "count": 100}]
    assert len(requests) == 1


@pytest.mark.asyncio
async def test_search_bookmarks_sends_supported_query_parameters() -> None:
    seen_request: httpx.Request | None = None

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal seen_request
        seen_request = request
        return httpx.Response(200, json={"result": True, "items": [{"_id": 42}]})

    async with make_client(httpx.MockTransport(handler)) as client:
        result = await client.search_bookmarks(
            "tag:python",
            collection_id=123,
            page=2,
            per_page=25,
            sort="-created",
            nested=False,
        )

    assert result["items"] == [{"_id": 42}]
    assert seen_request is not None
    assert seen_request.url.path == "/rest/v1/raindrops/123"
    assert dict(seen_request.url.params) == {
        "search": "tag:python",
        "page": "2",
        "perpage": "25",
        "sort": "-created",
        "nested": "false",
    }


@pytest.mark.asyncio
@pytest.mark.parametrize("query", [None, "   "])
async def test_search_bookmarks_omits_blank_query_and_defaults_to_twenty(
    query: str | None,
) -> None:
    seen_request: httpx.Request | None = None

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal seen_request
        seen_request = request
        return httpx.Response(200, json={"result": True, "items": []})

    async with make_client(httpx.MockTransport(handler)) as client:
        await client.search_bookmarks(query)

    assert seen_request is not None
    assert dict(seen_request.url.params) == {
        "page": "0",
        "perpage": "20",
        "sort": "-created",
        "nested": "true",
    }


@pytest.mark.asyncio
async def test_search_bookmarks_defaults_to_relevance_for_a_query() -> None:
    seen_request: httpx.Request | None = None

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal seen_request
        seen_request = request
        return httpx.Response(200, json={"result": True, "items": []})

    async with make_client(httpx.MockTransport(handler)) as client:
        await client.search_bookmarks("python")

    assert seen_request is not None
    assert seen_request.url.params["search"] == "python"
    assert seen_request.url.params["sort"] == "score"


@pytest.mark.asyncio
async def test_search_collection_icons_encodes_the_text_in_the_path() -> None:
    seen: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request.url.raw_path.decode())
        return httpx.Response(200, json={"result": True, "items": []})

    async with make_client(httpx.MockTransport(handler)) as client:
        await client.search_collection_icons(" kamer plant/../x ")

    assert seen == ["/rest/v1/collections/covers/kamer%20plant%2F..%2Fx"]


@pytest.mark.asyncio
# HTTPX resolves . and .. as path segments, which would call another endpoint.
@pytest.mark.parametrize("query", ["  ", ".", " .. "])
async def test_search_collection_icons_rejects_blank_text_and_dot_segments(
    query: str,
) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        raise AssertionError("No request should be sent.")

    async with make_client(httpx.MockTransport(handler)) as client:
        with pytest.raises(ValueError) as exc_info:
            await client.search_collection_icons(query)

    assert str(exc_info.value) == 'Icon search text must not be empty, "." or "..".'


@pytest.mark.asyncio
async def test_get_bookmark_uses_single_raindrop_endpoint() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.method == "GET"
        assert request.url.path == "/rest/v1/raindrop/42"
        return httpx.Response(200, json={"result": True, "item": {"_id": 42}})

    async with make_client(httpx.MockTransport(handler)) as client:
        result = await client.get_bookmark(42)

    assert result["item"]["_id"] == 42


@pytest.mark.asyncio
async def test_create_bookmark_builds_official_payload() -> None:
    seen_payload: dict[str, object] | None = None

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal seen_payload
        if request.method == "GET":
            assert request.url.path == "/rest/v1/collection/123"
            return httpx.Response(
                200,
                json={"result": True, "item": {"_id": 123, "public": False, **OWNED}},
            )
        assert request.method == "POST"
        assert request.url.path == "/rest/v1/raindrop"
        seen_payload = json.loads(request.content)
        return httpx.Response(200, json={"result": True, "item": {"_id": 42}})

    async with make_client(httpx.MockTransport(handler)) as client:
        await client.create_bookmark(
            "https://example.com",
            title="Example",
            collection_id=123,
            tags=["reference"],
            important=False,
        )

    assert seen_payload == {
        "link": "https://example.com",
        "title": "Example",
        "tags": ["reference"],
        "important": False,
        "collection": {"$id": 123},
        "pleaseParse": {},
    }


@pytest.mark.asyncio
async def test_update_bookmark_preserves_empty_and_false_values() -> None:
    seen_payload: dict[str, object] | None = None

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal seen_payload
        assert request.method == "PUT"
        assert request.url.path == "/rest/v1/raindrop/42"
        seen_payload = json.loads(request.content)
        return httpx.Response(200, json={"result": True})

    async with make_client(httpx.MockTransport(handler)) as client:
        await client.update_bookmark(
            42,
            tags=[],
            note="",
            important=False,
            reparse_metadata=True,
        )

    assert seen_payload == {
        "tags": [],
        "note": "",
        "important": False,
        "pleaseParse": {},
    }


@pytest.mark.asyncio
async def test_add_tags_sends_one_bulk_update_with_ids() -> None:
    seen: list[tuple[str, str, object]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append((request.method, request.url.path, json.loads(request.content)))
        return httpx.Response(200, json={"result": True, "modified": 2})

    async with make_client(httpx.MockTransport(handler)) as client:
        result = await client.add_tags(123, [1, 2], ["kamerplant"])

    assert result["modified"] == 2
    assert seen == [
        ("PUT", "/rest/v1/raindrops/123", {"ids": [1, 2], "tags": ["kamerplant"]})
    ]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("bookmark_ids", "tags"),
    # [] tags would clear every tag; no ids would change the whole collection.
    [([1], []), ([], ["kamerplant"])],
)
async def test_add_tags_refuses_empty_ids_or_tags(
    bookmark_ids: list[int],
    tags: list[str],
) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        raise AssertionError("No request should be sent.")

    async with make_client(httpx.MockTransport(handler)) as client:
        with pytest.raises(ValueError, match="must not be empty"):
            await client.add_tags(123, bookmark_ids, tags)


def test_group_tag_additions_groups_by_collection_and_tag_set() -> None:
    groups = group_tag_additions(
        [
            (1, 10, ["b", "a"]),
            (2, 20, ["a", "b"]),
            (3, 10, ["a", "b", "a"]),
            (1, 10, ["a", "b"]),
            (4, 10, ["c"]),
        ]
    )

    assert groups == [
        (10, ["a", "b"], [1, 3]),
        (20, ["a", "b"], [2]),
        (10, ["c"], [4]),
    ]


@pytest.mark.parametrize(
    ("updates", "message"),
    [
        ([], "updates must hold between 1 and 100 items."),
        (
            [(1, 10, ["a"])] * (MAX_BULK_BOOKMARKS + 1),
            "updates must hold between 1 and 100 items.",
        ),
        ([(0, 10, ["a"])], "bookmark_id must be a positive integer."),
        ([(1, 0, ["a"])], "collection_id must be a positive integer or -1 (Unsorted)."),
        (
            [(1, -99, ["a"])],
            "collection_id must be a positive integer or -1 (Unsorted).",
        ),
        ([(1, 10, [])], "Each update needs one or more non-empty tags."),
        ([(1, 10, ["a", " "])], "Each update needs one or more non-empty tags."),
    ],
)
def test_group_tag_additions_rejects_invalid_updates(
    updates: list[tuple[int, int, list[str]]],
    message: str,
) -> None:
    with pytest.raises(ValueError) as exc_info:
        group_tag_additions(updates)

    assert str(exc_info.value) == message



def test_merge_tag_removals_merges_the_tags_of_one_bookmark() -> None:
    assert merge_tag_removals([(1, ["a"]), (2, ["b", "b"]), (1, ["c", "a"])]) == [
        (1, ["a", "c"]),
        (2, ["b"]),
    ]


@pytest.mark.parametrize(
    ("removals", "message"),
    [
        ([], "updates must hold between 1 and 50 items."),
        (
            [(1, ["a"])] * (MAX_TAG_REMOVALS + 1),
            "updates must hold between 1 and 50 items.",
        ),
        ([(0, ["a"])], "bookmark_id must be a positive integer."),
        ([(1, [])], "Each update needs one or more non-empty tags."),
        ([(1, ["a", " "])], "Each update needs one or more non-empty tags."),
    ],
)
def test_merge_tag_removals_rejects_invalid_updates(
    removals: list[tuple[int, list[str]]],
    message: str,
) -> None:
    with pytest.raises(ValueError) as exc_info:
        merge_tag_removals(removals)

    assert str(exc_info.value) == message


OWNED: dict[str, object] = {"access": {"level": 4}}


def collection_chain_handler(
    chain: dict[int, dict[str, object]],
    requests: list[str],
) -> httpx.MockTransport:
    """Answer GET /collection/{id} from chain and acknowledge a PUT."""

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(f"{request.method} {request.url.path}")
        if request.method == "PUT":
            return httpx.Response(200, json={"result": True, "item": {"_id": 7}})
        collection_id = int(request.url.path.rsplit("/", 1)[1])
        return httpx.Response(
            200, json={"result": True, "item": chain[collection_id]}
        )

    return httpx.MockTransport(handler)


@pytest.mark.asyncio
async def test_update_collection_builds_official_payload() -> None:
    seen_payload: dict[str, object] | None = None

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal seen_payload
        if request.method == "GET":
            return httpx.Response(
                200,
                json={"result": True, "item": {"_id": 3, "public": False, **OWNED}},
            )
        assert request.method == "PUT"
        assert request.url.path == "/rest/v1/collection/7"
        seen_payload = json.loads(request.content)
        return httpx.Response(200, json={"result": True, "item": {"_id": 7}})

    async with make_client(httpx.MockTransport(handler)) as client:
        await client.update_collection(
            7,
            title="Recepten",
            cover="https://example.com/icon.png",
            parent_id=3,
        )

    assert seen_payload == {
        "title": "Recepten",
        "cover": ["https://example.com/icon.png"],
        "parent": {"$id": 3},
    }


@pytest.mark.asyncio
async def test_update_collection_checks_the_whole_parent_chain_before_a_move() -> None:
    requests: list[str] = []
    chain: dict[int, dict[str, object]] = {
        3: {"_id": 3, "public": False, "parent": {"$id": 1}, **OWNED},
        1: {"_id": 1, "public": False, **OWNED},
    }

    async with make_client(collection_chain_handler(chain, requests)) as client:
        await client.update_collection(7, parent_id=3)

    assert requests == [
        "GET /rest/v1/collection/3",
        "GET /rest/v1/collection/1",
        "PUT /rest/v1/collection/7",
    ]


@pytest.mark.asyncio
@pytest.mark.parametrize("write", ["create", "update"])
async def test_bookmark_writes_refuse_a_public_or_shared_collection(write: str) -> None:
    requests: list[str] = []
    chain: dict[int, dict[str, object]] = {
        3: {"_id": 3, "public": False, "parent": {"$id": 1}, **OWNED},
        1: {"_id": 1, "public": True, **OWNED},
    }

    async with make_client(collection_chain_handler(chain, requests)) as client:
        with pytest.raises(ValueError) as exc_info:
            if write == "create":
                await client.create_bookmark("https://example.com", collection_id=3)
            else:
                await client.update_bookmark(42, collection_id=3)

    assert str(exc_info.value).startswith(
        "Refused: collection 1 is public, shared or not yours"
    )
    assert requests == ["GET /rest/v1/collection/3", "GET /rest/v1/collection/1"]


@pytest.mark.asyncio
@pytest.mark.parametrize("collection_id", [-1, -99])
async def test_bookmark_writes_to_system_collections_skip_the_check(
    collection_id: int,
) -> None:
    requests: list[str] = []

    async with make_client(collection_chain_handler({}, requests)) as client:
        await client.update_bookmark(42, collection_id=collection_id)

    assert requests == ["PUT /rest/v1/raindrop/42"]


@pytest.mark.asyncio
async def test_create_collection_checks_the_parent_chain_and_sets_it_private() -> None:
    requests: list[str] = []
    payloads: list[object] = []
    chain: dict[int, dict[str, object]] = {
        3: {"_id": 3, "public": False, "parent": {"$id": 1}, **OWNED},
        1: {"_id": 1, "public": False, **OWNED},
    }
    transport = collection_chain_handler(chain, requests)

    def handler(request: httpx.Request) -> httpx.Response:
        if request.method == "POST":
            requests.append(f"POST {request.url.path}")
            payloads.append(json.loads(request.content))
            return httpx.Response(200, json={"result": True, "item": {"_id": 9}})
        return transport.handle_request(request)

    async with make_client(httpx.MockTransport(handler)) as client:
        await client.create_collection(
            "Kamerplanten", parent_id=3, cover="https://example.com/icon.png"
        )
        await client.create_collection("Recepten")

    assert requests == [
        "GET /rest/v1/collection/3",
        "GET /rest/v1/collection/1",
        "POST /rest/v1/collection",
        "POST /rest/v1/collection",
    ]
    assert payloads == [
        {
            "title": "Kamerplanten",
            "cover": ["https://example.com/icon.png"],
            "parent": {"$id": 3},
            "public": False,
        },
        {"title": "Recepten", "public": False},
    ]


@pytest.mark.asyncio
async def test_create_collection_refuses_a_parent_under_a_public_collection() -> None:
    requests: list[str] = []
    chain: dict[int, dict[str, object]] = {
        3: {"_id": 3, "public": False, "parent": {"$id": 1}, **OWNED},
        1: {"_id": 1, "public": True, **OWNED},
    }

    async with make_client(collection_chain_handler(chain, requests)) as client:
        with pytest.raises(ValueError) as exc_info:
            await client.create_collection("Kamerplanten", parent_id=3)

    assert str(exc_info.value).startswith(
        "Refused: collection 1 is public, shared or not yours"
    )
    assert requests == ["GET /rest/v1/collection/3", "GET /rest/v1/collection/1"]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("title", "kwargs", "message"),
    [
        (" ", {}, "Collection title must not be empty."),
        ("Recepten", {"parent_id": 0}, "parent_id must be a positive integer."),
        ("Recepten", {"cover": ""}, "Collection cover must not be empty."),
    ],
)
async def test_create_collection_rejects_invalid_arguments(
    title: str,
    kwargs: dict[str, object],
    message: str,
) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        raise AssertionError("No request should be sent.")

    async with make_client(httpx.MockTransport(handler)) as client:
        with pytest.raises(ValueError) as exc_info:
            await client.create_collection(title, **kwargs)

    assert str(exc_info.value) == message


@pytest.mark.asyncio
async def test_move_bookmarks_checks_the_target_chain_before_one_bulk_update() -> None:
    requests: list[str] = []
    payloads: list[object] = []
    chain: dict[int, dict[str, object]] = {
        3: {"_id": 3, "public": False, "parent": {"$id": 1}, **OWNED},
        1: {"_id": 1, "public": False, **OWNED},
    }
    transport = collection_chain_handler(chain, requests)

    def handler(request: httpx.Request) -> httpx.Response:
        if request.method == "PUT":
            payloads.append(json.loads(request.content))
        return transport.handle_request(request)

    async with make_client(httpx.MockTransport(handler)) as client:
        await client.move_bookmarks(10, [1, 2], 3)
        await client.move_bookmarks(10, [4], -1)

    assert requests == [
        "GET /rest/v1/collection/3",
        "GET /rest/v1/collection/1",
        "PUT /rest/v1/raindrops/10",
        "PUT /rest/v1/raindrops/10",
    ]
    assert payloads == [
        {"ids": [1, 2], "collection": {"$id": 3}},
        {"ids": [4], "collection": {"$id": -1}},
    ]


@pytest.mark.asyncio
async def test_move_bookmarks_refuses_a_target_under_a_shared_collection() -> None:
    requests: list[str] = []
    chain: dict[int, dict[str, object]] = {
        3: {"_id": 3, "public": False, "parent": {"$id": 1}, **OWNED},
        1: {"_id": 1, "public": False, "collaborators": {"$id": 5}, **OWNED},
    }

    async with make_client(collection_chain_handler(chain, requests)) as client:
        with pytest.raises(ValueError) as exc_info:
            await client.move_bookmarks(10, [1], 3)

    assert str(exc_info.value).startswith(
        "Refused: collection 1 is public, shared or not yours"
    )
    assert not any(request.startswith("PUT") for request in requests)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("collection_id", "bookmark_ids", "to_collection_id", "message"),
    [
        (0, [1], 3, "collection_id must be a positive integer or -1 (Unsorted)."),
        (
            10,
            [1],
            -99,
            "to_collection_id must be a positive integer or -1 (Unsorted).",
        ),
        (10, [], 3, "bookmark_ids must hold between 1 and 100 items."),
        (
            10,
            list(range(1, MAX_BULK_BOOKMARKS + 2)),
            3,
            "bookmark_ids must hold between 1 and 100 items.",
        ),
        (10, [0], 3, "bookmark_id must be a positive integer."),
        # The bookmarks would stay in the source, so a repeat would select them again.
        (10, [1], 10, "to_collection_id must differ from collection_id."),
    ],
)
async def test_move_bookmarks_rejects_invalid_arguments(
    collection_id: int,
    bookmark_ids: list[int],
    to_collection_id: int,
    message: str,
) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        raise AssertionError("No request should be sent.")

    async with make_client(httpx.MockTransport(handler)) as client:
        with pytest.raises(ValueError) as exc_info:
            await client.move_bookmarks(collection_id, bookmark_ids, to_collection_id)

    assert str(exc_info.value) == message


@pytest.mark.asyncio
async def test_update_collection_sends_no_reads_without_a_move() -> None:
    requests: list[str] = []

    async with make_client(collection_chain_handler({}, requests)) as client:
        await client.update_collection(7, title="Recepten")

    assert requests == ["PUT /rest/v1/collection/7"]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "ancestor",
    [
        {"_id": 1, "public": True, **OWNED},
        {"_id": 1, "public": False, "collaborators": {"$id": 5}, **OWNED},
        # Member access to someone else's shared collection, without collaborators.
        {"_id": 1, "public": False, "access": {"level": 3}},
        {"_id": 1, "public": False, "access": {"level": 2}},
        {"_id": 1, "public": False, "access": {"level": 1}},
    ],
)
async def test_update_collection_refuses_a_move_under_a_public_shared_or_foreign_chain(
    ancestor: dict[str, object],
) -> None:
    requests: list[str] = []
    chain: dict[int, dict[str, object]] = {
        3: {"_id": 3, "public": False, "parent": {"$id": 1}, **OWNED},
        1: ancestor,
    }

    async with make_client(collection_chain_handler(chain, requests)) as client:
        with pytest.raises(ValueError) as exc_info:
            await client.update_collection(7, parent_id=3)

    assert str(exc_info.value).startswith(
        "Refused: collection 1 is public, shared or not yours"
    )
    assert not any(request.startswith("PUT") for request in requests)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "parent",
    [
        {"_id": 3, **OWNED},
        {"_id": 3, "public": "false", **OWNED},
        {"_id": 3, "public": False},
        {"_id": 3, "public": False, "access": {"level": "4"}},
        {"_id": 3, "public": False, "parent": "1", **OWNED},
        {"_id": 3, "public": False, "parent": {"$id": 3}, **OWNED},
    ],
)
async def test_update_collection_stops_a_move_on_an_unexpected_chain(
    parent: dict[str, object],
) -> None:
    requests: list[str] = []

    async with make_client(collection_chain_handler({3: parent}, requests)) as client:
        with pytest.raises(RaindropAPIError):
            await client.update_collection(7, parent_id=3)

    assert not any(request.startswith("PUT") for request in requests)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("collection_id", "kwargs", "message"),
    [
        (7, {}, "At least one collection field must be provided."),
        (0, {"title": "Recepten"}, "collection_id must be a positive integer."),
        (-1, {"title": "Recepten"}, "collection_id must be a positive integer."),
        (7, {"parent_id": 0}, "parent_id must be a positive integer."),
        (7, {"title": "  "}, "Collection title must not be empty."),
        (7, {"cover": ""}, "Collection cover must not be empty."),
    ],
)
async def test_update_collection_rejects_invalid_arguments(
    collection_id: int,
    kwargs: dict[str, object],
    message: str,
) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        raise AssertionError("No request should be sent.")

    async with make_client(httpx.MockTransport(handler)) as client:
        with pytest.raises(ValueError) as exc_info:
            await client.update_collection(collection_id, **kwargs)

    assert str(exc_info.value) == message


@pytest.mark.asyncio
async def test_api_errors_do_not_expose_token_or_response_body() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            401,
            json={"error": f"Authorization was Bearer {TEST_TOKEN}"},
        )

    async with make_client(httpx.MockTransport(handler)) as client:
        with pytest.raises(RaindropAPIError) as exc_info:
            await client.get_bookmark(42)

    error_text = str(exc_info.value)
    assert TEST_TOKEN not in error_text
    assert "Authorization was" not in error_text
    assert error_text == "Raindrop.io API request failed with status 401."


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("answer", "rejected"),
    [
        (400, True),
        (429, True),
        ({"result": False}, True),
        # The request may have gone through before these.
        (500, False),
        (503, False),
        (httpx.ReadTimeout, False),
    ],
)
async def test_api_errors_say_whether_raindrop_refused_the_request(
    answer: object,
    rejected: bool,
) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if isinstance(answer, type):
            raise answer("timed out", request=request)
        if isinstance(answer, int):
            return httpx.Response(answer)
        return httpx.Response(200, json=answer)

    async with make_client(httpx.MockTransport(handler)) as client:
        with pytest.raises(RaindropAPIError) as exc_info:
            await client.add_tags(123, [1], ["kamerplant"])

    assert exc_info.value.rejected is rejected


@pytest.mark.asyncio
async def test_update_requires_at_least_one_field() -> None:
    async with make_client(
        httpx.MockTransport(lambda request: httpx.Response(200))
    ) as client:
        with pytest.raises(ValueError, match="At least one"):
            await client.update_bookmark(42)

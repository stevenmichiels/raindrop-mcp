# Tool behavior

This document records the Raindrop.io-specific details behind the MCP tools.
The [README](../README.md) keeps only the behavior needed for everyday use.

## Collections and tags

- Collection ID `0` targets all bookmarks.
- `list_collections` joins `GET /collections` (root collections) and, by default,
  `GET /collections/childrens`. The latter also returns the root collections, so
  the tool skips those to list each collection once.
- `list_tags` defaults to all collections (`collection_id=0`). Pass a collection
  ID to scope the API request; child collections are not fetched separately.
- Tag results contain `items: [{"tag": "api", "count": 100}]`. The top-level
  `count` is the number of tags, not the number of bookmarks.

## Search and responses

- Search pages are zero-indexed, default to 20 items, and allow at most 50.
- `count` is the number of items on the page. `total` is the `count` field of
  `GET /raindrops/{id}`, which the developer docs do not describe but the live API
  sends, or `null` when it is missing. `has_more` compares the page with `total`, or
  without one says whether the page is full.
- `include_excerpt` adds each bookmark's `excerpt`, cut to 300 characters, from the
  same response; Raindrop.io allows 10,000.
- The `search_bookmarks` description lists the query operators of
  [Raindrop.io's filters page](https://help.raindrop.io/filters), such as `#tag`,
  `-#tag`, `notag:true`, `type:` and `match:OR`, because agents do not know them.
  Several operators must all match unless `match:OR` is added.
- An omitted `important` field is returned as `false`; explicit non-boolean
  values fail response validation.
- Heavy API metadata such as media, cache data, and highlights is omitted from
  MCP responses.

## Writes

- Create and update map `collection_id` to Raindrop.io's
  `{"collection": {"$id": ...}}` request shape.
- `update_bookmark` returns `id`, `updated`, and `updated_fields` instead of the
  full Raindrop.io response.
- `parse_metadata` and `reparse_metadata` map to the official `pleaseParse: {}`
  request field.
- `update_collection` sends `PUT /collection/{id}` with only `title`, `cover` and
  `parent_id`. It leaves out `public` and the display fields `view`, `sort` and
  `expanded`.
- Raindrop.io includes nested collections in a public page and in a shared
  collection, so a move can expose a collection's bookmarks without touching its
  own `public` field. Before the `PUT`, `update_collection` reads the new parent
  and every collection above it with `GET /collection/{id}`, and refuses the move
  if any of them is public (`public: true`), shared (has `collaborators`), or not
  owned by this account (`access.level` other than 4; levels 2 and 3 are members
  of someone else's shared collection). A response without a boolean `public` or
  an integer `access.level` also stops the move.
- `create_bookmark` and `update_bookmark` make the same check on a supplied
  `collection_id`, starting at that collection, so no tool puts a bookmark in a
  public or shared collection or in someone else's. Unsorted (`-1`) and Trash
  (`-99`) are the account's own system collections and skip the check. Adding to
  a public or shared collection on purpose is done in the Raindrop.io app.
- A collection's `cover` is a list holding one URL in the API, so the tool sends the
  URL as `["<url>"]`. The documented API has no way to clear a cover; the tool needs
  a URL to an image, which `search_collection_icons` can find.
- `search_collection_icons` sends `GET /collections/covers/{text}`, with the text
  percent-encoded in the path. Raindrop.io answers with icons grouped by source,
  each with a PNG and sometimes an SVG URL; the tool returns the first 20 PNG URLs
  with their source, and skips an icon without one.
- `parent_id` maps to `{"parent": {"$id": ...}}`. The API documents no value that
  moves a collection back to the root, so the tool does not offer it.
- `update_collection` returns `id`, `updated`, and `updated_fields` like
  `update_bookmark`.
- `create_collection` sends `POST /collection` with `title`, an optional `cover` and
  `parent`, and always `public: false`, because the docs state no default for
  `public`. A `parent_id` goes through the same check as a move, and the tool
  returns `id`, `title` and `parent_id` without reading the collection back.
- The docs do not say where a new root collection shows in the app, whose sidebar
  orders collections in the user's `groups`. In a live check it showed right away, in
  the user's existing group.

## Adding tags in bulk

- `update_bookmark`'s `tags` replaces the bookmark's tag list; `add_tags_to_bookmarks`
  adds tags and keeps the others.
- It takes up to 100 updates of `bookmark_id`, `collection_id` and `tags`, groups them
  by collection and tag set, and sends one `PUT /raindrops/{collection_id}` per group
  with `{"ids": [...], "tags": [...]}`. Raindrop.io's bulk update appends `tags`.
- The bulk update does not support collection `0`, so each update names the
  bookmark's own collection. Unsorted (`-1`) is allowed, Trash (`-99`) is not.
- Every request carries non-empty `ids` and `tags`: an empty `tags` list removes
  every tag, and the documented API does not say what a request without `ids` changes.
- Requests run one after the other and stop at the first failure. Each group ends up
  in one of three lists:
  - `applied`: the response's `modified` count equals the number of bookmarks sent.
  - `unconfirmed`: `modified` is lower or missing, or the request failed with a
    timeout, another network error or a 5xx, after which it may still have gone
    through. The docs do not define `modified`. Against the live API it counted the
    bookmarks sent that are in that collection, including those that already had the
    tags, and 0 for bookmarks named with the wrong collection, which kept their tags.
    The agent checks unconfirmed bookmarks with `get_bookmark` before sending them
    again: a search in the given collection would miss a bookmark whose
    `collection_id` was wrong.
  - `not_applied`: refused with a 4xx or `result: false`, or not sent after a
    failure. These can be sent again.
- When the first request is refused, nothing changed and the tool returns the error.
  The documented limit is 120 requests a minute, so a 429 can follow on large
  back-to-back calls.
- The tool adds tags only and moves no bookmark, so it makes no collection check.

## Removing tags

- The REST API has no bulk update that removes some tags: in
  `PUT /raindrops/{collectionId}`, `tags` appends, and an empty list removes every tag
  of the bookmarks selected. `DELETE /tags/{collectionId}` removes a tag from every
  bookmark, or from every bookmark of one collection, not from a selection.
  Raindrop.io's own MCP server, in beta, has `remove_tags` in `update_bookmarks` for
  selected bookmark IDs
  ([developer-site#24](https://github.com/raindropio/developer-site/issues/24)). Its
  developer docs call that server Pro-only; its help page gives free accounts a
  limited version without text and semantic search. Whether `remove_tags` works on a
  free account is not verified.
- `remove_tags_from_bookmarks` therefore takes up to 50 updates of `bookmark_id`
  and `tags`, merges those of one bookmark, and handles one bookmark at a time:
  `GET /raindrop/{id}`, then `PUT /raindrop/{id}` with its tags minus the removed
  ones, in their order. A bookmark without any of the tags gets no `PUT`. Tags
  match exactly, as the bookmark holds them.
- The read keeps tags the agent did not see, such as one added since its search.
  Another tag write to the bookmark between the read and the write would be lost,
  such as a second removal, `add_tags_to_bookmarks` or `update_bookmark` with
  `tags`. These three tools hold a lock per bookmark ID: the removal from its read
  to the end of its write, the others for their request. `add_tags_to_bookmarks`
  takes the locks of a group's bookmarks in ID order, so no two calls deadlock. That
  covers this server's own calls: it runs as one stdio process.
  A change made elsewhere between the read and the write, as in the app, is still
  overwritten: the documented API has no conditional update. Reading from search
  results instead would save requests, but use a snapshot that can be older.
- Two requests a bookmark make 50 bookmarks 100 requests, within the documented
  120 a minute; calls in quick succession share that limit and can get a 429.
  3,193 bookmarks that all need the change take 6,386 requests, at least 53 minutes.
- `removed` lists the bookmarks whose `PUT` answer holds the updated bookmark
  without the removed tags and with all the tags kept, and `unchanged` those without
  the tags. A `PUT` that succeeds but whose answer still shows a removed tag, lacks
  a kept one or has no tag list puts the bookmark in `unconfirmed`, and the tool
  goes on.
- Against the live API (2026-12-09): the `PUT /raindrop/{id}` answer held the updated
  bookmark with its tags, so removals came back `removed`; `tags: []` cleared a
  bookmark's last tag; a bookmark without the tags got no write, its `lastUpdate`
  stayed at `created`; and a repeated call returned every bookmark as `unchanged`.
- It stops at the first failure. `unconfirmed` then also gets the bookmark whose
  `PUT` failed with a timeout, another network error or a 5xx, and `not_applied` the
  updates of the bookmark that was refused or whose read failed and of those not
  reached. Both `unconfirmed` and `not_applied` can be sent again: the tool reads
  each bookmark first, so a removal that went through comes back as `unchanged`.
  When the first bookmark fails before its `PUT` could have gone through, the tool
  returns the error.
- It changes only tags and moves no bookmark, so it makes no collection check.

## Moving bookmarks in bulk

- `move_bookmarks` sends one `PUT /raindrops/{collection_id}` with
  `{"ids": [...], "collection": {"$id": to_collection_id}}` for up to 100 bookmarks of
  one collection. Bookmarks from several collections take one call per collection.
- Both sides must be a positive collection ID or Unsorted (`-1`): the bulk update does
  not support `0`, and a move to Trash would delete in bulk. The two must differ: a
  move within one collection would leave the bookmarks in the source, where a
  repeat would select them again.
- Before the request it checks the target and every collection above it, as
  `update_collection` does for a move, so no bookmark ends up in a public or shared
  collection or in someone else's.
- `confirmed` is true when the response's `modified` count equals the number of
  bookmarks sent. Against the live API, a move that named the wrong source collection
  reported 0 and moved nothing. Otherwise the agent checks them with `get_bookmark`.
  Sending a move again is harmless: a bookmark already moved is no longer in the
  source collection.

## Transport

Running `uv run --env-file .env raindrop-mcp` directly starts the stdio server
and waits for an MCP host. Application output must not be written to stdout,
because stdout carries MCP protocol messages.

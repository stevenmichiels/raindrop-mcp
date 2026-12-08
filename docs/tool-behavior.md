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

## Transport

Running `uv run --env-file .env raindrop-mcp` directly starts the stdio server
and waits for an MCP host. Application output must not be written to stdout,
because stdout carries MCP protocol messages.

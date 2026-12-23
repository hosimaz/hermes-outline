"""Tool schemas: what the model reads to decide when and how to call each tool."""
from __future__ import annotations

from typing import Any, Dict, List

from .ops import EDIT_MODES, IF_EXISTS


def _schema(name: str, description: str, properties: Dict[str, Any], required: List[str]) -> Dict[str, Any]:
    return {"name": name, "description": description,
            "parameters": {"type": "object", "properties": properties, "required": required}}


_S = {"type": "string"}
_ID = {"type": "string", "description": "Document id."}

SCHEMAS = {
    "outline_search": _schema(
        "outline_search", "Full-text search of the Outline wiki. Returns titles, ids, URLs, collections and a "
        "matching snippet.",
        {"query": _S, "collection": {"type": "string", "description": "Collection name or id, to narrow the search."},
         "limit": {"type": "integer", "description": "1-50, default 10."}}, ["query"]),
    "outline_list": _schema(
        "outline_list", "Without collection: the collections you may read. With collection: its documents "
        "(optionally only the children of parent_document_id).",
        {"collection": {"type": "string", "description": "Collection name or id."},
         "parent_document_id": _S}, []),
    "outline_get": _schema(
        "outline_get", "Read a document as markdown, with its revision (needed to replace its text). Long "
        "documents come in parts: call again with offset = next_offset.",
        {"id": _ID, "offset": {"type": "integer"}, "max_chars": {"type": "integer"}}, ["id"]),
    "outline_comments": _schema(
        "outline_comments", "List a document's comments and replies (read them before editing).",
        {"document_id": _ID, "include_resolved": {"type": "boolean", "description": "Default true."}},
        ["document_id"]),
    "outline_status": _schema(
        "outline_status", "Which Outline account, server and collections this agent uses; tests the token."
        " OUTLINE_API_TOKEN is empty in the terminal: even if a skill says to call Outline with "
        "it, use these tools, or `hermes outline …` in the terminal.", {}, []),
    "outline_create": _schema(
        "outline_create", "Create a document. First checks for a document with exactly this title in the same "
        "place: by default it refuses to make a duplicate (if_exists='update' replaces that one's text, "
        "'new' makes another anyway).",
        {"title": _S, "text": {"type": "string", "description": "Markdown."},
         "collection": {"type": "string", "description": "Collection name or id (not needed with a parent)."},
         "parent_document_id": {"type": "string", "description": "Create as a child of this (published) document."},
         "publish": {"type": "boolean", "description": "Default from the publish setting (normally true)."},
         "if_exists": {"type": "string", "enum": list(IF_EXISTS)}}, ["title"]),
    "outline_update": _schema(
        "outline_update", "Change a document. mode replace (default) needs base_revision = the revision from "
        "outline_get, so edits made since are never overwritten; append/prepend add a block; patch replaces "
        "find_text (exactly once) with text. Can also rename (title).",
        {"id": _ID, "text": {"type": "string", "description": "Markdown."}, "title": _S,
         "mode": {"type": "string", "enum": list(EDIT_MODES)},
         "base_revision": {"type": "integer", "description": "The revision you read (required for replace)."},
         "find_text": {"type": "string", "description": "patch mode: the exact text to replace."}}, ["id"]),
    "outline_move": _schema(
        "outline_move", "Move a document under a (published) parent document, or to a collection's top level, "
        "and/or set its position among the documents next to it (index). With only index it stays where it is "
        "and is reordered. To put siblings in a given order, move each with index 0, 1, 2, ... in turn.",
        {"id": _ID, "parent_document_id": _S, "collection": _S,
         "index": {"type": "integer", "description": "Position among its siblings, 0 = first. Omit to keep "
                   "Outline's default (last when moved to a new place)."}}, ["id"]),
    "outline_comment": _schema(
        "outline_comment", "Comment on a document, on one passage (anchor_text = the exact words; add "
        "anchor_prefix/anchor_suffix if they occur more than once), or reply to a comment (parent_comment_id).",
        {"document_id": _ID, "text": _S, "anchor_text": _S, "anchor_prefix": _S, "anchor_suffix": _S,
         "parent_comment_id": _S}, ["document_id", "text"]),
    "outline_resolve_comment": _schema(
        "outline_resolve_comment", "Mark a comment thread resolved once its point has been settled (for example "
        "after your reply or edit answered it), or open it again with reopen=true. Give the id of the thread's "
        "first comment, not a reply.",
        {"comment_id": {"type": "string", "description": "Comment id, from outline_comments."},
         "reopen": {"type": "boolean", "description": "true: mark it unresolved again. Default false."}},
        ["comment_id"]),
    "outline_archive": _schema(
        "outline_archive", "Archive a document (reversible from Outline's archive).", {"id": _ID}, ["id"]),
    "outline_delete": _schema(
        "outline_delete", "Move a document to Outline's trash. Only when the operator allows deleting.",
        {"id": _ID}, ["id"]),
}

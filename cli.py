"""``outline-cli``: the Outline account of the active Hermes profile, from a shell.

For the agent's terminal and the coding sub-agents it starts (Claude Code,
Codex, …). The account is the one ``$HERMES_HOME`` belongs to; the token is
read from that profile's settings and never appears on a command line, in
output or in errors. Document text goes in and out through files or stdin.

Exit codes: 0 ok · 1 Outline/API error · 2 usage · 3 the document changed since
you read it · 4 not allowed by this agent's settings · 5 not configured.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any, List, Optional

from . import account
from .client import VERSION, OutlineError
from .ops import EDIT_MODES, IF_EXISTS, ConflictError, Outline, PolicyError

EXIT_ERROR, EXIT_USAGE, EXIT_CONFLICT, EXIT_POLICY, EXIT_CONFIG = 1, 2, 3, 4, 5


def _emit(data: Any) -> None:
    sys.stdout.write(json.dumps(data, ensure_ascii=False, indent=2) + "\n")


def _read_input(path: str) -> str:
    """Text from a file, or from stdin with '-'. Never read stdin implicitly: an
    empty, non-interactive stdin must not turn into an empty document."""
    if path == "-":
        return sys.stdin.read()
    return Path(path).expanduser().read_text(encoding="utf-8")


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="outline-cli",
        description="Outline for this Hermes profile (the account of $HERMES_HOME).",
        epilog="Exit codes: 0 ok, 1 error, 2 usage, 3 changed since read, 4 not allowed, 5 not configured.",
    )
    sub = p.add_subparsers(dest="cmd", required=True)

    s = sub.add_parser("status", help="which account, server and collections; tests the token")
    s.add_argument("--json", action="store_true")
    sub.add_parser("collections", help="collections this agent may read")
    sub.add_parser("version")

    s = sub.add_parser("search", help="full-text search")
    s.add_argument("query")
    s.add_argument("--collection")
    s.add_argument("--limit", type=int, default=10)

    s = sub.add_parser("list", help="documents in a collection")
    s.add_argument("--collection", required=True)
    s.add_argument("--parent", help="only children of this document")

    s = sub.add_parser("get", help="a document's markdown (to stdout, or --out FILE)")
    s.add_argument("id")
    s.add_argument("--out", help="write the markdown here and print the document's details as JSON")
    s.add_argument("--json", action="store_true", help="print details and text as JSON")

    s = sub.add_parser("create", help="create a document (refuses a duplicate title by default)")
    s.add_argument("--title", required=True)
    s.add_argument("--collection")
    s.add_argument("--parent", help="create as a child of this published document")
    s.add_argument("--file", help="markdown file ('-' = stdin); without it the document starts empty")
    s.add_argument("--draft", action="store_true", help="do not publish")
    s.add_argument("--if-exists", choices=IF_EXISTS, default="error")

    s = sub.add_parser("update", help="change a document")
    s.add_argument("id")
    s.add_argument("--file", help="markdown file ('-' = stdin)")
    s.add_argument("--title", help="new title")
    s.add_argument("--mode", choices=EDIT_MODES, default="replace")
    s.add_argument("--revision", type=int, help="the revision you read (required to replace the text)")
    s.add_argument("--find", help="patch mode: the exact text to replace")
    s.add_argument("--find-file", help="patch mode: read the text to replace from a file")
    s.add_argument("--force", action="store_true", help="replace without a revision check (overwrites others' edits)")

    s = sub.add_parser("move", help="move a document")
    s.add_argument("id")
    g = s.add_mutually_exclusive_group(required=True)
    g.add_argument("--parent")
    g.add_argument("--collection")

    s = sub.add_parser("comments", help="a document's comments")
    s.add_argument("id")
    s.add_argument("--open", action="store_true", help="only unresolved comments")

    s = sub.add_parser("comment", help="comment on a document or one passage of it")
    s.add_argument("id")
    g = s.add_mutually_exclusive_group(required=True)
    g.add_argument("--text", help="comment text")
    g.add_argument("--file", help="read the comment text from a file ('-' = stdin)")
    s.add_argument("--anchor", help="the exact passage to attach the comment to")
    s.add_argument("--anchor-prefix")
    s.add_argument("--anchor-suffix")
    s.add_argument("--reply-to", help="parent comment id")

    s = sub.add_parser("archive", help="archive a document")
    s.add_argument("id")
    s = sub.add_parser("delete", help="move a document to the trash (only if allowed)")
    s.add_argument("id")
    return p


def run(argv: Optional[List[str]] = None) -> int:
    args = build_parser().parse_args(argv)
    if args.cmd == "version":
        print(VERSION)
        return 0
    try:
        o = Outline(account.require(), via="cli")
        return _dispatch(o, args)
    except account.ConfigError as exc:
        print(f"outline-cli: {exc}", file=sys.stderr)
        return EXIT_CONFIG
    except PolicyError as exc:
        print(f"outline-cli: not allowed: {exc}", file=sys.stderr)
        return EXIT_POLICY
    except ConflictError as exc:
        print(f"outline-cli: {exc}", file=sys.stderr)
        return EXIT_CONFLICT
    except OutlineError as exc:
        print(f"outline-cli: {exc}", file=sys.stderr)
        return EXIT_ERROR
    except OSError as exc:
        print(f"outline-cli: {exc}", file=sys.stderr)
        return EXIT_ERROR


def _dispatch(o: Outline, a: argparse.Namespace) -> int:
    if a.cmd == "status":
        st = o.status()
        if a.json:
            _emit(st)
        else:
            for k, v in st.items():
                print(f"{k + ':':22} {v}")
    elif a.cmd == "collections":
        _emit(o.list_collections())
    elif a.cmd == "search":
        _emit(o.search(a.query, a.collection or "", a.limit))
    elif a.cmd == "list":
        _emit(o.list_documents(a.collection, a.parent or ""))
    elif a.cmd == "get":
        doc = _get_all(o, a.id)
        text = doc.pop("text")
        if a.out:
            Path(a.out).expanduser().write_text(text, encoding="utf-8")
            _emit({**doc, "file": str(Path(a.out).expanduser())})
        elif a.json:
            _emit({**doc, "text": text})
        else:
            sys.stdout.write(text if text.endswith("\n") else text + "\n")
            print(f"# {doc['title']} -- id {doc['id']} -- revision {doc['revision']}", file=sys.stderr)
    elif a.cmd == "create":
        text = _read_input(a.file) if a.file else ""
        _emit(o.create(a.title, text, a.collection or "", a.parent or "", False if a.draft else None, a.if_exists))
    elif a.cmd == "update":
        text = _read_input(a.file) if a.file else None
        if text is None and a.title is None:
            print("outline-cli: nothing to update: give --file PATH ('-' for stdin) and/or --title", file=sys.stderr)
            return EXIT_USAGE
        find = a.find or (Path(a.find_file).expanduser().read_text(encoding="utf-8") if a.find_file else "")
        _emit(o.update(a.id, text, a.title, a.mode, a.revision, find, a.force))
    elif a.cmd == "move":
        _emit(o.move(a.id, a.collection or "", a.parent or ""))
    elif a.cmd == "comments":
        _emit(o.comments(a.id, include_resolved=not a.open))
    elif a.cmd == "comment":
        text = a.text if a.text is not None else _read_input(a.file)
        _emit(o.comment(a.id, text, a.anchor or "", a.anchor_prefix or "", a.anchor_suffix or "", a.reply_to or ""))
    elif a.cmd == "archive":
        _emit(o.archive(a.id))
    elif a.cmd == "delete":
        _emit(o.delete(a.id))
    return 0


def _get_all(o: Outline, doc_id: str) -> dict:
    """The whole document (the CLI writes to files, so no size cap applies)."""
    first = o.get(doc_id)
    parts = [first["text"]]
    nxt = first.get("next_offset")
    while nxt is not None:
        page = o.get(doc_id, offset=nxt)
        if page["revision"] != first["revision"]:
            raise ConflictError("the document changed while it was being read; try again")
        parts.append(page["text"])
        nxt = page.get("next_offset")
    doc = {k: v for k, v in first.items() if k not in ("offset", "next_offset")}
    doc["text"] = "".join(parts)
    return doc


def main() -> None:
    sys.exit(run())

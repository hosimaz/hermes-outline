"""``hermes outline …``: this profile's Outline account, from a shell.

For the operator (``setup``, ``status``) and for the agent's terminal and the
coding sub-agents it starts (Claude Code, Codex, …). It runs inside Hermes, so
the account is the one of the profile it runs under (``hermes -p <profile>
outline …``, or the profile whose terminal runs it), read the same way as the
tools read it. The key never appears on a command line, in output or in errors.
Document text goes in and out through files or stdin.

Exit codes: 0 ok · 1 Outline/API error · 2 usage · 3 the document changed since
you read it · 4 not allowed by this agent's settings · 5 not configured.
"""
from __future__ import annotations

import argparse
import getpass
import json
import shutil
import sys
from pathlib import Path
from typing import Any, List, Optional

from . import account
from .client import VERSION, OutlineError
from .ops import EDIT_MODES, IF_EXISTS, ConflictError, Outline, PolicyError

EXIT_ERROR, EXIT_USAGE, EXIT_CONFLICT, EXIT_POLICY, EXIT_CONFIG = 1, 2, 3, 4, 5
PLUGIN_DIR = Path(__file__).resolve().parent
SUBAGENT_SKILL_DIR = PLUGIN_DIR / "subagent-skills" / "outline"
SUBAGENT_SKILL_NAME = "outline-docs"
_MARKER = "source: hermes-outline"


def _emit(data: Any) -> None:
    sys.stdout.write(json.dumps(data, ensure_ascii=False, indent=2) + "\n")


def _read_input(path: str) -> str:
    """Text from a file, or from stdin with '-'. Never read stdin implicitly: an
    empty, non-interactive stdin must not turn into an empty document."""
    if path == "-":
        return sys.stdin.read()
    return Path(path).expanduser().read_text(encoding="utf-8")


def build_parser(p: Optional[argparse.ArgumentParser] = None) -> argparse.ArgumentParser:
    """The ``hermes outline`` command tree (on ``p``, or a standalone parser for tests)."""
    p = p or argparse.ArgumentParser(prog="hermes outline")
    p.description = "Outline for this Hermes profile. Use `hermes -p <profile> outline …` for another profile."
    p.epilog = "Exit codes: 0 ok, 1 error, 2 usage, 3 changed since read, 4 not allowed, 5 not configured."
    sub = p.add_subparsers(dest="outline_command")

    sub.add_parser("setup", help="configure this profile's Outline account (asks for the URL, key and collections)")
    s = sub.add_parser("install-subagent-skill",
                       help="copy the sub-agent skill (these commands) for Claude Code / Codex")
    s.add_argument("--dest", action="append", help="skills folder (repeatable; default ~/.claude/skills)")
    s.add_argument("--force", action="store_true",
                   help="replace an outline-docs skill this plugin did not install")

    s = sub.add_parser("status", help="which account, server and collections; tests the key")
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
    g = s.add_mutually_exclusive_group()
    g.add_argument("--parent")
    g.add_argument("--collection")
    s.add_argument("--index", type=int, help="position among its siblings, 0 = first (alone: reorder in place)")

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

    s = sub.add_parser("resolve", help="mark a comment thread resolved (or --reopen it)")
    s.add_argument("comment_id")
    s.add_argument("--reopen", action="store_true", help="mark it unresolved again")

    s = sub.add_parser("archive", help="archive a document")
    s.add_argument("id")
    s = sub.add_parser("delete", help="move a document to the trash (only if allowed)")
    s.add_argument("id")
    return p


def run_args(args: argparse.Namespace) -> int:
    cmd = getattr(args, "outline_command", None) or "status"
    args.cmd = cmd
    if not hasattr(args, "json"):
        args.json = False
    if cmd == "version":
        print(VERSION)
        return 0
    if cmd == "setup":
        return cmd_setup()
    if cmd == "install-subagent-skill":
        dests = [Path(d) for d in (args.dest or [str(Path.home() / ".claude" / "skills")])]
        return cmd_install_subagent_skill(dests, force=args.force)
    try:
        o = Outline(account.require(), via="cli")
        return _dispatch(o, args)
    except account.ConfigError as exc:
        print(f"hermes outline: {exc}", file=sys.stderr)
        return EXIT_CONFIG
    except PolicyError as exc:
        print(f"hermes outline: not allowed: {exc}", file=sys.stderr)
        return EXIT_POLICY
    except ConflictError as exc:
        print(f"hermes outline: {exc}", file=sys.stderr)
        return EXIT_CONFLICT
    except OutlineError as exc:
        print(f"hermes outline: {exc}", file=sys.stderr)
        return EXIT_ERROR
    except OSError as exc:
        print(f"hermes outline: {exc}", file=sys.stderr)
        return EXIT_ERROR


def run(argv: Optional[List[str]] = None) -> int:
    """Parse and run (tests)."""
    return run_args(build_parser().parse_args(argv))


def handle(args: argparse.Namespace) -> None:
    """``hermes outline`` entry point. Hermes ignores a command's return value, so exit with it."""
    rc = run_args(args)
    if rc:
        sys.exit(rc)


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
            print("hermes outline: nothing to update: give --file PATH ('-' for stdin) and/or --title", file=sys.stderr)
            return EXIT_USAGE
        find = a.find or (Path(a.find_file).expanduser().read_text(encoding="utf-8") if a.find_file else "")
        _emit(o.update(a.id, text, a.title, a.mode, a.revision, find, a.force))
    elif a.cmd == "move":
        _emit(o.move(a.id, a.collection or "", a.parent or "", a.index))
    elif a.cmd == "comments":
        _emit(o.comments(a.id, include_resolved=not a.open))
    elif a.cmd == "comment":
        text = a.text if a.text is not None else _read_input(a.file)
        _emit(o.comment(a.id, text, a.anchor or "", a.anchor_prefix or "", a.anchor_suffix or "", a.reply_to or ""))
    elif a.cmd == "resolve":
        _emit(o.resolve_comment(a.comment_id, a.reopen))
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


# --------------------------------------------------------------------------- #
# setup
# --------------------------------------------------------------------------- #
def _save_secret(name: str, value: str) -> bool:
    """Store a secret in the active profile's .env with Hermes' own writer."""
    try:
        from hermes_cli.config import save_env_value
    except Exception:
        return False
    try:
        save_env_value(name, value)
        return True
    except Exception as exc:
        print(f"could not save {name}: {exc}", file=sys.stderr)
        return False


def cmd_setup() -> int:
    ctx = account._CTX
    if ctx is None or not callable(getattr(ctx, "set_config", None)):
        print("hermes outline setup must run inside Hermes (`hermes [-p <profile>] outline setup`).", file=sys.stderr)
        return EXIT_CONFIG
    print(f"Outline account for the Hermes profile '{account.profile_name()}'")
    print("Use an Outline user made for this agent, and an API key of that user")
    print("(Outline: Settings -> API & Apps -> New API key).\n")
    url = input("Outline URL (e.g. https://docs.example.com): ").strip().rstrip("/")
    if not url.startswith(("https://", "http://")):
        print("The URL must start with https://", file=sys.stderr)
        return EXIT_USAGE
    key = getpass.getpass("API key (input hidden; empty keeps the current one): ").strip()
    collections = input("Collections the agent may use (comma-separated names; empty = all it can see): ").strip()
    ctx.set_config("url", url)
    ctx.set_config("collections", collections)
    if key and not _save_secret(account.SECRET_ENV, key):
        print(f"\nSet {account.SECRET_ENV} in this profile's .env yourself (or in the Desktop app's plugin "
              "settings); it was not saved.", file=sys.stderr)
        return EXIT_CONFIG
    if not key and not account.get_secret(account.SECRET_ENV):
        print(f"No API key yet: set {account.SECRET_ENV} before using the plugin.", file=sys.stderr)
        return EXIT_CONFIG
    print("\nSaved: settings in plugins.entries.outline.settings, the key as OUTLINE_API_TOKEN in this profile's "
          ".env. Deleting stays off until you turn it on:")
    print("  hermes config set plugins.entries.outline.settings.allow_delete true")
    print("Testing...\n")
    return run(["status"])


def cmd_install_subagent_skill(dests: List[Path], force: bool = False) -> int:
    for dest in dests:
        target = dest.expanduser() / SUBAGENT_SKILL_NAME
        if target.exists():
            skill = target / "SKILL.md"
            ours = skill.exists() and _MARKER in skill.read_text(encoding="utf-8", errors="replace")
            if not ours and not force:
                print(f"{target} exists and was not installed by this plugin; leaving it alone "
                      "(re-run with --force to replace it)", file=sys.stderr)
                return EXIT_ERROR
            shutil.rmtree(target)
        shutil.copytree(SUBAGENT_SKILL_DIR, target)
        print(f"installed {target}")
    return 0

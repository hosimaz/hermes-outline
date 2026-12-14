"""Outline operations with the plugin's rules applied. Shared by the tools and the CLI.

Rules:

* **Collection allowlist.** the ``collections`` setting (names or ids) limits what
  may be read; ``write_collections`` (default: the same list) what may
  be changed. A name that matches no collection fails closed. Operations on a
  document by id first look up its collection.
* **No lost edits.** Replacing or patching a document needs the revision you
  read; if the document changed since, the update is refused (checked here and,
  on Outline versions that support it, by the server through ``lastRevision``).
* **No duplicates.** ``create`` first looks for a document with exactly that
  title under the same parent (a listing, not ranked search) and by default
  refuses to make a second one.
* **Writes are logged** (JSON lines, per profile) with the profile and session that asked.
* Delete is off unless the ``allow_delete`` setting is on; it moves to the trash,
  never permanently. Public share links are not offered at all.
"""
from __future__ import annotations

import contextvars
import datetime as _dt
import json
import os
from typing import Any, Dict, Iterable, List, Optional

from . import env_scrub
from .account import SECRET_ENV, Account, ConfigError, profile_name
from .client import OutlineClient, OutlineError

EDIT_MODES = ("replace", "append", "prepend", "patch")
_PROBE_ID = "00000000-0000-4000-8000-000000000000"
_DUP_SCAN_MAX = 50_000
_EDIT_MODE_SUPPORT: Dict[str, bool] = {}  # server URL -> understands editMode
IF_EXISTS = ("error", "update", "new")


class PolicyError(Exception):
    """The plugin's settings do not allow this. Safe to show."""


class ConflictError(Exception):
    """The document changed since it was read."""


def _now() -> str:
    return _dt.datetime.now(_dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


_SESSION: contextvars.ContextVar[str] = contextvars.ContextVar("outline_session", default="")


def set_session(session_id: str) -> contextvars.Token:
    """The Hermes session a tool call belongs to (tool handlers receive it as ``session_id``)."""
    return _SESSION.set(session_id or "")


def requester() -> Dict[str, str]:
    """Who asked: the profile and the Hermes session (its transcript names the person).

    From a shell (``hermes outline …`` run by the agent or a sub-agent) Hermes also exports
    the session's platform and user to the environment; those are recorded too."""
    out: Dict[str, str] = {"profile": profile_name()}
    session = _SESSION.get()
    if session:
        out["session"] = session
    for name in ("HERMES_SESSION_PLATFORM", "HERMES_SESSION_USER_NAME", "HERMES_SESSION_USER_ID",
                 "HERMES_SESSION_CHAT_ID", "HERMES_SESSION_ID"):
        value = os.environ.get(name, "")
        if value:
            out[name.replace("HERMES_SESSION_", "").lower() or "session"] = value
    return out


class Outline:
    def __init__(self, acct: Account, client: Optional[OutlineClient] = None, *, via: str = "tool"):
        self.acct = acct
        self.client = client or OutlineClient(acct.url, acct.token(), timeout=acct.timeout, ca_file=acct.ca_file)
        self.via = via
        self._collections: Optional[List[Dict[str, Any]]] = None

    # ── collections and the allowlist ───────────────────────────────────────
    def all_collections(self) -> List[Dict[str, Any]]:
        if self._collections is None:
            self._collections = list(self.client.pages("collections.list"))
        return self._collections

    def _resolve(self, wanted: Iterable[str]) -> Optional[set]:
        wanted = list(wanted)
        if not wanted:
            return None  # no allowlist
        cols = self.all_collections()
        ids = set()
        for want in wanted:
            hits = [c["id"] for c in cols if c.get("id") == want or str(c.get("name", "")).lower() == want.lower()]
            if not hits:
                raise PolicyError(f"the collection allowlist names {want!r}, which this user cannot see "
                                  "(nothing is allowed until the setting is fixed)")
            ids.update(hits)
        return ids

    def readable_ids(self) -> Optional[set]:
        return self._resolve(self.acct.read_collections)

    def writable_ids(self) -> Optional[set]:
        return self._resolve(self.acct.write_collections)

    def collection_id(self, ref: str) -> str:
        """A collection id from a name or id."""
        ref = (ref or "").strip()
        if not ref:
            raise PolicyError("a collection is required")
        hits = [c for c in self.all_collections()
                if c.get("id") == ref or str(c.get("name", "")).lower() == ref.lower()]
        if not hits:
            raise PolicyError(f"no collection {ref!r} is visible to this user")
        if len(hits) > 1:
            raise PolicyError(f"several collections are named {ref!r}; use the id: "
                              + ", ".join(h["id"] for h in hits))
        return hits[0]["id"]

    def _collection_name(self, cid: Optional[str]) -> str:
        if not cid:
            return ""
        for c in self.all_collections():
            if c.get("id") == cid:
                return str(c.get("name", ""))
        return ""

    def _check(self, collection_id: Optional[str], write: bool) -> None:
        allowed = self.writable_ids() if write else self.readable_ids()
        if allowed is None:
            return
        if not collection_id or collection_id not in allowed:
            what = "change" if write else "read"
            name = self._collection_name(collection_id) or collection_id or "(no collection)"
            raise PolicyError(f"this agent may not {what} documents in collection {name}")

    def _doc(self, doc_id: str) -> Dict[str, Any]:
        return self.client.call("documents.info", {"id": doc_id})["data"]

    def _summary(self, d: Dict[str, Any]) -> Dict[str, Any]:
        return {
            "id": d.get("id"),
            "title": d.get("title"),
            "url": self.acct.url + str(d.get("url") or ""),
            "collection_id": d.get("collectionId"),
            "collection": self._collection_name(d.get("collectionId")),
            "parent_document_id": d.get("parentDocumentId"),
            "revision": d.get("revision"),
            "updated_at": d.get("updatedAt"),
            "updated_by": (d.get("updatedBy") or {}).get("name") if isinstance(d.get("updatedBy"), dict) else None,
            "updated_by_id": (d.get("updatedBy") or {}).get("id") if isinstance(d.get("updatedBy"), dict) else None,
            "published": bool(d.get("publishedAt")),
            **({"archived": True, "archived_at": d.get("archivedAt")} if d.get("archivedAt") else {}),
            **({"in_trash": True} if d.get("deletedAt") else {}),
        }

    @staticmethod
    def _editable(d: Dict[str, Any]) -> None:
        """Outline refuses every change to an archived or trashed document with a bare
        403, which reads like a permission problem. Say what it really is."""
        if d.get("deletedAt"):
            raise PolicyError("this document is in the trash, so it cannot be changed; "
                              "a person can restore it in Outline")
        if d.get("archivedAt"):
            raise PolicyError(f"this document is archived (since {str(d.get('archivedAt'))[:10]}), and Outline "
                              "does not allow changing archived documents. This is not a permission problem. "
                              "Leave it as it is (archived pages are history), or ask a person to restore it "
                              "in Outline first")

    # ── reads ───────────────────────────────────────────────────────────────
    def list_collections(self) -> List[Dict[str, Any]]:
        allowed = self.readable_ids()
        return [
            {"id": c.get("id"), "name": c.get("name"), "description": c.get("description") or "",
             "url": self.acct.url + str(c.get("url") or "")}
            for c in self.all_collections() if allowed is None or c.get("id") in allowed
        ]

    def search(self, query: str, collection: str = "", limit: int = 10) -> List[Dict[str, Any]]:
        if not query.strip():
            raise PolicyError("query is empty")
        limit = max(1, min(int(limit or 10), 50))
        if collection:
            scopes = [self.collection_id(collection)]
            self._check(scopes[0], write=False)
        else:
            allowed = self.readable_ids()
            scopes = sorted(allowed) if allowed is not None else [None]
        hits: List[Dict[str, Any]] = []
        for cid in scopes:
            body: Dict[str, Any] = {"query": query, "limit": limit}
            if cid:
                body["collectionId"] = cid
            for item in self.client.call("documents.search", body).get("data") or []:
                doc = item.get("document") or {}
                hit = self._summary(doc)
                hit["context"] = item.get("context", "")
                hit["ranking"] = item.get("ranking", 0)
                hits.append(hit)
        hits.sort(key=lambda h: -(h.get("ranking") or 0))
        return hits[:limit]

    def get(self, doc_id: str, offset: int = 0, max_chars: Optional[int] = None) -> Dict[str, Any]:
        d = self._doc(doc_id)
        self._check(d.get("collectionId"), write=False)
        text = d.get("text") or ""
        cap = max(1, min(int(max_chars or self.acct.max_chars), self.acct.max_chars))
        offset = max(0, int(offset or 0))
        part = text[offset:offset + cap]
        end = offset + len(part)
        out = self._summary(d)
        out.update({
            "text": part,
            "offset": offset,
            "total_chars": len(text),
            "next_offset": end if end < len(text) else None,
        })
        return out

    def list_documents(self, collection: str, parent: str = "", max_items: int = 5_000) -> List[Dict[str, Any]]:
        cid = self.collection_id(collection)
        self._check(cid, write=False)
        body: Dict[str, Any] = {"collectionId": cid}
        if parent:
            body["parentDocumentId"] = parent
        docs = [self._summary(d) for d in self.client.pages("documents.list", body, max_items=max_items)]
        if parent:
            docs = [d for d in docs if d["parent_document_id"] == parent]
        return docs

    def comments(self, doc_id: str, include_resolved: bool = True, max_items: int = 5_000) -> List[Dict[str, Any]]:
        d = self._doc(doc_id)
        self._check(d.get("collectionId"), write=False)
        out = []
        items = list(self.client.pages("comments.list", {"documentId": doc_id, "includeAnchorText": True},
                                       max_items=max_items))
        # Outline marks only a thread's first comment resolved; its replies go with it.
        done = {c.get("id") for c in items if c.get("resolvedAt")}
        for c in items:
            resolved = bool(c.get("resolvedAt")) or c.get("parentCommentId") in done
            if resolved and not include_resolved:
                continue
            author = c.get("createdBy") or {}
            out.append({
                "id": c.get("id"),
                "parent_comment_id": c.get("parentCommentId"),
                "author": author.get("name") if isinstance(author, dict) else "",
                "text": _plain(c.get("data")),
                "anchor_text": c.get("anchorText") or "",
                "created_at": c.get("createdAt"),
                "resolved": resolved,
            })
        return out

    def status(self) -> Dict[str, Any]:
        info = self.client.call("auth.info", {})["data"]
        user, team = info.get("user") or {}, info.get("team") or {}
        st: Dict[str, Any] = {
            "url": self.acct.url, "profile": self.acct.profile,
            "settings": "plugins.entries.outline.settings in this profile's config.yaml",
            "api_key": f"{SECRET_ENV} (this profile's secrets)",
            "user": user.get("name"), "user_email": user.get("email"), "team": team.get("name"),
            "tools": self.acct.tool_mode, "publish_new_documents": self.acct.publish,
            "delete_allowed": self.acct.allow_delete,
        }
        for key, ids in (("readable_collections", self.readable_ids()), ("writable_collections", self.writable_ids())):
            st[key] = "all" if ids is None else sorted(self._collection_name(i) or i for i in ids)
        st["audit_log"] = str(self.acct.audit_path) if self.acct.audit_path else "off"
        if env_scrub.covered() is False:
            st["warning"] = (f"{SECRET_ENV} is not hidden from the agent's shell ({env_scrub.reason()}): "
                             "commands the agent runs may see the key")
        return st

    # ── writes ──────────────────────────────────────────────────────────────
    def find_by_title(self, title: str, collection_id: str, parent: Optional[str]) -> List[Dict[str, Any]]:
        """Documents with exactly this title under the same parent (published and own drafts)."""
        want = title.strip()
        found = []
        for method in ("documents.list", "documents.drafts"):
            try:
                items = list(self.client.pages(method, {"collectionId": collection_id}, max_items=_DUP_SCAN_MAX + 1))
                if len(items) > _DUP_SCAN_MAX:
                    raise PolicyError("this collection is too large to check for a duplicate title; create the "
                                      "document under a parent document instead")
            except OutlineError as exc:
                if method == "documents.drafts" and exc.status in (400, 404):
                    continue
                raise
            for d in items:
                if str(d.get("title", "")).strip() == want and (d.get("parentDocumentId") or None) == (parent or None) \
                        and d.get("collectionId") == collection_id:
                    if all(f["id"] != d.get("id") for f in found):
                        found.append(self._summary(d))
        return found

    def create(self, title: str, text: str, collection: str, parent: str = "", publish: Optional[bool] = None,
               if_exists: str = "error") -> Dict[str, Any]:
        title = (title or "").strip()
        if not title:
            raise PolicyError("title is required")
        if if_exists not in IF_EXISTS:
            raise PolicyError(f"if_exists must be one of {', '.join(IF_EXISTS)}")
        if parent:
            parent_doc = self._doc(parent)
            cid = parent_doc.get("collectionId")
            if collection and self.collection_id(collection) != cid:
                raise PolicyError("the parent document is in a different collection")
            if not parent_doc.get("publishedAt"):
                raise PolicyError("the parent document is a draft; publish it first")
        else:
            cid = self.collection_id(collection)
        self._check(cid, write=True)
        publish = self.acct.publish if publish is None else bool(publish)

        existing = self.find_by_title(title, cid, parent or None)
        if existing and if_exists == "error":
            ids = ", ".join(e["id"] for e in existing)
            raise PolicyError(f"a document titled {title!r} already exists here ({ids}). "
                              "Update it instead, or pass if_exists='update' or 'new'.")
        if existing and if_exists == "update":
            if len(existing) > 1:
                raise PolicyError(f"{len(existing)} documents are titled {title!r} here; update one by id")
            target = existing[0]
            # Meant for re-running your own work. Someone else's last edit is never overwritten
            # unseen: read the document and update it with its revision instead.
            me = (self.client.call("auth.info", {}).get("data") or {}).get("user") or {}
            if target.get("updated_by_id") and target["updated_by_id"] != me.get("id"):
                raise PolicyError(
                    f"{title!r} was last edited by {target.get('updated_by') or 'someone else'}, not by this agent; "
                    "read it (outline_get) and update it with base_revision instead of overwriting it")
            result = self.update(target["id"], text=text, mode="replace", base_revision=target["revision"])
            result["action"] = "updated existing"
            return result

        body: Dict[str, Any] = {"title": title, "text": text or "", "collectionId": cid, "publish": publish}
        if parent:
            body["parentDocumentId"] = parent
        d = self._write("create", "documents.create", body, {"title": title, "collection_id": cid})
        out = self._summary(d)
        out["action"] = "created"
        return out

    def update(self, doc_id: str, text: Optional[str] = None, title: Optional[str] = None, mode: str = "replace",
               base_revision: Optional[int] = None, find_text: str = "", force: bool = False) -> Dict[str, Any]:
        """Change a document's text and/or title.

        * replace: needs ``base_revision`` (the revision you read) unless ``force``.
          A full replacement drops inline comment highlights; prefer the others.
        * append / prepend: adds a block after / before the current text;
        * patch: replaces ``find_text``, which must occur exactly once.

        append/prepend/patch use Outline's own edit modes, which keep other
        people's inline comment anchors, but only after confirming the server
        understands them: an older server that ignored the mode would treat the
        call as a full replacement. On such servers the new text is computed here
        and sent as one replacement guarded by the revision (anchors are lost).
        """
        if mode not in EDIT_MODES:
            raise PolicyError(f"mode must be one of {', '.join(EDIT_MODES)}")
        if text is None and title is None:
            raise PolicyError("nothing to update: give text and/or title")
        if mode != "replace" and text is None:
            raise PolicyError(f"{mode} mode needs text")
        if mode == "patch" and not find_text:
            raise PolicyError("patch mode needs find_text (the exact text to replace, as outline_get shows it)")
        d = self._doc(doc_id)
        self._editable(d)
        self._check(d.get("collectionId"), write=True)
        current_rev = d.get("revision")
        current = d.get("text") or ""

        if text is not None and mode == "replace" and not text.strip() and current.strip() and not force:
            raise PolicyError("the new text is empty; that would wipe the document (pass force to really do it)")
        if text is not None and mode == "replace" and base_revision is None and not force:
            raise PolicyError(
                f"replacing the text needs the revision you read (the document is at revision {current_rev}); "
                "read it, then pass base_revision, so edits made since are not overwritten")
        if base_revision is not None and current_rev is not None and int(base_revision) != int(current_rev):
            raise ConflictError(
                f"the document changed since you read it (you read revision {base_revision}, it is now at "
                f"{current_rev}). Read it again and re-apply your change.")

        body: Dict[str, Any] = {"id": doc_id}
        if title is not None:
            body["title"] = title
        server_mode = False
        if text is not None:
            if mode == "patch":
                count = current.count(find_text)
                if count == 0:
                    raise PolicyError("find_text does not occur in the document (match the text exactly as read, "
                                      "including markdown escapes such as \\*)")
                if count > 1:
                    raise PolicyError(f"find_text occurs {count} times; include more surrounding text so it is unique")
            if mode == "replace":
                body["text"] = text
            elif self.server_edit_modes():
                server_mode = True
                # Outline joins appended text onto the last paragraph; a blank line keeps it a block.
                if mode == "append":
                    body["text"] = "\n\n" + text.lstrip("\n")
                elif mode == "prepend":
                    body["text"] = text.rstrip("\n") + "\n\n"
                else:
                    body["text"] = text
                body["editMode"] = mode
                if mode == "patch":
                    body["findText"] = find_text
            elif mode == "append":
                body["text"] = (current.rstrip("\n") + "\n\n" + text) if current.strip() else text
            elif mode == "prepend":
                body["text"] = (text.rstrip("\n") + "\n\n" + current) if current.strip() else text
            else:
                body["text"] = current.replace(find_text, text, 1)
        if current_rev is not None:
            body["lastRevision"] = int(current_rev)
        try:
            new = self._write("update", "documents.update", body,
                              {"id": doc_id, "mode": mode if text is not None else "title", "title": d.get("title")})
        except OutlineError as exc:
            if exc.status == 409:
                raise ConflictError("the document changed while it was being updated; read it again and "
                                    "re-apply your change") from None
            raise
        out = self._summary(new)
        out["action"] = "updated"
        out["previous_revision"] = current_rev
        if text is not None and mode != "replace" and not server_mode:
            out["note"] = ("this Outline version has no edit modes, so the document was rewritten in full; "
                           "inline comment highlights on it were lost")
        return out

    def server_edit_modes(self) -> bool:
        """Does the server understand ``editMode``? Probed once per server with a
        request that a capable server rejects in validation and that cannot touch
        any document (the id does not exist)."""
        url = self.acct.url
        if url not in _EDIT_MODE_SUPPORT:
            try:
                self.client.call("documents.update", {"id": _PROBE_ID, "editMode": "patch"})
                supported = False  # accepted without text: the mode was ignored
            except OutlineError as exc:
                if exc.status == 0 or exc.status >= 500:
                    return False  # unknown for now: use the safe path, ask again next time
                supported = exc.status == 400 and "editmode" in str(exc).lower()
            _EDIT_MODE_SUPPORT[url] = supported
        return _EDIT_MODE_SUPPORT[url]

    def move(self, doc_id: str, collection: str = "", parent: str = "",
             index: Optional[int] = None) -> Dict[str, Any]:
        """Move a document; ``index`` (0 = first) sets its place among the documents next to it.
        With only ``index`` it stays under its current parent and is just reordered."""
        if index is not None and (isinstance(index, bool) or not isinstance(index, int) or index < 0):
            raise PolicyError("index must be a whole number, 0 or more (0 = first)")
        if not collection and not parent and index is None:
            raise PolicyError("give a target collection, parent document or index")
        d = self._doc(doc_id)
        self._editable(d)
        self._check(d.get("collectionId"), write=True)
        body: Dict[str, Any] = {"id": doc_id}
        if not collection and not parent:
            target = d.get("collectionId")
            parent = d.get("parentDocumentId") or ""
            body["collectionId"] = target
            body["parentDocumentId"] = parent or None
        elif parent:
            p = self._doc(parent)
            if not p.get("publishedAt"):
                raise PolicyError("the target parent is a draft; publish it first")
            target = p.get("collectionId")
            body["parentDocumentId"] = parent
            body["collectionId"] = target
        else:
            target = self.collection_id(collection)
            body["collectionId"] = target
            body["parentDocumentId"] = None
        self._check(target, write=True)
        detail: Dict[str, Any] = {"id": doc_id, "to_collection": target, "to_parent": parent}
        if index is not None:
            body["index"] = index
            detail["index"] = index
        self._write("move", "documents.move", body, detail)
        out = self._summary(self._doc(doc_id))
        out["action"] = "moved"
        if index is not None:
            out["index"] = index
        return out

    def comment(self, doc_id: str, text: str, anchor_text: str = "", anchor_prefix: str = "",
                anchor_suffix: str = "", parent_comment_id: str = "") -> Dict[str, Any]:
        if not (text or "").strip():
            raise PolicyError("comment text is empty")
        if (anchor_prefix or anchor_suffix) and not anchor_text:
            raise PolicyError("anchor_prefix and anchor_suffix need anchor_text")
        d = self._doc(doc_id)
        self._editable(d)
        self._check(d.get("collectionId"), write=True)
        body: Dict[str, Any] = {"documentId": doc_id, "text": text}
        for key, value in (("anchorText", anchor_text), ("anchorPrefix", anchor_prefix),
                           ("anchorSuffix", anchor_suffix), ("parentCommentId", parent_comment_id)):
            if value:
                body[key] = value
        try:
            c = self._write("comment", "comments.create", body, {"document_id": doc_id, "anchored": bool(anchor_text)})
        except OutlineError as exc:
            if anchor_text and exc.status == 404:
                raise PolicyError("anchor_text was not found in the document. Copy the exact words as they read on "
                                  "the page (plain text, without markdown such as \\* or **), and add "
                                  "anchor_prefix/anchor_suffix if they occur more than once") from None
            raise
        return {"id": c.get("id"), "document_id": doc_id, "parent_comment_id": c.get("parentCommentId"),
                "anchored": bool(anchor_text), "action": "commented"}

    def resolve_comment(self, comment_id: str, reopen: bool = False) -> Dict[str, Any]:
        """Mark a comment thread resolved (or open it again). Only a thread's first comment can be."""
        comment_id = (comment_id or "").strip()
        if not comment_id:
            raise PolicyError("comment_id is required (find it with outline_comments)")
        c = self.client.call("comments.info", {"id": comment_id})["data"]
        if c.get("parentCommentId"):
            raise PolicyError("this comment is a reply; resolve its thread instead "
                              f"(parent_comment_id {c.get('parentCommentId')})")
        doc_id = c.get("documentId")
        d = self._doc(doc_id)
        self._editable(d)
        self._check(d.get("collectionId"), write=True)
        resolved = bool(c.get("resolvedAt"))
        if resolved != reopen:  # already in the wanted state
            return {"id": comment_id, "document_id": doc_id, "resolved": resolved, "action": "unchanged"}
        action = "unresolve" if reopen else "resolve"
        self._write(f"{action}_comment", f"comments.{action}", {"id": comment_id},
                    {"id": comment_id, "document_id": doc_id})
        return {"id": comment_id, "document_id": doc_id, "resolved": not reopen,
                "action": "reopened" if reopen else "resolved"}

    def archive(self, doc_id: str) -> Dict[str, Any]:
        d = self._doc(doc_id)
        self._check(d.get("collectionId"), write=True)
        self._write("archive", "documents.archive", {"id": doc_id}, {"id": doc_id, "title": d.get("title")})
        return {"id": doc_id, "title": d.get("title"), "action": "archived"}

    def delete(self, doc_id: str) -> Dict[str, Any]:
        if not self.acct.allow_delete:
            raise PolicyError("deleting is turned off (the outline plugin's allow_delete setting); archive the document instead")
        d = self._doc(doc_id)
        self._check(d.get("collectionId"), write=True)
        self._write("delete", "documents.delete", {"id": doc_id}, {"id": doc_id, "title": d.get("title")})
        return {"id": doc_id, "title": d.get("title"), "action": "moved to trash"}

    # ── write + audit ───────────────────────────────────────────────────────
    def _write(self, action: str, method: str, body: Dict[str, Any], detail: Dict[str, Any]) -> Dict[str, Any]:
        entry: Dict[str, Any] = {"ts": _now(), "action": action, "via": self.via, **detail, "by": requester()}
        try:
            data = self.client.call(method, body, write=True).get("data") or {}
        except Exception as exc:
            entry["result"] = "failed"
            entry["error"] = str(exc)[:300]
            self._audit(entry)
            raise
        entry["result"] = "ok"
        if isinstance(data, dict) and data.get("id"):
            entry.setdefault("id", data.get("id"))
            entry["revision"] = data.get("revision")
        self._audit(entry)
        return data if isinstance(data, dict) else {}

    def _audit(self, entry: Dict[str, Any]) -> None:
        path = self.acct.audit_path
        if path is None:
            return
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            fd = os.open(str(path), os.O_WRONLY | os.O_APPEND | os.O_CREAT, 0o600)
            with os.fdopen(fd, "a", encoding="utf-8") as fh:
                fh.write(json.dumps(entry, ensure_ascii=False) + "\n")
        except OSError:
            pass  # auditing must never break the write it records


def _plain(node: Any) -> str:
    """Plain text of a ProseMirror document (comment bodies)."""
    if isinstance(node, str):
        return node
    if not isinstance(node, dict):
        return ""
    if node.get("type") == "text":
        return str(node.get("text", ""))
    parts = [_plain(child) for child in node.get("content") or []]
    sep = "\n" if node.get("type") in ("doc", "blockquote", "bullet_list", "ordered_list") else ""
    return sep.join(p for p in parts if p is not None)


__all__ = ["Outline", "PolicyError", "ConflictError", "ConfigError", "OutlineError", "EDIT_MODES", "IF_EXISTS", "requester"]

"""Fixtures: the plugin bound as ``hermes_outline``, clean env, and a fake Outline.

No network and no Hermes install needed. This directory has no ``__init__.py``
on purpose, so it can never shadow the plugin package.
"""
from __future__ import annotations

import importlib.util
import json
import os
import sys
import threading
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
PKG = "hermes_outline"


def _bind():
    if PKG in sys.modules:
        return sys.modules[PKG]
    spec = importlib.util.spec_from_file_location(PKG, ROOT / "__init__.py", submodule_search_locations=[str(ROOT)])
    mod = importlib.util.module_from_spec(spec)
    sys.modules[PKG] = mod
    spec.loader.exec_module(mod)
    return mod


_bind()


class FakeOutline:
    """A tiny in-memory Outline. Tokens map to users; every request is recorded."""

    def __init__(self):
        self.users = {}            # token -> name
        self.requests = []         # (method, token, body)
        self.collections = []
        self.docs = {}
        self.comments = []
        self.fail = {}             # method -> (status, count)
        self.redirect_to = None
        self.support_last_revision = True
        self.support_edit_modes = True   # False: an older Outline that ignores editMode

    def add_user(self, token, name):
        self.users[token] = name

    def add_collection(self, name):
        cid = str(uuid.uuid4())
        self.collections.append({"id": cid, "name": name, "url": f"/collection/{name.lower()}", "description": ""})
        return cid

    def add_doc(self, title, text, cid, parent=None, published=True, by=None):
        did = str(uuid.uuid4())
        by = by or {"id": "human", "name": "A Human"}
        self.docs[did] = {"id": did, "title": title, "text": text, "collectionId": cid, "parentDocumentId": parent,
                          "revision": 1, "publishedAt": "2026-01-01" if published else None,
                          "url": f"/doc/{did[:8]}", "updatedAt": "2026-01-01", "updatedBy": by}
        return did

    def who(self, token):
        return {"id": "user-" + token, "name": self.users[token]}

    def handle(self, method, token, body):
        self.requests.append((method, token, body))
        if token not in self.users:
            return 401, {"ok": False, "error": "authentication_required", "message": "Authentication required"}
        if method in self.fail:
            status, count = self.fail[method]
            if count > 0:
                self.fail[method] = (status, count - 1)
                return status, {"ok": False, "error": "x", "message": "boom"}
        fn = getattr(self, "m_" + method.replace(".", "_"), None)
        if fn is None:
            return 404, {"ok": False, "message": "no such method"}
        return fn(token, body)

    def page(self, items, body):
        off, lim = int(body.get("offset", 0)), int(body.get("limit", 25))
        return 200, {"ok": True, "data": items[off:off + lim]}

    def m_auth_info(self, token, body):
        return 200, {"ok": True, "data": {"user": {**self.who(token), "email": "x@example.com"},
                                          "team": {"name": "Team"}}}

    def m_collections_list(self, token, body):
        return self.page(self.collections, body)

    def _get(self, did):
        d = self.docs.get(did)
        if d is None or d.get("deleted"):
            return None
        return d

    def m_documents_info(self, token, body):
        d = self._get(body.get("id"))
        return (200, {"ok": True, "data": dict(d)}) if d else (404, {"ok": False, "message": "Not found"})

    def m_documents_list(self, token, body):
        items = [dict(d) for d in self.docs.values() if d["publishedAt"] and not d.get("deleted")
                 and (not body.get("collectionId") or d["collectionId"] == body["collectionId"])]
        return self.page(items, body)

    def m_documents_drafts(self, token, body):
        items = [dict(d) for d in self.docs.values() if not d["publishedAt"] and not d.get("deleted")
                 and (not body.get("collectionId") or d["collectionId"] == body["collectionId"])]
        return self.page(items, body)

    def m_documents_search(self, token, body):
        q = body["query"].lower()
        items = [{"document": dict(d), "context": d["text"][:40], "ranking": 1.0} for d in self.docs.values()
                 if q in (d["title"] + d["text"]).lower() and not d.get("deleted")
                 and (not body.get("collectionId") or d["collectionId"] == body["collectionId"])]
        return 200, {"ok": True, "data": items[: int(body.get("limit", 25))]}

    def m_documents_create(self, token, body):
        did = self.add_doc(body["title"], body.get("text", ""), body.get("collectionId"),
                           body.get("parentDocumentId"), body.get("publish", False), by=self.who(token))
        return 200, {"ok": True, "data": dict(self.docs[did])}

    def m_documents_update(self, token, body):
        mode = body.get("editMode") if self.support_edit_modes else None
        if mode and "text" not in body:
            return 400, {"ok": False, "error": "validation_error",
                         "message": f"text is required when using {mode} editMode"}
        d = self._get(body["id"])
        if d is None:
            return 404, {"ok": False, "message": "Not found"}
        if self.support_last_revision and "lastRevision" in body and body["lastRevision"] != d["revision"]:
            return 409, {"ok": False, "error": "document_conflict", "message": "modified"}
        if mode == "append":       # like Outline: joined as is, no separator added
            d["text"] = d["text"] + body["text"]
        elif mode == "prepend":
            d["text"] = body["text"] + d["text"]
        elif mode == "patch":
            d["text"] = d["text"].replace(body["findText"], body["text"], 1)
        elif "text" in body:
            d["text"] = body["text"]
        if "title" in body:
            d["title"] = body["title"]
        d["revision"] += 1
        d["updatedBy"] = self.who(token)
        return 200, {"ok": True, "data": dict(d)}

    def m_documents_move(self, token, body):
        d = self._get(body["id"])
        d["collectionId"] = body.get("collectionId") or d["collectionId"]
        d["parentDocumentId"] = body.get("parentDocumentId")
        return 200, {"ok": True, "data": {"documents": [dict(d)]}}

    def m_documents_archive(self, token, body):
        self._get(body["id"])["archived"] = True
        return 200, {"ok": True, "data": {"id": body["id"]}}

    def m_documents_delete(self, token, body):
        self._get(body["id"])["deleted"] = True
        return 200, {"ok": True, "success": True}

    def m_comments_list(self, token, body):
        items = [dict(c) for c in self.comments if c["documentId"] == body["documentId"]]
        if not body.get("includeAnchorText"):
            for c in items:
                c.pop("anchorText", None)
        return self.page(items, body)

    def m_comments_create(self, token, body):
        anchor = body.get("anchorText")
        if anchor and anchor not in self.docs[body["documentId"]]["text"].replace("\\", ""):
            return 404, {"ok": False, "error": "not_found", "message": "Resource not found"}
        c = {"id": str(uuid.uuid4()), "documentId": body["documentId"], "parentCommentId": body.get("parentCommentId"),
             "data": {"type": "doc", "content": [{"type": "paragraph", "content": [{"type": "text", "text": body["text"]}]}]},
             "createdBy": {"name": self.users[token]}, "anchorText": anchor}
        self.comments.append(c)
        return 200, {"ok": True, "data": c}


@pytest.fixture
def fake():
    server_state = FakeOutline()

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def do_POST(self):
            if server_state.redirect_to:
                self.send_response(301)
                self.send_header("Location", server_state.redirect_to)
                self.end_headers()
                return
            method = self.path.split("/api/", 1)[-1]
            raw = self.rfile.read(int(self.headers.get("Content-Length") or 0))
            token = (self.headers.get("Authorization") or "").removeprefix("Bearer ")
            status, payload = server_state.handle(method, token, json.loads(raw or b"{}"))
            data = json.dumps(payload).encode()
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

    httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()
    server_state.url = f"http://127.0.0.1:{httpd.server_address[1]}"
    yield server_state
    httpd.shutdown()


@pytest.fixture(autouse=True)
def no_backoff(monkeypatch):
    """Retries back off without actually waiting."""
    import time as _time

    from hermes_outline import client

    from hermes_outline import ops

    monkeypatch.setattr(client.time, "sleep", lambda s: None)
    ops._EDIT_MODE_SUPPORT.clear()
    yield
    assert _time  # keep the import


@pytest.fixture(autouse=True)
def clean_env(monkeypatch, tmp_path):
    for key in list(os.environ):
        if key.startswith("OUTLINE_") or key == "HERMES_HOME" or key.startswith("HERMES_SESSION_"):
            monkeypatch.delenv(key, raising=False)
    home = tmp_path / "home"
    (home / ".hermes").mkdir(parents=True)
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: home))
    from hermes_outline import profile_env

    profile_env.invalidate_cache()
    yield home
    profile_env.invalidate_cache()


def make_profile(home: Path, url: str, token: str, extra: str = "") -> Path:
    (home / "outline").mkdir(parents=True, exist_ok=True)
    tok = home / "outline" / "token"
    tok.write_text(token + "\n")
    tok.chmod(0o600)
    (home / ".env").write_text(f"OUTLINE_URL={url}\nOUTLINE_API_TOKEN_FILE=outline/token\n" + extra)
    return home


def use(monkeypatch, home: Path):
    from hermes_outline import profile_env

    monkeypatch.setenv("HERMES_HOME", str(home))
    profile_env.invalidate_cache()

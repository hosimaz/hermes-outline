"""Tools and their rules, against the fake Outline."""
from __future__ import annotations

import json

import pytest
from conftest import make_profile, set_settings, use

from hermes_outline import tools


@pytest.fixture
def wiki(fake, monkeypatch, clean_env):
    fake.add_user("tok-a", "Agent A")
    eng = fake.add_collection("Engineering")
    ops_ = fake.add_collection("Ops")
    secret = fake.add_collection("HR")
    spec = fake.add_doc("Spec", "Hello world. SELECT \\* FROM orders on every request.", eng)
    hr = fake.add_doc("Salaries", "private", secret)
    home = make_profile(clean_env / ".hermes" / "profiles" / "alpha", fake.url, "tok-a",
                        "OUTLINE_COLLECTIONS=Engineering,Ops\nOUTLINE_WRITE_COLLECTIONS=Engineering\n")
    use(monkeypatch, home)
    return {"fake": fake, "eng": eng, "ops": ops_, "hr": secret, "spec": spec, "hr_doc": hr, "home": home}


def call(fn, **args):
    return json.loads(fn(args))


def audit(w):
    path = w["home"] / "plugin-data" / "outline" / "audit.log"
    return [json.loads(line) for line in path.read_text().splitlines()] if path.exists() else []


def test_allowlist_limits_reads(wiki):
    cols = call(tools.outline_list)["collections"]
    assert sorted(c["name"] for c in cols) == ["Engineering", "Ops"]
    assert call(tools.outline_get, id=wiki["hr_doc"])["kind"] == "not_allowed"
    assert call(tools.outline_list, collection="HR")["kind"] == "not_allowed"
    hits = call(tools.outline_search, query="private")["results"]
    assert hits == []


def test_allowlist_limits_writes(wiki):
    out = call(tools.outline_create, title="Runbook", text="x", collection="Ops")
    assert out["kind"] == "not_allowed"
    assert call(tools.outline_create, title="Runbook", text="x", collection="Engineering")["action"] == "created"


def test_unknown_allowlisted_collection_fails_closed(wiki, monkeypatch):
    set_settings(wiki["home"], collections="Enginering")
    out = call(tools.outline_search, query="hello")
    assert out["kind"] == "not_allowed" and "Enginering" in out["error"]


def test_get_marks_content_and_pages(wiki, monkeypatch):
    long_id = wiki["fake"].add_doc("Long", "x" * 2500, wiki["eng"])
    set_settings(wiki["home"], max_chars=1000)
    first = call(tools.outline_get, id=long_id)
    assert "note" in first and len(first["text"]) == 1000 and first["next_offset"] == 1000
    last = call(tools.outline_get, id=long_id, offset=2000)
    assert len(last["text"]) == 500 and last["next_offset"] is None and last["total_chars"] == 2500


def test_create_refuses_a_duplicate_title(wiki):
    out = call(tools.outline_create, title="Spec", text="again", collection="Engineering")
    assert out["kind"] == "not_allowed" and wiki["spec"] in out["error"]
    new = call(tools.outline_create, title="Spec", text="other", collection="Engineering", if_exists="new")
    assert new["action"] == "created" and new["id"] != wiki["spec"]


def test_if_exists_update_never_overwrites_someone_elses_edit(wiki):
    # "Spec" was last edited by a human: if_exists=update must refuse
    out = call(tools.outline_create, title="Spec", text="v2", collection="Engineering", if_exists="update")
    assert out["kind"] == "not_allowed" and "A Human" in out["error"]
    assert wiki["fake"].docs[wiki["spec"]]["text"].startswith("Hello")
    # a re-run of the agent's own document is allowed
    mine = call(tools.outline_create, title="Mine", text="v1", collection="Engineering")
    again = call(tools.outline_create, title="Mine", text="v2", collection="Engineering", if_exists="update")
    assert again["action"] == "updated existing" and wiki["fake"].docs[mine["id"]]["text"] == "v2"


def test_create_child_needs_a_published_parent(wiki):
    draft = wiki["fake"].add_doc("Draft", "d", wiki["eng"], published=False)
    out = call(tools.outline_create, title="Child", parent_document_id=draft)
    assert out["kind"] == "not_allowed" and "draft" in out["error"]
    ok = call(tools.outline_create, title="Child", parent_document_id=wiki["spec"])
    assert ok["parent_document_id"] == wiki["spec"]


def test_replace_needs_the_revision_read(wiki):
    out = call(tools.outline_update, id=wiki["spec"], text="new")
    assert out["kind"] == "not_allowed" and "base_revision" in out["error"]
    ok = call(tools.outline_update, id=wiki["spec"], text="new", base_revision=1)
    assert ok["revision"] == 2
    stale = call(tools.outline_update, id=wiki["spec"], text="newer", base_revision=1)
    assert stale["kind"] == "conflict"
    assert wiki["fake"].docs[wiki["spec"]]["text"] == "new"


def test_server_side_conflict_is_reported(wiki):
    fake = wiki["fake"]
    orig = fake.m_documents_info

    def info_then_someone_edits(token, body):  # another editor saves between our read and write
        status, payload = orig(token, body)
        fake.docs[wiki["spec"]]["revision"] += 1
        return status, payload

    fake.m_documents_info = info_then_someone_edits
    out = call(tools.outline_update, id=wiki["spec"], text="x", base_revision=1)
    assert out["kind"] == "conflict"


def test_empty_replace_is_refused(wiki):
    out = call(tools.outline_update, id=wiki["spec"], text="  ", base_revision=1)
    assert out["kind"] == "not_allowed" and "wipe" in out["error"]


def _edit_all(wiki):
    sid = wiki["spec"]
    outs = [call(tools.outline_update, id=sid, text="Footer.", mode="append"),
            call(tools.outline_update, id=sid, text="Header.", mode="prepend"),
            call(tools.outline_update, id=sid, text="SELECT id", mode="patch", find_text="SELECT \\* FROM orders")]
    text = wiki["fake"].docs[sid]["text"]
    assert text.startswith("Header.\n\nHello") and text.endswith("request.\n\nFooter.")
    assert "SELECT id on every request" in text
    return outs, [b for m, _, b in wiki["fake"].requests if m == "documents.update" and b["id"] == sid]


def test_edit_modes_use_the_servers_own_modes(wiki):
    from hermes_outline import ops

    ops._EDIT_MODE_SUPPORT.clear()
    outs, updates = _edit_all(wiki)
    assert [u.get("editMode") for u in updates] == ["append", "prepend", "patch"]
    assert [u["text"] for u in updates] == ["\n\nFooter.", "Header.\n\n", "SELECT id"]
    assert all("lastRevision" in u for u in updates)
    assert all("note" not in o for o in outs)


def test_edit_modes_fall_back_safely_on_an_older_outline(wiki):
    from hermes_outline import ops

    ops._EDIT_MODE_SUPPORT.clear()
    wiki["fake"].support_edit_modes = False   # it would IGNORE editMode and replace the whole text
    outs, updates = _edit_all(wiki)
    assert all("editMode" not in u and "lastRevision" in u for u in updates)
    assert all("comment highlights" in o["note"] for o in outs)
    ops._EDIT_MODE_SUPPORT.clear()


def test_patch_must_match_once(wiki):
    missing = call(tools.outline_update, id=wiki["spec"], text="y", mode="patch", find_text="nope")
    assert "does not occur" in missing["error"]
    repeated = call(tools.outline_update, id=wiki["spec"], text="y", mode="patch", find_text="e")
    assert "times" in repeated["error"]
    assert wiki["fake"].docs[wiki["spec"]]["revision"] == 1  # nothing was written


def test_title_only_update_keeps_the_text(wiki):
    call(tools.outline_update, id=wiki["spec"], title="Spec v2")
    d = wiki["fake"].docs[wiki["spec"]]
    assert d["title"] == "Spec v2" and d["text"].startswith("Hello")


def test_move_and_comment(wiki):
    child = call(tools.outline_create, title="Notes", text="n", collection="Engineering")["id"]
    moved = call(tools.outline_move, id=child, parent_document_id=wiki["spec"])
    assert moved["parent_document_id"] == wiki["spec"]
    assert "index" not in wiki["fake"].docs[child]


def test_move_sets_the_position_among_siblings(wiki):
    child = call(tools.outline_create, title="Notes", text="n", collection="Engineering")["id"]
    call(tools.outline_move, id=child, parent_document_id=wiki["spec"])
    moved = call(tools.outline_move, id=child, parent_document_id=wiki["spec"], index=0)
    assert moved["index"] == 0 and wiki["fake"].docs[child]["index"] == 0
    # index alone: reordered in place, parent and collection kept
    again = call(tools.outline_move, id=child, index="2")
    d = wiki["fake"].docs[child]
    assert again["parent_document_id"] == wiki["spec"] and d["parentDocumentId"] == wiki["spec"]
    assert d["index"] == 2
    assert audit(wiki)[-1]["index"] == 2
    for bad in (-1, "first"):
        assert call(tools.outline_move, id=child, index=bad)["kind"] in ("error", "not_allowed")
    assert call(tools.outline_move, id=child)["kind"] == "not_allowed"
    c = call(tools.outline_comment, document_id=wiki["spec"], text="needs an index", anchor_text="SELECT")
    assert c["anchored"] is True
    listed = call(tools.outline_comments, document_id=wiki["spec"])["comments"]
    assert listed[0]["text"] == "needs an index" and listed[0]["author"] == "Agent A"
    assert listed[-1]["anchor_text"] in ("SELECT", "")
    assert any(c["anchor_text"] == "SELECT" for c in listed)
    bad = call(tools.outline_comment, document_id=wiki["spec"], text="x", anchor_prefix="p")
    assert bad["kind"] == "not_allowed"
    missing = call(tools.outline_comment, document_id=wiki["spec"], text="x", anchor_text="no such words")
    assert missing["kind"] == "not_allowed" and "not found in the document" in missing["error"]


def test_resolve_comment(wiki):
    root = call(tools.outline_comment, document_id=wiki["spec"], text="needs an index")["id"]
    reply = call(tools.outline_comment, document_id=wiki["spec"], text="added", parent_comment_id=root)["id"]
    out = call(tools.outline_resolve_comment, comment_id=root)
    assert out["resolved"] is True and out["action"] == "resolved"
    assert audit(wiki)[-1]["action"] == "resolve_comment" and audit(wiki)[-1]["result"] == "ok"
    assert call(tools.outline_comments, document_id=wiki["spec"], include_resolved=False)["comments"] == []
    assert call(tools.outline_resolve_comment, comment_id=root)["action"] == "unchanged"
    assert call(tools.outline_resolve_comment, comment_id=root, reopen=True)["action"] == "reopened"
    assert wiki["fake"]._comment(root)["resolvedAt"] is None
    on_reply = call(tools.outline_resolve_comment, comment_id=reply)
    assert on_reply["kind"] == "not_allowed" and root in on_reply["error"]
    assert call(tools.outline_resolve_comment)["kind"] == "error"
    # outside the writable collections: refused before anything is sent
    ops_doc = wiki["fake"].add_doc("Runbook", "r", wiki["ops"])
    wiki["fake"].comments.append({"id": "c-ops", "documentId": ops_doc, "parentCommentId": None,
                                  "data": "x", "createdBy": {"name": "A Human"}})
    before = len(wiki["fake"].requests)
    assert call(tools.outline_resolve_comment, comment_id="c-ops")["kind"] == "not_allowed"
    assert "comments.resolve" not in [m for m, _, _ in wiki["fake"].requests[before:]]


def test_long_lists_are_capped(wiki):
    for i in range(205):
        wiki["fake"].add_doc(f"Doc {i}", "x", wiki["eng"])
    out = call(tools.outline_list, collection="Engineering")
    assert out["count"] == 200 and "truncated" in out


def test_delete_is_off_by_default(wiki):
    assert call(tools.outline_delete, id=wiki["spec"])["kind"] == "not_allowed"
    assert call(tools.outline_archive, id=wiki["spec"])["action"] == "archived"


def test_failures_are_errors_never_empty_results(wiki):
    wiki["fake"].fail["documents.search"] = (500, 10)
    out = call(tools.outline_search, query="hello")
    assert out["kind"] == "outline_error"


def test_failed_write_says_it_may_have_been_applied(wiki):
    wiki["fake"].fail["documents.create"] = (502, 1)
    out = call(tools.outline_create, title="New", text="t", collection="Engineering")
    assert out["kind"] == "may_have_been_applied"
    assert sum(1 for m, _, _ in wiki["fake"].requests if m == "documents.create") == 1


def test_writes_are_audited_with_the_requester(wiki, monkeypatch):
    monkeypatch.setenv("HERMES_SESSION_PLATFORM", "rocketchat")
    monkeypatch.setenv("HERMES_SESSION_USER_NAME", "alice")
    call(tools.outline_create, title="Audited", text="t", collection="Engineering")
    wiki["fake"].fail["documents.create"] = (400, 1)
    call(tools.outline_create, title="Fails", text="t", collection="Engineering")
    log = audit(wiki)
    assert [e["result"] for e in log] == ["ok", "failed"]
    assert log[0]["by"] == {"profile": "alpha", "platform": "rocketchat", "user_name": "alice"} and log[0]["id"]
    assert (wiki["home"] / "plugin-data" / "outline" / "audit.log").stat().st_mode & 0o777 == 0o600


def test_status_names_the_profile_and_settings(wiki):
    st = call(tools.outline_status)
    assert st["profile"] == "alpha" and "plugins.entries.outline.settings" in st["settings"]
    assert "warning" not in st and "tok-a" not in json.dumps(st)


def test_env_scrub_extends_hermes_sets(monkeypatch):
    import sys
    import types

    from hermes_outline import env_scrub

    fake_policy = types.ModuleType("tools.environments.local_env_policy")
    fake_policy._HERMES_PROVIDER_ENV_BLOCKLIST = frozenset({"OPENAI_API_KEY"})
    fake_policy._ALWAYS_STRIP_KEYS = frozenset()
    fake_policy._ALWAYS_STRIP_FOLDED = frozenset()
    monkeypatch.setitem(sys.modules, "tools.environments.local_env_policy", fake_policy)
    monkeypatch.setattr(env_scrub, "_COVERED", env_scrub._COVERED)
    assert env_scrub.install()
    assert "OUTLINE_API_TOKEN" in fake_policy._HERMES_PROVIDER_ENV_BLOCKLIST
    assert "OPENAI_API_KEY" in fake_policy._HERMES_PROVIDER_ENV_BLOCKLIST
    assert "OUTLINE_API_TOKEN" in fake_policy._ALWAYS_STRIP_KEYS
    assert "OUTLINE_API_TOKEN" in fake_policy._ALWAYS_STRIP_FOLDED
    monkeypatch.setenv("HERMES_PLUGIN_HOST_PROCESS", "1")
    assert not env_scrub.install() and env_scrub.covered() is False


def test_read_only_mode(wiki, monkeypatch):
    assert tools.write_available() and tools.read_available() and not tools.delete_available()
    set_settings(wiki["home"], tools="read")
    assert tools.read_available() and not tools.write_available()


def test_archived_document_is_marked_and_not_changed(wiki):
    """Outline answers a change to an archived page with a bare 403; say what it is instead."""
    doc = wiki["fake"].docs[wiki["spec"]]
    assert "archived" not in call(tools.outline_get, id=wiki["spec"])
    doc["archivedAt"] = "2026-12-06T09:50:56.857Z"
    got = call(tools.outline_get, id=wiki["spec"])
    assert got["archived"] is True and got["archived_at"].startswith("2026-12-06")
    before = len(wiki["fake"].requests)
    for fn, args in ((tools.outline_update, {"mode": "patch", "find_text": "Hello", "text": "Hi"}),
                     (tools.outline_move, {"index": 0}),
                     (tools.outline_comment, {"text": "note"})):
        key = "document_id" if fn is tools.outline_comment else "id"
        out = call(fn, **{key: wiki["spec"]}, **args)
        assert "archived" in out["error"] and "not a permission problem" in out["error"]
    sent = [m for m, _, _ in wiki["fake"].requests[before:]]
    assert set(sent) == {"documents.info"}          # nothing was written
    doc["archivedAt"] = None
    doc["deletedAt"] = "2026-12-07T00:00:00Z"
    assert "trash" in call(tools.outline_update, id=wiki["spec"], mode="append", text="x")["error"]

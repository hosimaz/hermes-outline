"""Account resolution per profile, and the HTTP client's safety rules."""
from __future__ import annotations

import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest
from conftest import make_profile, use

from hermes_outline import account
from hermes_outline.client import OutlineClient, OutlineError


def test_each_profile_gets_its_own_account(monkeypatch, clean_env):
    root = clean_env / ".hermes" / "profiles"
    a = make_profile(root / "alpha", "https://a.example.com", "tok-a", "OUTLINE_COLLECTIONS=Eng\n")
    b = make_profile(root / "beta", "https://b.example.com", "tok-b")
    monkeypatch.setenv("OUTLINE_URL", "https://ambient.example.com")
    monkeypatch.setenv("OUTLINE_COLLECTIONS", "Everything")
    use(monkeypatch, a)
    acct = account.require()
    assert (acct.url, acct.token(), acct.read_collections) == ("https://a.example.com", "tok-a", ["Eng"])
    use(monkeypatch, b)
    acct = account.require()
    assert (acct.url, acct.token(), acct.read_collections) == ("https://b.example.com", "tok-b", [])


def test_named_profile_never_borrows_the_ambient_account(monkeypatch, clean_env):
    gamma = clean_env / ".hermes" / "profiles" / "gamma"
    gamma.mkdir(parents=True)
    monkeypatch.setenv("OUTLINE_URL", "https://ambient.example.com")
    monkeypatch.setenv("OUTLINE_API_TOKEN", "ambient")
    use(monkeypatch, gamma)
    assert account.resolve() is None
    with pytest.raises(account.ConfigError, match="not configured for this Hermes profile"):
        account.require()


def test_default_profile_may_use_the_environment(monkeypatch, clean_env):
    monkeypatch.setenv("OUTLINE_URL", "https://docs.example.com")
    monkeypatch.setenv("OUTLINE_API_TOKEN", "t")
    acct = account.require()
    assert acct.source == "process environment" and acct.token() == "t"


def test_installed_scope_is_authoritative(monkeypatch, clean_env):
    from hermes_outline import profile_env

    make_profile(clean_env / ".hermes", "https://file.example.com", "f")
    scope = {"OUTLINE_URL": "https://scoped.example.com", "OUTLINE_API_TOKEN": "s"}
    monkeypatch.setattr(profile_env, "scoped", lambda n: (scope.get(n), True))
    assert account.require().url == "https://scoped.example.com"
    scope.clear()
    assert account.resolve() is None


def test_token_file_must_be_private(monkeypatch, clean_env):
    home = make_profile(clean_env / ".hermes", "https://docs.example.com", "t")
    (home / "outline" / "token").chmod(0o644)
    with pytest.raises(account.ConfigError, match="chmod 600"):
        account.require().token()


@pytest.mark.parametrize("url, ok", [
    ("https://docs.example.com", True), ("http://localhost:3000", True), ("http://127.0.0.1:3000", True),
    ("http://docs.example.com", False), ("ftp://docs.example.com", False),
])
def test_plain_http_only_for_localhost(monkeypatch, clean_env, url, ok):
    make_profile(clean_env / ".hermes", url, "t")
    if ok:
        account.require()
    else:
        with pytest.raises(account.ConfigError):
            account.require()


def test_plain_http_opt_in(monkeypatch, clean_env):
    make_profile(clean_env / ".hermes", "http://docs.internal", "t", "OUTLINE_ALLOW_HTTP=true\n")
    account.require()


# ── client ──────────────────────────────────────────────────────────────────

def _server(handler_fn):
    class H(BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def do_POST(self):
            handler_fn(self)

    httpd = ThreadingHTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    return httpd, f"http://127.0.0.1:{httpd.server_address[1]}"


def _reply(h, status, payload, headers=None):
    data = json.dumps(payload).encode()
    h.send_response(status)
    for k, v in (headers or {}).items():
        h.send_header(k, v)
    h.send_header("Content-Length", str(len(data)))
    h.end_headers()
    h.wfile.write(data)


def test_redirects_are_not_followed_and_the_token_does_not_travel():
    seen = []
    other, other_url = _server(lambda h: (seen.append(h.headers.get("Authorization")), _reply(h, 200, {"ok": True})))
    first, url = _server(lambda h: (h.send_response(307), h.send_header("Location", other_url + "/api/x"),
                                    h.end_headers()))
    try:
        c = OutlineClient(url, "secret-token", sleep=lambda s: None)
        with pytest.raises(OutlineError) as exc:
            c.call("auth.info")
        assert "redirect" in str(exc.value)
        assert seen == []
    finally:
        other.shutdown(), first.shutdown()


def test_errors_never_contain_the_token():
    srv, url = _server(lambda h: _reply(h, 401, {"ok": False, "message": "bad token secret-token"}))
    try:
        with pytest.raises(OutlineError) as exc:
            OutlineClient(url, "secret-token", sleep=lambda s: None).call("auth.info")
        assert "secret-token" not in str(exc.value) and "invalid or expired" in str(exc.value)
    finally:
        srv.shutdown()


def test_reads_retry_and_writes_do_not():
    calls = []

    def h(handler):
        calls.append(handler.path)
        if len(calls) < 3:
            _reply(handler, 503, {"ok": False, "message": "busy"})
        else:
            _reply(handler, 200, {"ok": True, "data": {"x": 1}})

    srv, url = _server(h)
    try:
        c = OutlineClient(url, "t", sleep=lambda s: None)
        assert c.call("documents.info", {"id": "x"})["data"] == {"x": 1}
        assert len(calls) == 3
        calls.clear()
        with pytest.raises(OutlineError) as exc:
            c.call("documents.create", {}, write=True)
        assert len(calls) == 1 and exc.value.maybe_applied and "may or may not" in str(exc.value)
    finally:
        srv.shutdown()


def test_writes_retry_a_rate_limit():
    calls = []

    def h(handler):
        calls.append(1)
        if len(calls) == 1:
            _reply(handler, 429, {"ok": False, "message": "slow down"}, {"Retry-After": "1"})
        else:
            _reply(handler, 200, {"ok": True, "data": {"id": "d"}})

    srv, url = _server(h)
    slept = []
    try:
        c = OutlineClient(url, "t", sleep=slept.append)
        assert c.call("documents.create", {}, write=True)["data"]["id"] == "d"
        assert len(calls) == 2 and slept and slept[0] >= 1
    finally:
        srv.shutdown()


def test_unreachable_server_is_an_error():
    with pytest.raises(OutlineError, match="cannot reach"):
        OutlineClient("http://127.0.0.1:9", "t", sleep=lambda s: None, timeout=2).call("auth.info")

"""Account resolution per profile, and the HTTP client's safety rules."""
from __future__ import annotations

import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest
from conftest import make_profile, set_settings, use

from hermes_outline import account
from hermes_outline.client import OutlineClient, OutlineError


def test_each_profile_gets_its_own_account(monkeypatch, clean_env):
    root = clean_env / ".hermes" / "profiles"
    a = make_profile(root / "alpha", "https://a.example.com", "tok-a", "OUTLINE_COLLECTIONS=Eng\n")
    b = make_profile(root / "beta", "https://b.example.com", "tok-b")
    monkeypatch.setenv("OUTLINE_API_TOKEN", "ambient")  # process environment: never read by the plugin
    use(monkeypatch, a)
    acct = account.require()
    assert (acct.url, acct.token(), acct.read_collections, acct.profile) == ("https://a.example.com", "tok-a", ["Eng"], "alpha")
    use(monkeypatch, b)
    acct = account.require()
    assert (acct.url, acct.token(), acct.read_collections) == ("https://b.example.com", "tok-b", [])


def test_unconfigured_profile(monkeypatch, clean_env):
    use(monkeypatch, clean_env / ".hermes" / "profiles" / "gamma")
    assert account.resolve() is None
    with pytest.raises(account.ConfigError, match="not configured for the Hermes profile 'gamma'"):
        account.require()


def test_url_without_key(monkeypatch, clean_env):
    use(monkeypatch, make_profile(clean_env / ".hermes" / "profiles" / "half", "https://d.example.com", ""))
    with pytest.raises(account.ConfigError, match="OUTLINE_API_TOKEN"):
        account.require().token()


def test_outside_hermes_there_is_no_secret(monkeypatch):
    monkeypatch.undo()  # the real lookup: with no Hermes importable it finds nothing, never os.environ
    monkeypatch.setenv("OUTLINE_API_TOKEN", "ambient-key")
    assert account.get_secret("OUTLINE_API_TOKEN") is None


def test_settings_typed_or_strings(monkeypatch, clean_env):
    home = make_profile(clean_env / ".hermes", "https://d.example.com", "t")
    set_settings(home, publish=False, allow_delete="true", collections=["Eng", "Ops"], audit_log=False)
    acct = account.require()
    assert not acct.publish and acct.allow_delete and acct.read_collections == ["Eng", "Ops"] and acct.audit_path is None


def test_ca_file_must_be_absolute(monkeypatch, clean_env):
    make_profile(clean_env / ".hermes", "https://d.example.com", "t", "OUTLINE_CA_FILE=certs/ca.pem\n")
    with pytest.raises(account.ConfigError, match="absolute"):
        account.require()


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


def test_env_scrub_can_be_switched_off(monkeypatch):
    import sys
    mod = next(sys.modules[m] for m in list(sys.modules) if m.startswith("hermes_") and m.endswith(".env_scrub"))
    fake = type(sys)("tools.environments.local_env_policy")
    fake._ALWAYS_STRIP_KEYS = frozenset({"GH_TOKEN"})
    monkeypatch.setitem(sys.modules, "tools", type(sys)("tools"))
    monkeypatch.setitem(sys.modules, "tools.environments.local_env_policy", fake)
    monkeypatch.setenv(mod.SWITCH_ENV, "off")
    assert mod.install() is False and mod.covered() is False and mod.SWITCH_ENV in mod.reason()
    assert fake._ALWAYS_STRIP_KEYS == frozenset({"GH_TOKEN"})          # nothing touched
    monkeypatch.delenv(mod.SWITCH_ENV)
    assert mod.install() is True and mod.SECRET_ENV_KEYS <= fake._ALWAYS_STRIP_KEYS

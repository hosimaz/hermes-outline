"""Profiles, registration, the manifest and `hermes outline`.

Each profile's settings and key come from Hermes (FakeHermes here): through the
tools AND through the `hermes outline` commands, which run inside Hermes too."""
from __future__ import annotations

import argparse
import json
from pathlib import Path

import conftest
import pytest
import yaml
from conftest import make_profile, use

import hermes_outline
from hermes_outline import account, cli, tools

ROOT = Path(__file__).resolve().parent.parent


def setup_two(fake, clean_env):
    fake.add_user("tok-alpha", "Alpha")
    fake.add_user("tok-beta", "Beta")
    cid = fake.add_collection("Engineering")
    fake.add_doc("Spec", "hello", cid)
    root = clean_env / ".hermes" / "profiles"
    return {
        "alpha": make_profile(root / "alpha", fake.url, "tok-alpha"),
        "beta": make_profile(root / "beta", fake.url, "tok-beta"),
        "gamma": (root / "gamma"),
    }


def tokens_used(fake):
    return [t for _, t, _ in fake.requests]


def test_tools_use_each_profiles_own_token(fake, monkeypatch, clean_env):
    homes = setup_two(fake, clean_env)
    monkeypatch.setenv("OUTLINE_URL", fake.url)  # process environment: never read by the plugin
    monkeypatch.setenv("OUTLINE_API_TOKEN", "tok-ambient")
    for name in ("alpha", "beta"):
        fake.requests.clear()
        use(monkeypatch, homes[name])
        st = json.loads(tools.outline_status({}))
        assert st["user"] == name.capitalize()
        assert set(tokens_used(fake)) == {f"tok-{name}"}

    use(monkeypatch, homes["gamma"])
    fake.requests.clear()
    out = json.loads(tools.outline_search({"query": "hello"}))
    assert out["kind"] == "not_configured" and "'gamma'" in out["error"] and fake.requests == []
    assert not tools.read_available() and not tools.status_available()


def test_a_profile_with_a_url_but_no_key(fake, monkeypatch, clean_env):
    use(monkeypatch, make_profile(clean_env / ".hermes" / "profiles" / "half", fake.url, ""))
    assert tools.status_available() and not tools.read_available()
    out = json.loads(tools.outline_status({}))
    assert out["kind"] == "not_configured" and "OUTLINE_API_TOKEN" in out["error"]


def run_cli(capsys, *args):
    rc = cli.run(list(args))
    out = capsys.readouterr()
    return rc, out.out, out.err


def test_cli_uses_the_profile_it_runs_under(fake, monkeypatch, clean_env, capsys):
    homes = setup_two(fake, clean_env)
    for name in ("alpha", "beta"):
        use(monkeypatch, homes[name])
        fake.requests.clear()
        rc, out, err = run_cli(capsys, "status", "--json")
        assert rc == 0, err
        assert json.loads(out)["user"] == name.capitalize()
        assert set(tokens_used(fake)) == {f"tok-{name}"} and f"tok-{name}" not in out + err
    use(monkeypatch, homes["gamma"])
    fake.requests.clear()
    rc, out, err = run_cli(capsys, "search", "hello")
    assert rc == 5 and "not configured" in err and fake.requests == []


def test_cli_document_round_trip(fake, monkeypatch, clean_env, tmp_path, capsys):
    homes = setup_two(fake, clean_env)
    a = homes["alpha"]
    use(monkeypatch, a)
    monkeypatch.setenv("HERMES_SESSION_PLATFORM", "slack")
    src = tmp_path / "spec.md"
    src.write_text("# Checkout\n\nv1\n")
    rc, out, err = run_cli(capsys, "create", "--title", "Checkout", "--collection", "Engineering", "--file", str(src))
    assert rc == 0, err
    doc = json.loads(out)
    rc, out, err = run_cli(capsys, "create", "--title", "Checkout", "--collection", "Engineering", "--file", str(src))
    assert rc == 4 and doc["id"] in err

    md = tmp_path / "out.md"
    rc, out, _ = run_cli(capsys, "get", doc["id"], "--out", str(md))
    assert md.read_text() == "# Checkout\n\nv1\n" and json.loads(out)["revision"] == 1

    md.write_text("# Checkout\n\nv2\n")
    assert run_cli(capsys, "update", doc["id"], "--file", str(md))[0] == 4
    assert run_cli(capsys, "update", doc["id"], "--file", str(md), "--revision", "1")[0] == 0
    assert run_cli(capsys, "update", doc["id"], "--file", str(md), "--revision", "1")[0] == 3
    assert run_cli(capsys, "update", doc["id"], "--title", "Checkout API")[0] == 0
    assert fake.docs[doc["id"]]["text"] == "# Checkout\n\nv2\n"  # an empty stdin never wiped it

    log = [json.loads(line) for line in (a / "plugin-data" / "outline" / "audit.log").read_text().splitlines()]
    assert log and all(e["via"] == "cli" and e["by"] == {"profile": "alpha", "platform": "slack"} for e in log)


def test_cli_exits_with_its_code(monkeypatch, clean_env):
    use(monkeypatch, clean_env / ".hermes" / "profiles" / "none")
    with pytest.raises(SystemExit) as info:
        cli.handle(cli.build_parser().parse_args(["collections"]))
    assert info.value.code == 5


class Ctx(conftest.FakeHermes):
    def __init__(self, root):
        super().__init__(root)
        self.tools, self.skills, self.cli = {}, {}, {}

    def register_tool(self, **kw):
        self.tools[kw["name"]] = kw

    def register_skill(self, name, path, description=""):
        self.skills[name] = Path(path)

    def register_cli_command(self, **kw):
        self.cli[kw["name"]] = kw


def test_register_and_manifest(tmp_path):
    ctx = Ctx(tmp_path)
    hermes_outline.register(ctx)
    manifest = yaml.safe_load((ROOT / "plugin.yaml").read_text())
    assert manifest["name"] == "outline" and manifest["kind"] == "standalone"
    assert manifest["manifest_version"] == 2 and manifest["requires_hermes"].startswith(">=")
    assert sorted(manifest["provides_tools"]) == sorted(ctx.tools)
    assert manifest["config_schema"] == account.SETTINGS
    assert all(kw["toolset"] == "outline" and kw["schema"]["name"] == n for n, kw in ctx.tools.items())
    assert ctx.skills["outline"].is_file() and "outline" in ctx.cli
    assert (ROOT / "subagent-skills" / "outline" / "SKILL.md").read_text().startswith("---\nname: outline-docs\n")
    assert account._CTX is ctx
    parser = argparse.ArgumentParser()
    ctx.cli["outline"]["setup_fn"](parser)
    assert parser.parse_args(["get", "abc", "--out", "x.md"]).outline_command == "get"


def test_handlers_record_the_session(fake, monkeypatch, clean_env):
    fake_hermes = conftest.hermes()
    ctx = Ctx(clean_env)
    hermes_outline.register(ctx)
    account.bind(fake_hermes)
    fake.add_user("tok-ops", "Ops")
    fake.add_collection("Engineering")
    home = make_profile(clean_env / ".hermes" / "profiles" / "ops", fake.url, "tok-ops")
    use(monkeypatch, home)
    out = json.loads(ctx.tools["outline_create"]["handler"](
        {"title": "S", "text": "t", "collection": "Engineering"}, task_id="t", session_id="sess-42"))
    assert out.get("id"), out
    entry = json.loads((home / "plugin-data" / "outline" / "audit.log").read_text().splitlines()[-1])
    assert entry["by"] == {"profile": "ops", "session": "sess-42"}


def test_setup_saves_settings_and_the_key(fake, monkeypatch, clean_env, capsys):
    fake.add_user("tok-new", "New")
    use(monkeypatch, clean_env / ".hermes" / "profiles" / "new")
    answers = iter([fake.url, "Engineering"])
    monkeypatch.setattr("builtins.input", lambda prompt="": next(answers))
    monkeypatch.setattr(cli.getpass, "getpass", lambda prompt="": "tok-new")
    saved = {}

    def save(name, value):
        saved[name] = value
        conftest.hermes().secrets.setdefault("new", {})[name] = value
        return True

    monkeypatch.setattr(cli, "_save_secret", save)
    fake.add_collection("Engineering")
    assert cli.cmd_setup() == 0
    assert conftest.hermes().settings["new"] == {"url": fake.url, "collections": "Engineering"}
    assert saved == {"OUTLINE_API_TOKEN": "tok-new"}
    assert "tok-new" not in capsys.readouterr().out


def test_install_subagent_skill(tmp_path):
    assert cli.cmd_install_subagent_skill([tmp_path / "skills"]) == 0
    assert (tmp_path / "skills" / "outline-docs" / "SKILL.md").is_file()
    assert cli.cmd_install_subagent_skill([tmp_path / "skills"]) == 0  # ours: replaced


def test_install_subagent_skill_leaves_a_foreign_skill_alone(tmp_path):
    other = tmp_path / "skills" / "outline-docs"
    other.mkdir(parents=True)
    (other / "SKILL.md").write_text("---\nname: outline-docs\n---\nsomeone else's\n")
    assert cli.cmd_install_subagent_skill([tmp_path / "skills"]) == 1
    assert "someone else's" in (other / "SKILL.md").read_text()
    assert cli.cmd_install_subagent_skill([tmp_path / "skills"], force=True) == 0
    assert "source: hermes-outline" in (other / "SKILL.md").read_text()

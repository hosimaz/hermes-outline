"""Two profiles, two accounts: through the tools AND through outline-cli as a
terminal child would run it. Plus registration and the manifest."""
from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import yaml
from conftest import make_profile, use

from hermes_outline import plugin, tools

ROOT = Path(__file__).resolve().parent.parent
CLI = ROOT / "bin" / "outline-cli"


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
    monkeypatch.setenv("OUTLINE_URL", fake.url)          # the gateway's ambient account
    monkeypatch.setenv("OUTLINE_API_TOKEN", "tok-ambient")
    for name in ("alpha", "beta"):
        fake.requests.clear()
        use(monkeypatch, homes[name])
        st = json.loads(tools.outline_status({}))
        assert st["user"] == name.capitalize()
        assert set(tokens_used(fake)) == {f"tok-{name}"}

    homes["gamma"].mkdir(parents=True)
    use(monkeypatch, homes["gamma"])
    fake.requests.clear()
    out = json.loads(tools.outline_search({"query": "hello"}))
    assert out["kind"] == "not_configured" and fake.requests == []
    assert not tools.read_available()


def run_cli(home, *args, extra_env=None):
    env = {"PATH": os.environ.get("PATH", ""), "HOME": str(home.parents[2] if "profiles" in str(home) else home.parent),
           "HERMES_HOME": str(home), "OUTLINE_URL": "http://127.0.0.1:1", "OUTLINE_API_TOKEN": "tok-ambient"}
    env.update(extra_env or {})
    return subprocess.run([sys.executable, str(CLI), *args], env=env, capture_output=True, text=True, timeout=60)


def test_cli_uses_the_profile_of_hermes_home(fake, clean_env):
    homes = setup_two(fake, clean_env)
    for name in ("alpha", "beta"):
        fake.requests.clear()
        out = run_cli(homes[name], "status", "--json")
        assert out.returncode == 0, out.stderr
        assert json.loads(out.stdout)["user"] == name.capitalize()
        assert set(tokens_used(fake)) == {f"tok-{name}"}
        assert f"tok-{name}" not in out.stdout + out.stderr

    homes["gamma"].mkdir(parents=True)
    fake.requests.clear()
    out = run_cli(homes["gamma"], "search", "hello")
    assert out.returncode == 5 and "not configured" in out.stderr and fake.requests == []


def test_cli_document_round_trip(fake, clean_env, tmp_path):
    homes = setup_two(fake, clean_env)
    a = homes["alpha"]
    src = tmp_path / "spec.md"
    src.write_text("# Checkout\n\nv1\n")
    made = run_cli(a, "create", "--title", "Checkout", "--collection", "Engineering", "--file", str(src))
    assert made.returncode == 0, made.stderr
    doc = json.loads(made.stdout)
    dup = run_cli(a, "create", "--title", "Checkout", "--collection", "Engineering", "--file", str(src))
    assert dup.returncode == 4 and doc["id"] in dup.stderr

    out = tmp_path / "out.md"
    got = run_cli(a, "get", doc["id"], "--out", str(out))
    meta = json.loads(got.stdout)
    assert out.read_text() == "# Checkout\n\nv1\n" and meta["revision"] == 1

    out.write_text("# Checkout\n\nv2\n")
    no_rev = run_cli(a, "update", doc["id"], "--file", str(out))
    assert no_rev.returncode == 4
    ok = run_cli(a, "update", doc["id"], "--file", str(out), "--revision", "1")
    assert ok.returncode == 0, ok.stderr
    stale = run_cli(a, "update", doc["id"], "--file", str(out), "--revision", "1")
    assert stale.returncode == 3

    title_only = run_cli(a, "update", doc["id"], "--title", "Checkout API")
    assert title_only.returncode == 0
    assert fake.docs[doc["id"]]["text"] == "# Checkout\n\nv2\n"  # an empty stdin never wiped it

    log = (a / "outline" / "audit.log").read_text().splitlines()
    assert all(json.loads(line)["via"] == "cli" for line in log)


def test_register_and_manifest():
    class Ctx:
        def __init__(self):
            self.tools, self.skills, self.cli = {}, {}, {}

        def register_tool(self, **kw):
            self.tools[kw["name"]] = kw

        def register_skill(self, name, path, description=""):
            self.skills[name] = Path(path)

        def register_cli_command(self, **kw):
            self.cli[kw["name"]] = kw

    ctx = Ctx()
    plugin.register(ctx)
    manifest = yaml.safe_load((ROOT / "plugin.yaml").read_text())
    assert manifest["name"] == "outline" and manifest["kind"] == "standalone"
    assert sorted(manifest["provides_tools"]) == sorted(ctx.tools)
    assert all(kw["toolset"] == "outline" and kw["schema"]["name"] == n for n, kw in ctx.tools.items())
    assert ctx.skills["outline"].is_file() and "outline" in ctx.cli
    assert (ROOT / "subagent-skills" / "outline" / "SKILL.md").read_text().startswith("---\nname: outline-docs\n")

    class Bare:
        pass

    plugin.register(Bare())  # an older Hermes without these hooks must not break


def test_install_cli_and_subagent_skill(tmp_path):
    assert plugin.cmd_install_cli(tmp_path / "bin") == 0
    assert (tmp_path / "bin" / "outline-cli").resolve() == CLI.resolve()
    assert plugin.cmd_install_subagent_skill([tmp_path / "skills"]) == 0
    assert (tmp_path / "skills" / "outline-docs" / "SKILL.md").is_file()
    assert plugin.cmd_install_subagent_skill([tmp_path / "skills"]) == 0  # ours: replaced


def test_install_subagent_skill_leaves_a_foreign_skill_alone(tmp_path):
    other = tmp_path / "skills" / "outline-docs"
    other.mkdir(parents=True)
    (other / "SKILL.md").write_text("---\nname: outline-docs\n---\nsomeone else's\n")
    assert plugin.cmd_install_subagent_skill([tmp_path / "skills"]) == 1
    assert "someone else's" in (other / "SKILL.md").read_text()
    assert plugin.cmd_install_subagent_skill([tmp_path / "skills"], force=True) == 0
    assert "hermes-outline" in (other / "SKILL.md").read_text()

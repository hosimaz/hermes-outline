"""Plugin registration: agent tools, the skill, and ``hermes outline …``."""
from __future__ import annotations

import argparse
import getpass
import json
import os
import shutil
import sys
from pathlib import Path

from . import account
from .tools import SCHEMAS, TOOLS, TOOLSET

PLUGIN_DIR = Path(__file__).resolve().parent
SKILL_PATH = PLUGIN_DIR / "skills" / "outline" / "SKILL.md"
SUBAGENT_SKILL_DIR = PLUGIN_DIR / "subagent-skills" / "outline"
CLI_PATH = PLUGIN_DIR / "bin" / "outline-cli"


def _register_tools(ctx) -> None:
    register_tool = getattr(ctx, "register_tool", None)
    if not callable(register_tool):
        return
    for name, handler, available, emoji in TOOLS:
        schema = SCHEMAS[name]
        try:
            register_tool(name=name, toolset=TOOLSET, schema=schema, handler=handler, check_fn=available,
                          description=schema["description"], emoji=emoji)
        except Exception:  # one tool failing must not take the others down
            pass


def _register_skill(ctx) -> None:
    register_skill = getattr(ctx, "register_skill", None)
    if callable(register_skill) and SKILL_PATH.exists():
        try:
            register_skill(name="outline", path=SKILL_PATH,
                           description="Work with the team's Outline wiki safely: search, read, write, comment.")
        except Exception:
            pass


def _register_cli(ctx) -> None:
    register_cli_command = getattr(ctx, "register_cli_command", None)
    if callable(register_cli_command):
        try:
            register_cli_command(name="outline", help="Set up and check this profile's Outline account",
                                 setup_fn=register_cli, handler_fn=dispatch,
                                 description="Each Hermes profile has its own Outline account. "
                                             "Use `hermes -p <profile> outline …` for a named profile.")
        except Exception:
            pass


def register(ctx) -> None:
    _register_tools(ctx)
    _register_skill(ctx)
    _register_cli(ctx)


# --------------------------------------------------------------------------- #
# hermes outline …
# --------------------------------------------------------------------------- #
def register_cli(parser: argparse.ArgumentParser) -> None:
    sub = parser.add_subparsers(dest="outline_command")
    st = sub.add_parser("status", help="Show this profile's account and test the token")
    st.add_argument("--json", action="store_true")
    sub.add_parser("setup", help="Configure this profile's Outline account")
    ic = sub.add_parser("install-cli", help="Put outline-cli on PATH")
    ic.add_argument("--bin-dir", default=str(Path.home() / ".local" / "bin"))
    sk = sub.add_parser("install-subagent-skill",
                        help="Copy the sub-agent skill (outline-cli usage) for Claude Code / Codex")
    sk.add_argument("--dest", action="append",
                    help="skills folder (repeatable; default ~/.claude/skills)")
    sk.add_argument("--force", action="store_true", help="replace an outline-docs skill this plugin did not install")


def dispatch(args: argparse.Namespace) -> int:
    cmd = getattr(args, "outline_command", None) or "status"
    if cmd == "setup":
        rc = cmd_setup()
    elif cmd == "install-cli":
        rc = cmd_install_cli(Path(args.bin_dir))
    elif cmd == "install-subagent-skill":
        rc = cmd_install_subagent_skill([Path(d) for d in (args.dest or [str(Path.home() / ".claude" / "skills")])],
                                        force=getattr(args, "force", False))
    else:
        rc = cmd_status(getattr(args, "json", False))
    if rc:
        sys.exit(rc)  # Hermes ignores a plugin command's return value
    return rc


def cmd_status(as_json: bool = False) -> int:
    from .cli import run

    return run(["status"] + (["--json"] if as_json else []))


def _save_env(home: Path, key: str, value: str) -> None:
    try:
        from hermes_cli.config import save_env_value  # type: ignore

        save_env_value(key, value)
        return
    except Exception:
        pass
    path = home / ".env"
    lines = path.read_text(encoding="utf-8").splitlines() if path.exists() else []
    out, done = [], False
    for line in lines:
        stripped = line.strip()
        if stripped.startswith(f"{key}=") or stripped.startswith(f"export {key}="):
            if not done:
                out.append(f"{key}={value}")
                done = True
            continue
        out.append(line)
    if not done:
        out.append(f"{key}={value}")
    home.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(out) + "\n", encoding="utf-8")
    os.chmod(path, 0o600)


def _write_private(path: Path, data: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    os.chmod(path.parent, 0o700)
    fd = os.open(str(path), os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as fh:
        fh.write(data)
    os.chmod(path, 0o600)


def cmd_setup() -> int:
    home = account.active_home()
    print(f"Outline account for the Hermes profile at {home}")
    print("Use an Outline user made for this agent (Settings -> API & Apps -> New API key).\n")
    url = input("Outline URL (e.g. https://docs.example.com): ").strip().rstrip("/")
    if not url.startswith(("https://", "http://")):
        print("The URL must start with https://", file=sys.stderr)
        return 1
    token = getpass.getpass("API key: ").strip()
    if not token:
        print("An API key is required.", file=sys.stderr)
        return 1
    collections = input("Collections the agent may use (comma-separated names; empty = all it can see): ").strip()
    _write_private(home / "outline" / "token", token + "\n")
    _save_env(home, "OUTLINE_URL", url)
    _save_env(home, "OUTLINE_API_TOKEN_FILE", "outline/token")
    if collections:
        _save_env(home, "OUTLINE_COLLECTIONS", collections)
    print(f"\nSaved. The key is in {home / 'outline' / 'token'} (readable only by you). Testing…\n")
    from . import profile_env

    profile_env.invalidate_cache()
    return cmd_status()


def cmd_install_cli(bin_dir: Path) -> int:
    bin_dir = bin_dir.expanduser()
    bin_dir.mkdir(parents=True, exist_ok=True)
    link = bin_dir / "outline-cli"
    if link.is_symlink() or link.exists():
        link.unlink()
    os.chmod(CLI_PATH, 0o755)
    link.symlink_to(CLI_PATH)
    print(f"{link} -> {CLI_PATH}")
    if shutil.which("outline-cli") is None:
        print(f"Note: {bin_dir} is not on PATH yet.")
    print("One install serves every profile: outline-cli uses the account of the profile ($HERMES_HOME) "
          "it runs under.")
    return 0


def cmd_install_subagent_skill(dests, force: bool = False) -> int:
    for dest in dests:
        target = dest.expanduser() / "outline-docs"
        if target.exists():
            ours = "hermes-outline" in (target / "SKILL.md").read_text(encoding="utf-8", errors="replace") \
                if (target / "SKILL.md").exists() else False
            if not ours and not force:
                print(f"{target} exists and was not installed by this plugin; leaving it alone "
                      "(re-run with --force to replace it)", file=sys.stderr)
                return 1
            shutil.rmtree(target)
        shutil.copytree(SUBAGENT_SKILL_DIR, target)
        print(f"installed {target}")
    return 0


def _print_json(data) -> None:  # pragma: no cover - convenience
    print(json.dumps(data, indent=2))

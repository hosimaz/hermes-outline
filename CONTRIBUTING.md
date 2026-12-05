# Contributing

Thanks for helping. Bug reports, fixes and well-scoped features are welcome.

## Before you start

- For anything larger than a small fix, open an issue first so we can agree on
  the approach.
- **Zero core edits.** The plugin talks to Hermes only through the plugin API
  (`ctx.register_tool`, `ctx.register_skill`, `ctx.register_cli_command`).
- **The key stays out of everything.** No tool result, log line, error,
  command-line argument or child environment may carry the API key.
- **Standard library only.** The plugin runs in Hermes' environment and as
  `outline-cli` under any system Python 3.10+; add no dependencies.
- **One account per profile.** Never read credentials from a source shared by
  all profiles (process environment for a named profile, per-OS-user config).

## Running the tests

```bash
python -m venv .venv && . .venv/bin/activate
pip install -r requirements-dev.txt
python -m pytest
```

The suite never touches the network: `tests/conftest.py` runs a fake Outline.

Every behaviour change needs a test. A bug fix starts with a test that fails
without it.

## Pull requests

- Keep each PR to one change, and describe the user-visible effect.
- By contributing you agree that your contribution is licensed under the
  GNU General Public License v3.0 only, like the rest of the project.
- Add an entry to `CHANGELOG.md` and bump `version:` in `plugin.yaml` and
  `VERSION` in `client.py` (and the skills' front matter if they changed).
- Never commit real server URLs, API keys or user names: use
  `docs.example.com`, `alice`, `bob` and obviously fake ids.

## Security issues

Please don't open a public issue; see [SECURITY.md](SECURITY.md).

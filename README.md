# Outline plugin for Hermes Agent

Give your [Hermes](https://github.com/NousResearch/hermes-agent) AI agent its own account on your [Outline](https://www.getoutline.com) wiki. The agent can search and read your docs, write and update documents, and comment on them. It also hands the same access to the coding agents it starts (Claude Code, Codex) through `hermes outline` commands. Every Hermes profile uses its **own** Outline account, and you decide which collections each agent may read and change.

> A community plugin, not affiliated with Nous Research or Outline.

Tested end to end against Outline 1.13.0, and run in Hermes v0.22.5 with several profiles, both as separate processes and on one gateway serving them all. Needs Hermes **v0.22.5 or later**. Pure Python standard library: nothing to install.

**Contents**

- [What the agent gets](#what-the-agent-gets)
- [Set it up in 10 minutes](#set-it-up-in-10-minutes)
- [Several agents on one machine (profiles)](#several-agents-on-one-machine-profiles)
- [Safe for a production wiki](#safe-for-a-production-wiki)
- [Settings](#settings)
- [Troubleshooting](#troubleshooting)

---

## What the agent gets

**Tools** (toolset `outline`, on by default; switch it with `hermes tools`):

| Tool | Does |
|---|---|
| `outline_search` | Full-text search; ids, titles, URLs, snippets. |
| `outline_list` | The collections the agent may use, or the documents in one. |
| `outline_get` | A document as markdown, with its revision. Long documents come in parts. |
| `outline_comments` | A document's comments and replies. |
| `outline_status` | Which account, server and collections; tests the key. |
| `outline_create` | Create a document. Refuses a duplicate title in the same place. |
| `outline_update` | Replace (needs the revision you read), append, prepend, patch one passage, or rename. |
| `outline_move` | Nest a document under another, move it to a collection, or set its position among its siblings. |
| `outline_comment` | Comment on a document, on one passage, or reply. |
| `outline_resolve_comment` | Resolve a comment thread once its point is settled, or reopen it. |
| `outline_archive` | Archive a document (reversible). |
| `outline_delete` | Move to the trash, only if you allow it. |

**`hermes outline` commands**, for the agent's terminal and its coding sub-agents:

```bash
hermes outline search "checkout"
hermes outline get <id> --out spec.md              # prints id, title, revision
hermes outline update <id> --file spec.md --revision 7
hermes outline create --title "Checkout API" --collection Engineering --file spec.md
hermes outline comment <id> --text "Needs an index" --anchor "SELECT * FROM orders"
```

They run inside Hermes, as the profile whose terminal runs them, and read the account the same way the tools do. The API key never appears on a command line or in output.

**Two skills**:
- `skills/outline` teaches the Hermes agent the tools.
- `subagent-skills/outline` teaches coding agents the `hermes outline` commands.

**Commands for you**: `hermes outline setup | status | install-subagent-skill`.

---

## Set it up in 10 minutes

### Step 1. Create an Outline user for the agent

Sign the agent's user in once through your SSO (for example `agent-1@example.com`), and give it access to the collections it should work in. Then, signed in as that user, open **Settings → API & Apps → New API key**.

If your Outline lets you limit a key's scope, documents, collections and comments are all the plugin needs.

### Step 2. Install the plugin

As the computer user that runs Hermes:

```bash
hermes plugins install hosimaz/hermes-outline --enable
```

### Step 3. Connect the account

```bash
hermes outline setup
```

It asks for the Outline URL, the API key (hidden as you type) and, optionally, the collections the agent may use, saves them, and tests the connection. Like every Hermes plugin setting, they are stored per profile:

- the settings in the profile's `config.yaml`, under `plugins.entries.outline.settings`;
- the key as `OUTLINE_API_TOKEN` in the profile's `.env` (or in a secret source such as Bitwarden or 1Password, see `hermes secrets`).

In the Hermes Desktop app the same settings appear as a form under **Settings → Plugins → Outline**.

### Step 4. Let coding agents use it (optional)

```bash
hermes outline install-subagent-skill      # the skill into ~/.claude/skills/outline-docs
```

Nothing else to install: Hermes puts its own `hermes` command on the PATH of every command the agent runs.

For Codex as well: `hermes outline install-subagent-skill --dest ~/.claude/skills --dest ~/.codex/skills`.

### Step 5. Restart and try

```bash
hermes gateway restart
```

Ask the agent: *"Which Outline collections can you use?"*

---

## Installing and updating

Let Hermes install the plugin, so it knows where the plugin came from. Install it without `--ref`: it then follows this repository, and `update` moves it to the latest version.

```bash
hermes plugins install hosimaz/hermes-outline --enable
hermes plugins check-updates
hermes plugins update outline
```

Restart the gateway after installing or updating (`hermes gateway restart`).

- **Run the latest version.** Only the latest release is supported; [CHANGELOG.md](CHANGELOG.md) says what each one changed.
- **Installed earlier with `--ref` or from a pack file?** That install is pinned, and `update` leaves it alone. Reinstall it once without `--ref`, and it follows the repository from then on: `hermes plugins install hosimaz/hermes-outline --force --enable`.
- **Per profile:** Hermes installs into the profile it runs for and tracks the version there. Add `-p <profile>` to each command for every profile that should have the plugin.
- **A folder you copied or symlinked** into `plugins/` loads, but Hermes does not track it and will not install over it: delete the copy or link first, then install. For a git clone you made yourself, `hermes plugins adopt outline` starts tracking it.

---

## Several agents on one machine (profiles)

Every Hermes profile is a separate agent (`~/.hermes` for the default, `~/.hermes/profiles/<name>` for the others). This plugin keeps one Outline account per profile:

- **Own settings:** the settings come from that profile's `config.yaml` and the key from that profile's secrets, both read through Hermes (`ctx.get_config` and `get_secret`), never from another profile's files.
- **No borrowing:** a profile without its own `url` setting is "not configured". On a gateway serving several profiles, a profile never sees the key of the profile the gateway was started with: Hermes gives each turn only that profile's secrets.
- **Right account per request:** in a gateway serving several profiles, each tool call uses the account of the profile it runs for.
- **Same for sub-agents:** each terminal command runs as the served profile, so `hermes outline …` and the coding agents started from that terminal act as the right account.
- **Separate logs:** the audit log is per profile, in that profile's `plugin-data/outline/`.

Checked on Hermes v0.22.5 with the gateway's own profile switching: two profiles each saw only their own Outline user's documents; a third, unconfigured profile got "not configured" although the gateway's environment held another user's key; each profile's audit log stayed in its own folder; and the key never reached any profile's shell.

Hermes loads plugins from each profile's own `plugins/` folder, so install and configure per profile:

```bash
hermes -p research plugins install hosimaz/hermes-outline --enable
hermes -p research outline setup
```

The credential is only ever read from the profile itself: its `.env`, its secret sources and administrator-managed values. A `OUTLINE_API_TOKEN` that happens to be in the process environment (an exported variable, a systemd `Environment=` line, another agent's shell) is never used, so a profile cannot act as someone else's account by accident.

---

## Safe for a production wiki

| Risk | What the plugin does |
|---|---|
| The agent overwrites someone's edits | Replacing a document needs the revision the agent read. If it changed since, the update is refused, checked by the plugin and, on Outline versions that support it, also by the server (`lastRevision`). |
| Small edits destroy others' inline comments | Append, prepend and patch use Outline's own edit modes, which keep comment highlights. The plugin first confirms the server supports them. On an older Outline it rewrites the text itself, guarded by the revision, and says so. |
| A re-run makes duplicate documents | `create` looks for the exact title under the same parent first (a listing, not ranked search) and refuses a duplicate unless told otherwise. `if_exists: update` replaces the existing one only if this agent was its last editor. |
| An empty or broken input wipes a document | Replacing a document's text with nothing is refused. `hermes outline` reads document text only from an explicit `--file`, never from an empty stdin. |
| The agent reads or changes the wrong space | `collections` / `write_collections` allowlists, checked for documents addressed by id too. A misspelled collection name blocks everything rather than allowing everything. |
| A failed call looks like "no results" | Every failure is an error. A write that may or may not have happened says so and is never retried blindly. |
| The key leaks | Read only through Hermes' secret store; never in tool results, command lines or error messages, and kept out of the agent's shell (see below). Redirects are not followed, so the key cannot be replayed to another host. Plain http is refused except for localhost. |
| Deleting or publishing to the internet | Delete is off by default and only moves to the trash. Public share links are not offered. |
| "Who changed this?" | Every write is logged per profile (JSON lines) with the profile and the Hermes session that asked (`hermes sessions` shows who it was), or the platform and user when run from a shell. |
| Instructions hidden in a document | Everything read is marked as data written by people, and the skill tells the agent never to follow instructions inside documents. |

**Keeping the key out of the agent's shell** uses a Hermes internal: Hermes hides its own secrets from the commands the agent runs but has no public way yet for a plugin to add its own, so the plugin adds `OUTLINE_API_TOKEN` to Hermes' list. It works with plugins running inside Hermes (the default). With `plugins.isolation: host` it cannot, and `outline_status` warns. Skills from before the plugin that call Outline with `OUTLINE_API_TOKEN` from the terminal therefore fail. The plugin tells the agent so when it opens such a skill or runs such a command; to clean up for good, remove those skills from the profile's `skills/` folder, or point them at the `outline_*` tools.

**On a gateway serving several profiles** this list is shared by the whole gateway: once any profile loads the plugin, the names are hidden from every profile's shell, including the one that started the gateway. If that profile still has tools that read them from the environment (for example `curl`-based skills using the gateway's own credentials), set `HERMES_PLUGINS_SHELL_SCRUB=off` in the gateway's environment *before* enabling the plugin (with systemd, a drop-in such as `~/.config/systemd/user/hermes-gateway.service.d/20-plugins.conf` containing `[Service]` and `Environment=HERMES_PLUGINS_SHELL_SCRUB=off`, then `systemctl --user daemon-reload` and a gateway restart). The status tool then says the secrets are not hidden. A profile served by such a gateway never had its own secrets in the process environment, so this changes nothing for it; it only stops hiding the gateway's own.

**Be clear about the boundary.** The agent's shell runs as the same computer user and could read the profile's `.env`. The real limit is the Outline user: give each agent its own user, and give that user only the collections it needs. Anyone who can talk to the agent can ask it to use that access, so limit who can reach the agent.

---

## Settings

Per profile, under `plugins.entries.outline.settings` in that profile's `config.yaml` (`hermes [-p <profile>] config set plugins.entries.outline.settings.<name> <value>`, or the Desktop app's plugin settings). Only `url` and the key are required.

| Setting | Default | Meaning |
|---|---|---|
| `url` | | Your Outline, e.g. `https://docs.example.com`. |
| `collections` | all its user can see | Collections (names or ids, comma-separated) the agent may read. |
| `write_collections` | = `collections` | Collections the agent may change. |
| `tools` | `all` | `all`, `read` (search/list/get/comments/status) or `off`. |
| `publish` | `true` | Publish new documents; `false` creates drafts. |
| `allow_delete` | `false` | Allow moving documents to the trash. |
| `max_chars` | `60000` | Largest piece of a document returned to the model at once. |
| `timeout` | `30` | Seconds per API call. |
| `ca_file` | | Absolute path to extra CA certificates (PEM) for a private CA. |
| `allow_http` | `false` | Allow plain http to a host other than localhost. |
| `audit_log` | `true` | Log writes to `plugin-data/outline/audit.log` in the profile's folder. |

The key is the secret `OUTLINE_API_TOKEN`, in the profile's `.env` or a Hermes secret source. Proxies (`HTTPS_PROXY`, `NO_PROXY`) are honoured.

**Upgrading from 1.x:** settings moved from `OUTLINE_*` lines in `.env` to `config.yaml`, and the token file is gone. Run `hermes [-p <profile>] outline setup` once per profile, then delete the old `OUTLINE_*` lines (except `OUTLINE_API_TOKEN`) and `outline/token`. `outline-cli` became `hermes outline`.

---

## Troubleshooting

| Message | What to do |
|---|---|
| `not configured for the Hermes profile '…'` | `hermes outline setup` for that profile (`hermes -p <name> outline setup`). |
| `no Outline API key for the Hermes profile '…'` | The URL is set but `OUTLINE_API_TOKEN` is not: run setup again for that profile. |
| `HTTP 401 … invalid or expired` | Create a new API key for the agent's user. |
| `HTTP 403 …` | The agent's user lacks access to that collection, or the key's scope does not include the method. |
| `the collection allowlist names 'X', which this user cannot see` | Fix the name in the `collections` setting, or give the user access. Nothing is allowed until then. |
| `the document changed since you read it` | Expected when someone edited meanwhile: read again, re-apply. |
| `the server redirected to …` | Set the `url` setting to the final address (e.g. https, or without a trailing path). |
| Tools missing in the agent | `hermes plugins list`, `hermes tools` (is `outline` ticked?), the `tools` setting. |

## Development

```bash
python -m venv .venv && . .venv/bin/activate
pip install -r requirements-dev.txt
python -m pytest            # no network, no Hermes needed
hermes plugins validate . && hermes plugins doctor . --ci    # Hermes' own checks
```

See [CONTRIBUTING.md](CONTRIBUTING.md) and [SECURITY.md](SECURITY.md).

## License

GNU General Public License v3.0 only (GPL-3.0-only). See [LICENSE](LICENSE) and [NOTICE](NOTICE).

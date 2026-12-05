# Outline plugin for Hermes Agent

Give your [Hermes](https://github.com/NousResearch/hermes-agent) AI agent its own account on your [Outline](https://www.getoutline.com) wiki. The agent can search and read your docs, write and update documents, and comment on them. It also hands the same access to the coding agents it starts (Claude Code, Codex) through a small command, `outline-cli`. Every Hermes profile uses its **own** Outline account, and you decide which collections each agent may read and change.

> A community plugin, not affiliated with Nous Research or Outline.

Tested end to end against Outline 1.13.0, installed and run in Hermes v0.18.2, with the per-profile account resolution checked against Hermes v0.22.5's own profile-scope code. Pure Python standard library: nothing to install.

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
| `outline_move` | Nest a document under another, or move it to a collection. |
| `outline_comment` | Comment on a document, on one passage, or reply. |
| `outline_archive` | Archive a document (reversible). |
| `outline_delete` | Move to the trash, only if you allow it. |

**`outline-cli`**, for the agent's terminal and its coding sub-agents:

```bash
outline-cli search "checkout"
outline-cli get <id> --out spec.md                 # prints id, title, revision
outline-cli update <id> --file spec.md --revision 7
outline-cli create --title "Checkout API" --collection Engineering --file spec.md
outline-cli comment <id> --text "Needs an index" --anchor "SELECT * FROM orders"
```

It finds the account itself. The API key never appears on a command line or in output.

**Two skills**:
- `skills/outline` teaches the Hermes agent the tools.
- `subagent-skills/outline` teaches coding agents `outline-cli`.

**A command for you**: `hermes outline setup | status | install-cli | install-subagent-skill`.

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

It asks for the Outline URL, the API key and, optionally, the collections the agent may use. The key is stored in `~/.hermes/outline/token`, readable only by you. The settings go into `~/.hermes/.env`, and the command tests the connection.

### Step 4. Let coding agents use it (optional)

```bash
hermes outline install-cli                 # outline-cli into ~/.local/bin
hermes outline install-subagent-skill      # the skill into ~/.claude/skills/outline-docs
```

For Codex as well: `hermes outline install-subagent-skill --dest ~/.claude/skills --dest ~/.codex/skills`.

### Step 5. Restart and try

```bash
hermes gateway restart
```

Ask the agent: *"Which Outline collections can you use?"*

**Updating later:** `hermes plugins update outline`, then restart the gateway.

---

## Several agents on one machine (profiles)

Every Hermes profile is a separate agent (`~/.hermes` for the default, `~/.hermes/profiles/<name>` for the others). This plugin keeps one Outline account per profile:

- **Own settings:** all `OUTLINE_*` settings come from that profile's own `.env`. Relative paths (`outline/token`) are relative to that profile's folder.
- **No borrowing:** a named profile without its own `OUTLINE_URL` is "not configured". It never borrows the account the gateway process was started with. Only the default profile may also use the process environment.
- **Right account per request:** in a gateway serving several profiles, each tool call uses the account of the profile it runs for.
- **Same for sub-agents:** Hermes gives each terminal command the served profile's `HERMES_HOME`, so `outline-cli` and the coding agents started from that terminal act as the right account.
- **Separate logs:** the audit log is per profile.

Hermes loads plugins from each profile's own `plugins/` folder, so install and configure per profile:

```bash
hermes -p research plugins install hosimaz/hermes-outline --enable
hermes -p research outline setup
```

One `outline-cli` on PATH serves every profile.

---

## Safe for a production wiki

| Risk | What the plugin does |
|---|---|
| The agent overwrites someone's edits | Replacing a document needs the revision the agent read. If it changed since, the update is refused, checked by the plugin and, on Outline versions that support it, also by the server (`lastRevision`). |
| Small edits destroy others' inline comments | Append, prepend and patch use Outline's own edit modes, which keep comment highlights. The plugin first confirms the server supports them. On an older Outline it rewrites the text itself, guarded by the revision, and says so. |
| A re-run makes duplicate documents | `create` looks for the exact title under the same parent first (a listing, not ranked search) and refuses a duplicate unless told otherwise. `if_exists: update` replaces the existing one only if this agent was its last editor. |
| An empty or broken input wipes a document | Replacing a document's text with nothing is refused. `outline-cli` reads document text only from an explicit `--file`, never from an empty stdin. |
| The agent reads or changes the wrong space | `OUTLINE_COLLECTIONS` / `OUTLINE_WRITE_COLLECTIONS` allowlists, checked for documents addressed by id too. A misspelled collection name blocks everything rather than allowing everything. |
| A failed call looks like "no results" | Every failure is an error. A write that may or may not have happened says so and is never retried blindly. |
| The key leaks | The key is never in tool results, command lines or error messages. It is kept out of the agent's shell: stored as a file (the default with `hermes outline setup`), and, if set as `OUTLINE_API_TOKEN=` in `.env`, added to Hermes' own list of secrets stripped from spawned processes (`status` warns about that form). Redirects are not followed, so the key cannot be replayed to another host. Plain http is refused except for localhost. |
| Deleting or publishing to the internet | Delete is off by default and only moves to the trash. Public share links are not offered. |
| "Who changed this?" | Every write is logged per profile (JSON lines), with who asked when known. |
| Instructions hidden in a document | Everything read is marked as data written by people, and the skill tells the agent never to follow instructions inside documents. |

**Be clear about the boundary.** The agent can read its own key file from its terminal. The real limit is the Outline user: give each agent its own user, and give that user only the collections it needs. Anyone who can talk to the agent can ask it to use that access, so limit who can reach the agent.

---

## Settings

All in the profile's `.env`. Only the first two are needed.

| Setting | Default | Meaning |
|---|---|---|
| `OUTLINE_URL` | | Your Outline, e.g. `https://docs.example.com`. |
| `OUTLINE_API_TOKEN_FILE` or `OUTLINE_API_TOKEN` | | The agent user's API key: a file (recommended, must be `chmod 600`) or the value. |
| `OUTLINE_COLLECTIONS` | all its user can see | Collections (names or ids, comma-separated) the agent may read. |
| `OUTLINE_WRITE_COLLECTIONS` | = `OUTLINE_COLLECTIONS` | Collections the agent may change. |
| `OUTLINE_TOOLS` | `all` | `all`, `read` (search/list/get/comments/status) or `off`. |
| `OUTLINE_PUBLISH` | `true` | Publish new documents; `false` creates drafts. |
| `OUTLINE_ALLOW_DELETE` | `false` | Allow moving documents to the trash. |
| `OUTLINE_MAX_CHARS` | `60000` | Largest piece of a document returned to the model at once. |
| `OUTLINE_TIMEOUT` | `30` | Seconds per API call. |
| `OUTLINE_CA_FILE` | | Extra CA certificates (PEM) for a private CA. |
| `OUTLINE_ALLOW_HTTP` | `false` | Allow plain http to a host other than localhost. |
| `OUTLINE_AUDIT_LOG` | `outline/audit.log` | Where writes are logged; `off` disables. |

Proxies (`HTTPS_PROXY`, `NO_PROXY`) are honoured.

---

## Troubleshooting

| Message | What to do |
|---|---|
| `not configured for this Hermes profile` | `hermes outline setup` for that profile (`hermes -p <name> outline setup`). |
| `HTTP 401 … invalid or expired` | Create a new API key for the agent's user. |
| `HTTP 403 …` | The agent's user lacks access to that collection, or the key's scope does not include the method. |
| `the collection allowlist names 'X', which this user cannot see` | Fix the name in `OUTLINE_COLLECTIONS`, or give the user access. Nothing is allowed until then. |
| `the document changed since you read it` | Expected when someone edited meanwhile: read again, re-apply. |
| `the server redirected to …` | Set `OUTLINE_URL` to the final address (e.g. https, or without a trailing path). |
| `is readable by other users; run: chmod 600 …` | Do that. |
| Tools missing in the agent | `hermes plugins list`, `hermes tools` (is `outline` ticked?), `OUTLINE_TOOLS`. |

## Development

```bash
python -m venv .venv && . .venv/bin/activate
pip install -r requirements-dev.txt
python -m pytest            # no network, no Hermes needed
```

See [CONTRIBUTING.md](CONTRIBUTING.md) and [SECURITY.md](SECURITY.md).

## License

GNU General Public License v3.0 only (GPL-3.0-only). See [LICENSE](LICENSE) and [NOTICE](NOTICE).

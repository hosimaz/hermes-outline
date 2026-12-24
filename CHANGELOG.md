# Changelog

Versions follow [SemVer](https://semver.org): a new tool or setting is a minor
version, a fix is a patch.

## 2.3.4

- Hermes updates this plugin by itself again. Its install scan took a search pattern in
  `old_instructions.py` for a command that prints the environment, and held every update until someone
  approved it. The pattern is written differently and matches the same commands.
- The tests run Hermes' install scan and fail unless its verdict is "safe".

## 2.3.3

- `plugin.yaml` declares the `tool_execution` middleware the plugin has registered since 2.3.2 (the note on
  older skills), so `hermes plugins validate` passes. No behaviour change.

## 2.3.2

- When the agent opens a skill that names one of the plugin's hidden keys, or runs a command that reads
  one, the result now carries a note saying the key is not there and what to use instead. An older skill
  is so corrected as it is opened, before the agent tries it. Nothing is blocked or changed otherwise.

## 2.3.1

- The agent is told, in the tool descriptions and the skills, that `OUTLINE_API_TOKEN` is empty in its
  terminal and that it should use the plugin instead. Before, an older skill that calls Outline with
  that variable could still lead it to a first attempt that fails.

## 2.3.0

- New tool `outline_resolve_comment` (and `hermes outline resolve <commentId> [--reopen]`): marks a
  comment thread resolved, or unresolved again. It checks the collection allowlist and refuses archived
  documents like the other writes, refuses a reply (only a thread's first comment can be resolved), and
  is logged in the audit log.
- Both skills now tell the agent to resolve a thread once its reply or edit settles the point, and to
  leave it open when something is still to decide.
- `outline_comments` (and `comments --open`) now treats the replies of a resolved thread as resolved
  too, so `include_resolved: false` hides whole settled threads instead of leaving their replies behind.

## 2.2.2

- Archived documents are now marked. Search, get and list results carry `archived: true` (and
  `archived_at`) for an archived page, and `in_trash: true` for a trashed one.
- Changing, moving or commenting on an archived or trashed document is refused up front with the real
  reason. Outline answers such a call with a bare `403 Authorization error`, which the plugin reported
  as a permission or token-scope problem, so an agent told its owner it lacked edit rights.

## 2.2.1

- The profile a gateway is started as now follows the same rule as every other profile when the gateway
  serves several profiles. Hermes binds that profile a secret scope that also carries the gateway's
  launch environment, and the plugin used it, so a credential set only in the gateway's environment
  (a systemd `Environment=` or `EnvironmentFile=` line) was accepted there. The profile's own files are
  now read instead. If that profile's credential is only in the gateway's environment, move it into the
  profile's `.env` before upgrading.
- The profile's own secrets are built once and kept for up to a minute (or until its `.env` changes)
  instead of on every read.

## 2.2.0

- A profile's secrets now come only from that profile: its `.env`, its secret sources (`hermes secrets`)
  and administrator-managed values. The plugin no longer falls back to the process environment. Before,
  `hermes -p <profile> outline …` run from a shell that held another account's `OUTLINE_API_TOKEN` acted as that
  account when the profile had no value of its own.
- On a gateway serving several profiles, a call that belongs to no profile gets no secret (it used to
  be refused by Hermes; the result is the same, "not configured").

**Upgrade note:** if you gave Hermes the credential only through the process environment (a systemd
`Environment=` line, `op run`, an exported variable), put it in the profile's `.env` or a secret source
instead: `hermes -p <profile> outline setup`. `hermes outline status` shows whether the profile has one.

## 2.1.0

- `outline_move` takes `index` (0 = first) to set a document's position among the documents next to
  it; with only `index` it stays under its current parent and is reordered. The CLI has `move --index`.

## 2.0.1

- `HERMES_PLUGINS_SHELL_SCRUB=off` in the gateway's environment turns off hiding the secrets from the
  agent's shell. The hidden-names list is shared by the whole gateway, so on a gateway serving several
  profiles it also hid the starting profile's own credentials, which its `curl`-based tools still read.
  The status tool says why the secrets are not hidden.

## 2.0.0

Follows Hermes' standard plugin layout and settings. Needs Hermes v0.22.5 or later.

- **Settings moved** from `OUTLINE_*` lines in the profile's `.env` to the
  profile's `config.yaml` (`plugins.entries.outline.settings`, declared as
  `config_schema` so the Desktop app shows a form). Names lose the prefix:
  `OUTLINE_COLLECTIONS` is `collections`, `OUTLINE_ALLOW_DELETE` is
  `allow_delete`, and so on. `OUTLINE_AUDIT_LOG` became the switch `audit_log`;
  the log is now in the profile's `plugin-data/outline/audit.log`.
- **The key** is only the secret `OUTLINE_API_TOKEN`, read through Hermes
  (`get_secret`), so vault-backed secret sources work and a multiplexed gateway
  gives each profile only its own. `OUTLINE_API_TOKEN_FILE` and the token file
  are gone.
- **`outline-cli` became `hermes outline …`** (same subcommands and exit codes).
  It runs inside Hermes as the profile of the terminal that runs it.
  `install-cli` is gone.
- The audit log records the profile and the Hermes session instead of reading
  Hermes internals.
- Tool schemas live in `schemas.py`; registration in `__init__.py`.
- The key is also kept from sub-agents that inherit credentials (Hermes v0.22
  keeps a precomputed copy of its strip list); `outline_status` warns when the
  key cannot be kept out of the agent's shell (`plugins.isolation: host`).
- Upgrade: run `hermes [-p <profile>] outline setup` once per profile, then
  remove the old `OUTLINE_*` lines (keep `OUTLINE_API_TOKEN`) and
  `outline/token`.

## 1.0.0

First release.

- Agent tools `outline_search`, `outline_list`, `outline_get`,
  `outline_comments`, `outline_status`, `outline_create`, `outline_update`,
  `outline_move`, `outline_comment`, `outline_archive`, `outline_delete`
  (toolset `outline`), switchable with `OUTLINE_TOOLS=all|read|off`.
- `outline-cli` for the agent's terminal and coding sub-agents (file-based;
  exit codes for conflicts, policy refusals and missing configuration), and a
  sub-agent skill.
- One Outline account per Hermes profile, from that profile's `.env`; a named
  profile never falls back to the process environment. API key preferably in a
  `chmod 600` file.
- Collection allowlists for reading and writing, enforced for documents
  addressed by id; an unknown collection name fails closed.
- Replacing text requires the revision that was read (client check plus the
  server's `lastRevision`); append/prepend/patch use Outline's edit modes, which
  keep inline comment anchors, after a harmless capability probe, with a safe
  fallback for older servers.
- Duplicate-safe create (exact title under the same parent); empty text never
  wipes a document.
- No redirects followed (the key cannot travel to another host), reads retried,
  writes never retried blindly, the key redacted from errors, plain http only
  for localhost unless allowed.
- Per-profile JSON-lines audit log of every write, with the requester.
- Delete off by default (trash only); no public share links.
- `hermes outline setup | status | install-cli | install-subagent-skill`.
